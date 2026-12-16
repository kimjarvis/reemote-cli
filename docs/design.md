# reemote-cli design

`reemote` is a command line program that runs deploys against an inventory of
hosts. It is modelled on the [pyinfra](https://docs.pyinfra.com/en/3.x/cli.html)
CLI -- inventory, deploy, then execute, with `--dry` and `--yes` controlling
how far a run goes -- but it is much smaller: deploys are implemented with the
[reemote](https://github.com/kimjarvis/reemote) library and executed through
its two-phase `run` driver, and the CLI accepts only the handful of parameters
listed below.

## Purpose

One invocation of the CLI does this:

1. Load an **inventory** -- a JSON file in the reemote inventory format: a list
   of dictionaries, each carrying at least `host`, `family` and `connection`
   (the SSH data asyncssh uses: address, username, key path, ...). The file
   must exist and be valid; it is read with `encoding="utf-8"` and validated
   with `reemote.validate_inventory` before anything else happens, so a
   malformed file fails before any host is contacted.
2. Load a **deploy** -- a Python file plus the name of a callable in it. The
   callable must have the deploy signature:

   ```python
   def deploy(host: Host) -> Generator[OperationRequest]:
       yield op(apt.update, name="Update apt repositories", sudo=True)
   ```

   Validation uses the `collections.abc` ABCs: the object must be an instance
   of `collections.abc.Callable`, its signature must bind exactly one
   positional parameter (the host), and a return annotation, when present,
   must resolve to `collections.abc.Generator`.
3. **Execute** the deploy against the inventory with reemote's driver:

   ```python
   plans, _, _hosts = await run(inventory, deploy, dry=True)   # --dry
   plans, report, _hosts = await run(inventory, deploy)        # apply
   ```

   The execution happens inside a `try` block in `main` that handles every
   typed error -- from the CLI's own loading and from reemote's execution --
   by printing a one-line `ERROR: ...` message on stderr and exiting with
   status 1.

## Package layout

The project uses the normal src layout for an installable CLI program; the
`reemote` console script is declared in `pyproject.toml`
(`[project.scripts] reemote = "reemote_cli.main:main"`).

```
reemote-cli/
├── pyproject.toml            # project metadata, entry point, dev deps
├── inventory.json            # example inventory (single Ubuntu host)
├── docs/
│   ├── design.md             # this document
│   └── cli.md                # CLI reference
├── src/
│   └── reemote_cli/
│       ├── __init__.py       # package marker and __version__
│       ├── cli.py            # argument parsing (argparse)
│       ├── inventory.py      # inventory file loading and validation
│       ├── deploy.py         # deploy file loading and signature validation
│       ├── runner.py         # async execute() seam around reemote.run
│       ├── main.py           # entry point: load, execute, report
│       └── errors.py         # CLI error hierarchy
└── tests/                    # pytest suite (offline; the driver is stubbed)
```

Module responsibilities:

| Module          | Responsibility |
| --------------- | -------------- |
| `cli.py`        | Defines the argument parser and validates the parsed arguments (one inventory spelling, all three required values present). Exits with status 2 on a usage error. |
| `inventory.py`  | Reads the inventory file as UTF-8, parses it as JSON, and validates the document against the reemote inventory schema. Any failure raises `InventoryFileError` naming the path. |
| `deploy.py`     | Loads the deploy file as a module via `importlib` and validates the named callable against the deploy signature (ABC-based). Failures raise `DeployLoadError` / `DeployValidationError`. |
| `runner.py`     | The single call site of `reemote.run` (`execute`), kept in its own module so tests can stub the driver and run the CLI offline. |
| `main.py`       | Entry point `main()`: parse, load, execute, print. Owns the `try` block that converts typed errors into exit status 1. |
| `errors.py`     | `ReemoteCliError` base class with `InventoryFileError`, `DeployLoadError` and `DeployValidationError`. |

## CLI parameters

`reemote` supports only the following parameters. Everything else the pyinfra
CLI offers (privilege escalation flags, SSH overrides, `--limit`, `--data`,
`--json`, ...) is out of scope.

| Parameter | Meaning |
| --------- | ------- |
| `INVENTORY` | Inventory file path (positional, or `-i` / `--inventory`). Must be an existing JSON file in the reemote inventory format, read with `encoding="utf-8"`. Only a real file path is supported: pyinfra connectors such as `@local` are not. |
| `DEPLOY_FILE` | Python file path. The file must exist and be valid Python (it is loaded as a module; a `SyntaxError` or an error in module-level code is reported, not raised). |
| `DEPLOY_FUNCTION` | Callable deploy string. Must name a callable in `DEPLOY_FILE` with the deploy signature `def deploy(host: Host) -> Generator[OperationRequest]:` -- exactly one positional parameter, generator return annotation when annotated. |
| `-v` | Verbosity, interface identical to pyinfra: a repeatable flag, each occurrence raising the level (`-v` meta, `-vv` input, `-vvv` output). Only the parsing is implemented in this version -- the counts are carried on the parsed arguments; what each level prints is future work. |
| `-y`, `--yes` | Execute operations immediately, without prompt or checking for changes -- pyinfra's behaviour. The plan/dry phase is skipped entirely and the apply run happens straight away. |
| `--dry` | Don't execute operations on the target hosts -- pyinfra's behaviour. The CLI runs the prepare phase only (`run(inventory, deploy, dry=True)`), prints the resulting plan and exits; no command that mutates a host is sent. |

`-h` / `--help` and `--version` are standard plumbing, not parameters.

## Execution model

The CLI inherits reemote's two-phase execution model rather than inventing
one. A deploy is a generator function taking one `Host`; `reemote.run`
materializes every inventory entry into a `Host`, invokes the deploy's
generator per host in a **prepare phase** to produce the plan, then -- unless
`dry=True` -- executes the plan in an **apply phase**, advancing all hosts in
lockstep and re-invoking the generator per step. Hosts connect lazily over
asyncssh using the `connection` data from their inventory entry, and `run`
closes the connections before it returns.

The three CLI modes map onto `run` like this:

| Mode | Calls | Output |
| ---- | ----- | ------ |
| `--dry` | `run(inventory, deploy, dry=True)` once | `== Plan (prepare phase, --dry) ==` plus `format_plan` |
| `--yes` | `run(inventory, deploy)` once | `== Run log (apply phase) ==` plus `format_log` |
| default | `run(..., dry=True)`, prompt, then `run(inventory, deploy)` on confirmation | detected-changes plan, pyinfra's `... skip this step with -y` prompt, then the run log |

The default mode reproduces pyinfra's interactive flow: without `--yes` the
plan is shown as the detected changes and the user is asked to proceed; a
declined prompt exits with status 0 having executed nothing. A non-interactive
stdin (EOF) counts as a refusal, so an unattended run without `--yes` can
never execute.

Note that a dry run is not necessarily connection-free: the plan is computed
from facts, so an operation whose input reads a fact (e.g. apt's update-stamp
freshness gate) still gathers that fact over SSH.

## Error handling

All loading and execution happens inside the `try` block in `main`. The
handled errors, and the exit statuses:

| Situation | Error | Exit |
| --------- | ----- | ---- |
| Usage error (missing/ambiguous arguments) | argparse message | 2 |
| Inventory missing, not UTF-8, not JSON, not the reemote schema | `InventoryFileError` | 1 |
| Deploy file missing, not Python, or raises on load | `DeployLoadError` | 1 |
| Named callable missing, not callable, or wrong signature | `DeployValidationError` | 1 |
| Execution failure (unreachable host, failed command, privilege error, operation error, deploy body breaking the yield contract) | reemote's typed errors (`HostConnectionError`, `CommandError`, `PrivilegeError`, `OperationError`, `DeployRequestError`, `DeterminismError`, `InventoryError`) | 1 |
| Interruption | `KeyboardInterrupt` | 1 |

Each handled error prints one `ERROR: ...` line on stderr; none prints a
traceback. An unexpected bug is deliberately *not* caught, so its traceback
survives.

## Testing

The pytest suite in `tests/` runs offline: `runner.execute` -- the only seam
that would touch the network -- is stubbed, so the CLI's parsing, loading,
validation, output and error paths are all exercised without SSH. The suite
covers argument parsing (including `-v` counting and both inventory
spellings), inventory loading (missing, directory, non-UTF-8, invalid JSON,
schema failures), deploy loading and signature validation (including ABC
callable checks, parameter shapes and annotation spellings), and the
end-to-end `main` flows for `--dry`, `--yes`, the confirm prompt and the
error exits.

A real run against the repository's `inventory.json` with a deploy from the
reemote examples, e.g.:

```
uv run reemote inventory.json /home/kim/reemote/examples/modules/apt/apt_update.py deploy --dry
uv run reemote inventory.json /home/kim/reemote/examples/modules/apt/apt_update.py deploy --yes
```

## Licence

The project is licensed under the Eclipse Public License 2.0 (EPL-2.0); see
`LICENSE` and the licence section of `README.md`.
