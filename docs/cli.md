# The reemote CLI

`reemote` runs deploys implemented with the reemote library against an
inventory of hosts. It is modelled on the pyinfra CLI and supports only a
small subset of its parameters.

## Usage

```
reemote [OPTIONS] INVENTORY DEPLOY_FILE DEPLOY_FUNCTION
```

- `INVENTORY` -- path to a JSON file in the reemote inventory format
  (positional, or `-i` / `--inventory`).
- `DEPLOY_FILE` -- path to a Python file containing the deploy.
- `DEPLOY_FUNCTION` -- name of the deploy callable in `DEPLOY_FILE`.

Display the help and the program version with:

```
reemote --help
reemote --version
```

## Parameters

reemote supports **only** the parameters below. The many other parameters the
pyinfra CLI offers are deliberately not implemented.

### INVENTORY (required)

The inventory file path, given as the first positional argument or with
`-i` / `--inventory`:

```
reemote inventory.json deploy_web.py deploy
reemote --inventory inventory.json deploy_web.py deploy
```

The value must be the path of an **existent JSON file** in the reemote
inventory format, read with `encoding="utf-8"`: a list of dictionaries, each
carrying at least `host`, `family` and `connection`, for example:

```json
[
  {
    "host": "ubuntu26",
    "family": "Ubuntu",
    "connection": {
      "address": "192.168.0.113",
      "username": "supervisor",
      "known_hosts": null,
      "key_path": "~/.ssh/id_ed25519"
    }
  }
]
```

Only a real file path is supported. The pyinfra spellings for other inventory
sources (`@local`, a bare hostname, comma separated hostnames) are **not**
supported. A missing, unreadable, non-UTF-8, invalid-JSON or schema-invalid
inventory is reported as `ERROR: ...` on stderr and the CLI exits with
status 1 before any host is contacted.

### DEPLOY_FILE (required)

The path of a Python file containing the deploy. The file must be valid
Python: it is loaded as a module (so `__file__` resolves and the file's own
`sys.path` setup runs), and a `SyntaxError` or an error raised by its
module-level code is reported as `ERROR: ...` with exit status 1.

### DEPLOY_FUNCTION (required)

The name of the deploy callable within `DEPLOY_FILE`. The named object must
be a **callable with the correct parameters** -- the deploy signature:

```python
def deploy(host: Host) -> Generator[OperationRequest]:
    yield op(...)
```

The check uses the `collections.abc` ABCs: the object must be an instance of
`collections.abc.Callable`, its signature must bind exactly one positional
parameter (the host), and a return annotation, when present, must resolve to
`collections.abc.Generator`. Anything else -- a missing attribute, a
non-callable, a wrong parameter list, a non-generator annotation -- is
reported as `ERROR: ...` with exit status 1.

### `-v` (verbosity)

Interface identical to pyinfra: a repeatable flag, each occurrence raising
the level.

```
-v      print meta
-vv     print meta and input
-vvv    print meta, input and output
```

Only the **parameter parsing** is implemented in this version; the counts are
carried on the parsed arguments and the per-level output is future work.

### `-y` / `--yes`

Execute operations immediately, without prompt or checking for changes --
the pyinfra behaviour:

```
reemote inventory.json deploy_web.py deploy --yes
```

The change-detection (dry) phase is skipped entirely; the deploy runs against
the hosts straight away and the apply-phase run log is printed.

### `--dry`

Don't execute operations on the target hosts -- the pyinfra behaviour:

```
reemote inventory.json deploy_web.py deploy --dry
```

The CLI runs only the prepare phase (`run(inventory, deploy, dry=True)`),
prints the resulting plan and exits with status 0. No command that mutates a
host is sent; note that planning may still gather facts over SSH when an
operation's input reads one.

## Calls

```
# Run one deploy against the inventory (plan first, then a confirmation prompt)
reemote inventory.json deploy_web.py deploy

# The same, naming the inventory with --inventory
reemote --inventory inventory.json deploy_web.py deploy

# Print the plan without touching any host
reemote inventory.json deploy_web.py deploy --dry

# Execute immediately, without the change prompt
reemote inventory.json deploy_web.py deploy --yes

# Raise the verbosity
reemote inventory.json deploy_web.py deploy -vv
```

Running one of the deploys from the reemote examples:

```
uv run reemote inventory.json /home/kim/reemote/examples/modules/apt/apt_update.py deploy --dry
```

## Output

| Mode | Output |
| ---- | ------ |
| always first | `== Inventory loaded from <path> ==` and the comma separated host names |
| `--dry` | `== Plan (prepare phase, --dry) ==` and the plan, one `[changed]`/`[no change]`/`[skipped]` line per host per operation |
| default (no `--yes`) | the plan under `== Detected changes: ==`, then the prompt `Detected changes displayed above, skip this step with -y [y/N]:`; a declined prompt prints `Aborted: no changes were executed.` and exits 0 |
| `--yes` or confirmed default | `== Run log (apply phase) ==` and the run log, including the `$ command` lines that were sent |

## Exit codes

| Code | Meaning |
| ---- | ------- |
| 0 | The run completed, or was declined at the confirmation prompt, or `--dry` finished. |
| 1 | A reported failure: inventory or deploy loading/validation, an execution error (unreachable host, failed command, privilege error, operation error, deploy contract violation), or an interrupt. The reason is printed as one `ERROR: ...` line on stderr. |
| 2 | Usage error: missing or ambiguous arguments (argparse prints a usage message). |
