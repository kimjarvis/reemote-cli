# reemote-cli design

`reemote` is a command line program that runs deploys against an inventory of
hosts, gathers a reemote fact on every host, or runs one reemote operation on
every host. It is modelled on the
[pyinfra](https://docs.pyinfra.com/en/3.x/cli.html) CLI -- inventory, deploy,
then execute, with `--dry` and `--yes` controlling how far a run goes -- but it
is much smaller: deploys are implemented with the
[reemote](https://github.com/kimjarvis/reemote) library and executed through
its two-phase `run` driver for the `deploy` action or its barrier-aware
`run_waves` driver for the `waves` and `wave` actions, while the `fact`
action
gathers one reemote fact across the inventory with `gather_fact`, and the
`operation` action wraps a reemote operation in a one-request deploy and runs
it through the `run` driver. The CLI accepts only the handful of parameters
listed below.

## Purpose

One invocation of the CLI does this:

1. Load an **inventory** -- a JSON file in the reemote inventory format: a list
   of dictionaries, each carrying at least `host`, `family` and `connection`
   (the SSH data asyncssh uses: address, username, key path, ...). The file
   must exist and be valid; it is read with `encoding="utf-8"` and validated
   with `reemote.validate_inventory` before anything else happens, so a
   malformed file fails before any host is contacted.
2. For the `deploy` and `waves` actions, load a **deploy** -- a Python file
   plus the name of a callable in it. The callable must have the deploy
   signature:

   ```python
   def deploy(host: Host) -> Generator[OperationRequest]:
       yield op(apt.update, name="Update apt repositories", sudo=True)
   ```

   Validation uses the `collections.abc` ABCs: the object must be an instance
   of `collections.abc.Callable`, its signature must bind exactly one
   positional parameter (the host), and a return annotation, when present,
   must resolve to `collections.abc.Generator`. Both a plain
   `Generator[OperationRequest]` deploy (run driver) and a barrier-aware
   role's `Generator[StageItem]` deploy (wave driver) pass.

   A deploy module may also define an optional module-level synchronous
   `configure(inventory)` or `configure(inventory, overrides)` callable (the
   name is reserved; `configure = None` or omitting it means no hook). When
   present it is called once before the named deploy callable is looked up
   and validated, so a module wrapping a role can resolve its variables
   (`resolve_vars`) from the exact inventory the CLI loaded and the
   `-D`/`--define` call-site overrides instead of re-reading the file itself,
   and may (re)define the named deploy callable. The hook takes one or two
   positional parameters -- `inventory` (the live loaded list; treat it as
   read-only unless deliberately adjusting the inventory before execution) and
   optionally `overrides` (a fresh `dict[str, str]` of the parsed raw
   overrides) -- must
   not be an async or generator function, requires the inventory to be
   passed, and its return value is ignored. A one-parameter hook is valid
   only when no `-D` overrides were given; supplying overrides with a
   one-parameter hook or with no hook at all raises `DeployValidationError`
   rather than silently dropping them. An exception raised by the hook is
   wrapped as `DeployLoadError` naming the file and the hook.
3. For the `wave` action, resolve the third positional `MODULE.WAVE` (for
   example `cargo.provision`) against the `reemote.waves` package: import
   `reemote.waves.MODULE` and read the callable `WAVE` attribute, falling back
   to the `reemote.waves.MODULE.WAVE` submodule. The `roles` namespace resolves
   directly against `reemote.roles` instead, so `roles.apache` runs
   `reemote.roles.apache.apache` without an intermediate `waves` re-export.
   The factory must take exactly one positional parameter annotated
   `VarsSet[RoleVarsModel]` with a pydantic `BaseModel`
   subclass; the CLI resolves the per-host variables with
   `resolve_vars(model, "MODULE.WAVE", inventory, overrides=...)` -- defaults
   < inventory `roles["MODULE.WAVE"]` < `-D`/`--define` overrides -- calls the
   factory with the resolved `VarsSet` (awaiting it when the factory is
   `async`, for example `roles.datadog`), and validates the returned callable
   with the same deploy signature check used for `deploy`/`waves` (a wave
   returns a barrier-aware deploy for `run_waves`). A malformed or unknown
   name, a non-callable or badly annotated factory, invalid role variables, a
   factory exception or a non-deploy return value raises `WaveValidationError`
   before any host is materialized or contacted.

4. For the `fact` action, resolve the third positional `MODULE.FACT` to the
   class `FACT` in `reemote.modules.MODULE` (for example
   `cargo.CargoPackages` resolves `reemote.modules.cargo.CargoPackages`) and
   validate every `-D KEY=VALUE` override as a keyword argument of the fact's
   `process(host, ...)` signature. A malformed or unknown name, a non-fact
   class, an unknown parameter, a missing required parameter or an
   unconvertible scalar value raises `FactValidationError` before any host is
   materialized or contacted.

   For the `operation` action, resolve the third positional `MODULE.OPERATION`
   to an async generator function in `reemote.modules.MODULE` (for example
   `cargo.Packages` resolves `reemote.modules.cargo.packages`, with a
   CamelCase-to-snake_case fallback) and validate every `-D KEY=VALUE`
   override as a keyword argument after the operation's driver-supplied `ctx`
   parameter. Sequence parameters are built as tuples so the resulting
   `OperationRequest` stays hashable. A malformed or unknown name, a
   non-operation attribute, an unknown or missing parameter or an
   unconvertible value raises `OperationValidationError` before any host is
   materialized or contacted. The operation is then wrapped in a one-request
   deploy generator yielding `OperationRequest(func=operation, kwargs=...)`
   and executed through the same two-phase `run` driver as `deploy` (`--dry`,
   `--yes` and the confirmation prompt behave the same).
5. **Execute** the selected action against the inventory:

   ```python
   # deploy: two-phase run driver
   plans, _, _hosts = await run(inventory, deploy, dry=True)   # --dry
   plans, report, _hosts = await run(inventory, deploy)        # apply

   # waves/wave: barrier-aware run_waves driver
   report, _hosts = await run_waves(inventory, deploy, dry=True)  # --dry
   report, _hosts = await run_waves(inventory, deploy)            # apply

   # fact: gather one fact on every host, then close the connections
   hosts = [Host.from_inventory(entry) for entry in inventory]
   results = await gather_fact(hosts, fact_cls, **fact_kwargs)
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
│       ├── facts.py          # fact resolution and -D parameter validation/coercion
│       ├── operations.py     # operation resolution, -D coercion, one-request deploy
│       ├── waves.py          # wave resolution and role-variable resolution
│       ├── parameters.py     # shared signature-based -D parameter coercion
│       ├── overrides.py      # shared -D value parsing (escapes, lists, tuples)
│       ├── runner.py         # async execute()/execute_waves()/execute_fact() seams
│       ├── output.py         # plain-text pyinfra-style renderers and trace lines
│       ├── main.py           # entry point: load, execute, report
│       └── errors.py         # CLI error hierarchy
└── tests/                    # pytest suite (offline; the driver is stubbed)
```

Module responsibilities:

| Module          | Responsibility |
| --------------- | -------------- |
| `cli.py`        | Defines the argument parser and validates the parsed arguments (the ACTION keyword, inventory, deploy file/deploy function, fact, operation or wave name, and options, including the repeatable `-v`/`--verbose` count in `args.verbosity`). Parses repeatable `-D`/`--define` definitions, decoding deploy/waves/wave list/tuple spellings and preserving raw occurrence items for facts and operations. For `fact` the third positional becomes `fact_name` and `--dry`/`--yes` are refused; for `operation` it becomes `operation_name` and `--dry`/`--yes` are accepted; for `wave` it becomes `wave_name` and `--dry`/`--yes` are accepted. Exits with status 2 on a usage error. |
| `inventory.py`  | Reads the inventory file as UTF-8, parses it as JSON, and validates the document against the reemote inventory schema. Any failure raises `InventoryFileError` naming the path. |
| `deploy.py`     | Loads the deploy file as a module via `importlib`, calls an optional module-level `configure(inventory)` or `configure(inventory, overrides)` hook with the loaded inventory (and parsed `-D` overrides -- scalar strings or decoded lists/tuples -- for a two-parameter hook) before lookup and validation, so it may define or rebind the deploy callable, then validates the named callable against the deploy signature (ABC-based). One-parameter hooks refuse `-D` overrides. Failures raise `DeployLoadError` / `DeployValidationError`. |
| `facts.py`      | Resolves `MODULE.FACT` to a class under `reemote.modules` (`resolve_fact`) and validates/coerces `-D` overrides against the fact's `process(host, ...)` signature (`validate_fact_parameters`), including list/tuple/sequence values from repeated keys, comma-separated values (with escapes) or JSON array literals. Unknown names, non-facts, unknown/missing parameters, wrong fixed-tuple lengths and unconvertible element/scalar values raise `FactValidationError` before any host is contacted. |
| `operations.py` | Resolves `MODULE.OPERATION` to a reemote async generator operation under `reemote.modules` (`resolve_operation`, exact name then snake_case fallback), validates/coerces `-D` overrides against its signature (`validate_operation_parameters`, building sequences as tuples), and wraps the operation in a one-request deploy generator (`make_operation_deploy`) yielding `OperationRequest(func=operation, kwargs=...)`. Unknown names, non-operations, unknown/missing parameters and unconvertible values raise `OperationValidationError` before any host is contacted. |
| `waves.py`      | Resolves `MODULE.WAVE` to a wave factory under the `reemote.waves` package, or directly under `reemote.roles` for the `roles` namespace (`resolve_wave`, exact attribute then `<target>.WAVE` submodule fallback), extracts the role-variable model from the factory's single `VarsSet[RoleVarsModel]` parameter (`wave_vars_model`), resolves per-host variables with `resolve_vars(model, "MODULE.WAVE", inventory, overrides=...)` (`resolve_wave_variables`), calls (or awaits) the factory and validates the returned deploy callable (`make_wave_deploy`). Malformed/unknown names, non-callable or badly annotated factories, invalid role variables, factory exceptions and non-deploy return values raise `WaveValidationError` before any host is contacted. |
| `parameters.py` | Shared signature-based coercion for facts and operations: scalar annotation coercion (`bool`/`int`/`float`/`Literal`, pass-through strings), sequence/tuple building from repeated keys, comma-separated values (with escapes) or JSON array literals, element coercion, fixed-tuple length checks, union-with-scalar handling and per-parameter type-hint fallback. Errors name the parameter without echoing its value. |
| `overrides.py`  | Shared `-D` value syntax helpers: comma splitting with `\,`/`\\` escapes, and syntax-driven decoding for deploy/waves/wave values (JSON arrays to lists, parenthesized/bare tuples to tuples, unescaped commas to element lists; scalar spellings unchanged). |
| `runner.py`     | The call sites of `reemote.run` (`execute`), `reemote.run_waves` (`execute_waves`) and `reemote.gather_fact` (`execute_fact`, which also closes every materialized host), kept in their own module so tests can stub them and run the CLI offline. Each accepts a keyword-only `on_trace` callback and, when given, wraps the driver call in `reemote.trace_events(on_trace)` so trace events reach it for that call only. |
| `output.py`     | Plain-text renderers for the CLI output (`format_table`, `format_detected_changes`, `format_apply_log`, `format_results`) and the verbosity trace renderer `format_trace(event, verbosity)`, all without colour or ANSI escapes. |
| `main.py`       | Entry point `main()`: parse, load/resolve, execute, print. Owns the `try` block that converts typed errors into exit status 1, and always passes a `TracePrinter(args.verbosity)` as the runner's `on_trace` (at verbosity 0 it prints only failed-command traces) printing trace lines to stderr. |
| `errors.py`     | `ReemoteCliError` base class with `InventoryFileError`, `DeployLoadError`, `DeployValidationError`, `FactValidationError`, `OperationValidationError` and `WaveValidationError`. |

## CLI parameters

`reemote` supports only the following parameters. Everything else the pyinfra
CLI offers (privilege escalation flags, SSH overrides, `--limit`, `--data`,
`--json`, ...) is out of scope.

| Parameter | Meaning |
| --------- | ------- |
| `ACTION` | Action keyword: `deploy` (the two-phase `reemote.run` driver), `waves` (the barrier-aware `reemote.run_waves` driver), `wave` (resolve one `MODULE.WAVE` wave factory and run its deploy through the barrier-aware `reemote.run_waves` driver), `fact` (gather one reemote fact on every host), or `operation` (run one reemote operation on every host through the `run` driver). Any other value is a usage error (exit 2). |
| `INVENTORY` | Inventory file path (second positional argument). Must be an existing JSON file in the reemote inventory format, read with `encoding="utf-8"`. Only a real file path is supported: pyinfra connectors such as `@local` are not. |
| `DEPLOY_FILE` | Python file path for `deploy`/`waves`. The file must exist and be valid Python (it is loaded as a module; a `SyntaxError` or an error in module-level code is reported, not raised). It may define an optional synchronous module-level `configure(inventory)` or `configure(inventory, overrides)` hook called once with the loaded inventory before the deploy callable is looked up and validated; a two-parameter hook also receives the parsed `-D`/`--define` overrides mapping, while a one-parameter hook refuses overrides. The hook may define or rebind that callable, and its exceptions are reported as `DeployLoadError` naming the file and hook with the message flattened to one line. For `fact` the third positional is `MODULE.FACT`, for `operation` it is `MODULE.OPERATION`, and for `wave` it is `MODULE.WAVE`, instead. |
| `DEPLOY_FUNCTION` | Callable deploy string for `deploy`/`waves`. Must name a callable in `DEPLOY_FILE` with the deploy signature `def deploy(host: Host) -> Generator[OperationRequest]:` (or `Generator[StageItem]` for a barrier-aware role) -- exactly one positional parameter, generator return annotation when annotated. |
| `MODULE.FACT` | Fact name for the `fact` action (third positional). Resolved as class `FACT` in `reemote.modules.MODULE` (for example `cargo.CargoPackages` -> `reemote.modules.cargo.CargoPackages`); must be a class with a callable `process(host, ...)` method. Malformed/unknown names and non-facts raise `FactValidationError` (exit 1) before any host is contacted. |
| `MODULE.OPERATION` | Operation name for the `operation` action (third positional). Resolved as an async generator function in `reemote.modules.MODULE` (for example `cargo.Packages` -> `reemote.modules.cargo.packages`, with a CamelCase-to-snake_case fallback). Malformed/unknown names, non-operation attributes and invalid parameters raise `OperationValidationError` (exit 1) before any host is contacted. |
| `MODULE.WAVE` | Wave name for the `wave` action (third positional). Resolved as the callable `WAVE` in the `reemote.waves.MODULE` package (with a `reemote.waves.MODULE.WAVE` submodule fallback), for example `cargo.provision` -> `reemote.waves.cargo.provision`; the `roles` namespace resolves directly against `reemote.roles`, for example `roles.apache` -> `reemote.roles.apache.apache`. The factory must take exactly one positional parameter annotated `VarsSet[RoleVarsModel]` with a pydantic `BaseModel` subclass; the CLI resolves its variables via `resolve_vars(model, "MODULE.WAVE", inventory, overrides=...)` (defaults < inventory `roles["MODULE.WAVE"]` < `-D` overrides), calls (or awaits) the factory and validates the returned deploy callable. Malformed/unknown names, non-factories, bad signatures/annotations, invalid role variables, factory exceptions and non-deploy return values raise `WaveValidationError` (exit 1) before any host is contacted. |
| `-y`, `--yes` | Execute operations immediately, without prompt or checking for changes -- pyinfra's behaviour (`deploy`, `waves`, `wave` and `operation`; rejected as a usage error for `fact`). The plan/dry phase is skipped entirely and the apply run happens straight away. |
| `--dry` | Don't execute operations on the target hosts -- pyinfra's behaviour (`deploy`, `waves`, `wave` and `operation`; rejected as a usage error for `fact`). With the `deploy` action the CLI runs the prepare phase only (`run(inventory, deploy, dry=True)`), prints the resulting plan and exits; with the `waves` and `wave` actions it runs a partial preview (`run_waves(inventory, deploy, dry=True, preview_fact_barriers=True)`) that resolves read-only fact barriers and stops each host at the first barrier it cannot resolve without applying. No command that mutates a host is sent. |
| `-v`, `--verbose` | Increase verbosity, repeatable and cumulative like pyinfra (`action="count"`, default 0 in `args.verbosity`; accepted by every action including `fact`). `-v` prints loaded fact lines (`[host] Loaded fact MODULE.FACT`), `-vv` adds executed commands (`[host] >>> command`, shell commands, transfers and waits) and `-vvv` adds each stdout/stderr line. A failed command always prints its command line and output at any verbosity. Trace lines are plain text on stderr (stdout stays results/JSON); a silent `TracePrinter(0)` is installed when the count is 0 so failed commands are still shown. |
| `-D KEY=VALUE`, `--define KEY=VALUE` | Set a call-site role variable override (`resolve_vars(..., overrides=...)`) for `deploy`/`waves`/`wave`, or a keyword parameter of a `fact`'s `process(host, ...)` or an `operation` function. Repeatable; each value is split on the first `=` only, a repeated key is last-wins for deploy/waves/wave and scalar parameters, and `KEY=` means the empty string. A missing `=` or an empty key is a usage error (exit 2). Deploy/waves/wave scalar values stay raw strings and list/tuple spellings decode to Python lists/tuples before the deploy module's `configure(inventory, overrides)` hook (for `wave` they are passed directly to `resolve_vars` for the wave's role-variable model); fact/operation values (scalar and list/tuple) are coerced/validated against the parameter's annotation before any host is contacted (operation sequences build tuples for hashable `OperationRequest` kwargs). |

`-h` / `--help` and `--version` are standard plumbing, not parameters.

### Call-site overrides (`-D` / `--define`)

`-D` follows the common *define* convention (`-D KEY=VALUE`; `--define` is
its long spelling, and argparse also accepts the attached `-DKEY=VALUE`).
The parsing rules are deliberately explicit:

- **Repeatable:** each `-D` adds one entry. Passing the same key again is
  last-wins for `deploy`/`waves`/`wave` and scalar fact/operation
  parameters while keeping the key's original position; for fact/operation
  list/tuple parameters every occurrence is preserved and accumulates
  left-to-right. For `deploy`/`waves`/`wave` write a list/tuple value
  in a single `-D` value using the sequence syntax below.
- **Split on the first `=` only:** `-D url=https://host/?a=b=c` sets `url` to
  `https://host/?a=b=c`.
- **Empty value:** `-D api_key=` sets `api_key` to `""` (for a pure list/tuple
  fact parameter it contributes no elements, yielding `[]` or `()`; for an
  operation sequence parameter `()`). For `deploy`/`waves`/`wave` write
  `-D key=[]` or `-D key=()` for an empty sequence.
- **Malformed value:** a missing `=` (for example `-D listen_port`) or an
  empty key (`-D =value`) is a usage error with exit status 2. Error
  messages never echo the raw definition, since it may be a secret.
- **Scalar values for `deploy`/`waves`/`wave`:** the shell strips quotes, so
  `-D listen_port="8080"` arrives as the string `8080` (without quote
  characters). A scalar spelling stays a raw string; `resolve_vars` validates
  it through the role's pydantic model, which coerces scalar fields (`"8080"`
  to an `int`, `"false"` to a `bool`) and leaves string fields as strings.
- **List and tuple values for `deploy`/`waves`/`wave`:** because there
  is no Python signature to inspect at parse time, sequence values are decoded
  by explicit syntax before the hook receives them (or, for a `wave`,
  before it is passed to `resolve_vars`): unescaped commas split into a list of
  element strings (with `\,`/`\\` escapes and no trimming), a valid JSON array
  literal becomes a list with JSON-native elements, and a parenthesized
  Python tuple literal or bare-token tuple (`(a,b)`, `(ssl,)`, `()`) becomes a
  tuple. `-D key=[]` is an empty list. A parenthesized scalar or non-tuple
  Python literal (for example `(unchanged)` or `("a,b")`) is not split on
  commas and stays raw. pydantic then validates the decoded list/tuple against
  the role field (Apache's tuple fields accept a list and convert it to a
  tuple). Values without these explicit sequence spellings remain raw strings;
  top-level mapping/`dict` values are still not decoded and belong in the
  inventory's `roles` mapping or the hook.
- **Delivery for `deploy`/`waves`:** the deduplicated mapping (scalar strings
  or decoded lists/tuples) is passed to the deploy module's
  `configure(inventory, overrides)` hook (a fresh copy the hook may mutate).
  A module with no hook, or a one-parameter `configure(inventory)` hook,
  refuses `-D` with `DeployValidationError` instead of silently ignoring the
  overrides. A two-parameter hook receives an empty dict when no `-D` was
  given. For `wave` there is no hook: the deduplicated mapping is passed
  directly as `overrides` to `resolve_vars` for the wave's role-variable
  model, so precedence is model defaults < inventory `roles["MODULE.WAVE"]`
  < overrides, and a pydantic/`resolve_vars` failure is wrapped as
  `WaveValidationError` with its message flattened to one line.
- **Fact and operation parameters for `fact`/`operation`:** each
  `-D KEY=VALUE` becomes a keyword argument to the fact's `process(host, ...)`
  or an operation function after its driver-supplied `ctx`. Keys must match its
  parameter names (host/context is supplied by the CLI and cannot be
  overridden); unknown keys (unless the function accepts `**kwargs`) and
  missing required parameters raise `FactValidationError`/
  `OperationValidationError`. Raw strings are coerced against the parameter
  annotation before any host is contacted: `bool` accepts true-style (`true`,
  `t`, `yes`, `y`, `on`, `1`) and false-style (`false`, `f`, `no`, `n`, `off`,
  `0`) spellings, `int` and `float` are parsed, and `Literal` is checked;
  `str`, unannotated, `Any`, mapping annotations keep the raw string; optional
  scalars coerce to the non-`None` type. List, tuple, `Sequence`, `Iterable`,
  `MutableSequence` and `Collection` annotations build a list/tuple from one
  or more raw occurrences: each occurrence can be comma-separated (with `\,`
  and `\\` escapes; other backslashes preserved) or a valid JSON array
  literal, and repeated `-D` keys append left-to-right. Elements are coerced
  against the element annotation (`list[int]`, `tuple[str, ...]`) or each
  position of a fixed tuple (with a length check); bare list/tuple elements
  stay strings. A union with a scalar alternative (`str`, `int`, `bool`, ...)
  keeps a single comma-free value as that scalar (`str` stays the raw string,
  `int | list[int]` coerces `3` to `3`) and uses the sequence kind otherwise
  (preferring list when both list and tuple are allowed; operations always
  build tuples because reemote's `OperationRequest` requires hashable keyword
  arguments). Empty `KEY=` gives an empty collection for pure sequence
  annotations. Elements are not trimmed. Type hints are resolved per parameter
  if one annotation is unresolvable, so one bad hint does not discard the
  others. Coercion errors name the parameter but never echo the raw value.
- **No value echoing (except the fact heading):** for `deploy`/`waves`/`wave`
  the CLI's own messages never include parsed override values: inventory output, prompts
  and malformed `-D` errors exclude them, and override definitions are never
  printed (role variables such as `api_key` may be secrets). For `fact`, the
  validated parameter values are shown in the single result heading
  (`--> Fact data for: MODULE.FACT(value)`), so fact parameters are visible in
  output; fact validation errors still never echo an invalid raw value. For
  `operation`, parameter values are not echoed
  in CLI output or errors (the generated deploy runs through the normal
  plan/run log). Tokens containing `=` in argparse errors are
  redacted at token level: the part before the first `=` is kept and the rest
  replaced with `<redacted>`. `unrecognized arguments` thus keeps the name (for
  example `api_key=<redacted>` or `--unknown=<redacted>`), including tokens
  containing whitespace and a `-D` misplaced after `--`; `ambiguous option`
  errors redact the echoed option token the same way (for example
  `--d=api_key=secret` reports `--d=<redacted>`), including values containing
  ` could match ` or `ignored explicit argument `; `ignored explicit argument`
  errors (for example `--dry=api_key=secret` or `--dry=mysecret`) show the
  payload as `'<redacted>'`. Other unrecognized tokens may still be echoed
  verbatim.
  Validation errors raised by `resolve_vars`/pydantic inside the hook, or
  custom hook errors (and direct `wave` resolution errors), may still
  quote the offending value (the message is flattened to one line); `-D`
  values also appear in the invoking shell's
  history and process list. Prefer the inventory or hook-side environment
  reading for secrets that must not be exposed there.

Options are parsed before `--`; anything after `--` is positional. A value
may start with `-` as long as the token starts with the key
(`-D token=-abc`).

## Execution model

The CLI inherits reemote's two-phase execution model rather than inventing
one. A deploy is a generator function taking one `Host`; `reemote.run`
materializes every inventory entry into a `Host`, invokes the deploy's
generator per host in a **prepare phase** to produce the plan, then -- unless
`dry=True` -- executes the plan in an **apply phase**, advancing all hosts in
lockstep and re-invoking the generator per step. Hosts connect lazily over
asyncssh using the `connection` data from their inventory entry, and `run`
closes the connections before it returns.

The three CLI modes map onto the default `run` driver like this:

| Mode | Calls | Output |
| ---- | ----- | ------ |
| `--dry` | `run(inventory, deploy, dry=True)` once | `--> Detected changes:` plus the plain pyinfra-style detected-changes table (`format_detected_changes`) and explanatory note |
| `--yes` | `run(inventory, deploy)` once | `--> Skipping change detection`, then the apply log (`format_apply_log`), and `--> Results:` (`format_results`) |
| default | `run(..., dry=True)`, prompt, then `run(inventory, deploy)` on confirmation | detected-changes table and note, pyinfra's `... skip this step with -y` message and `Execute?` prompt, then the apply log and results summary |

With the `waves` and `wave` actions the same modes map onto `run_waves`,
printing the wave report tree (`report.tree()`, which renders planned lines in
a dry preview, applied log lines with commands in an apply run, and barrier
lines with their translated outcome):

| Mode | Calls | Output |
| ---- | ----- | ------ |
| `--dry` | `run_waves(inventory, deploy, dry=True, preview_fact_barriers=True)` once | `--> Preview (wave driver, --dry: resolves fact barriers; stops at the first barrier it cannot resolve):` plus the wave tree |
| `--yes` | `run_waves(inventory, deploy)` once | `--> Skipping change detection`, `--> Wave tree (apply phase):`, then `--> Results:` from `report.merged()` |
| default | `run_waves(..., dry=True, preview_fact_barriers=True)`, prompt, then `run_waves(inventory, deploy)` on confirmation | partial-preview wave tree, labelled `--> Detected changes (partial preview: resolves fact barriers; stops at the first barrier it cannot resolve):`, a prompt that also says the preview is partial, then the apply wave tree and results summary |

All output is plain text with no colour or ANSI escapes, rendered by
`reemote_cli.output`; the inventory path and hosts are not echoed as a banner
(the inventory is loaded and validated silently). Detected-changes cells show
`N (hosts)`; when the full list would exceed 48 characters, whole host names
are dropped from the end (sorted order) and replaced by a trailing `...`, so
the cell fits within 48 characters without cutting a host name mid-word.

The wave driver has no plan/apply split: its `dry=True` call resolves
read-only fact barriers during the preview (`preview_fact_barriers=True` is
passed when `dry=True`), so planning continues with values the facts return,
and each host stops at the first barrier it cannot resolve without applying
(an action, checkpoint or control barrier), recorded as `unknown until run`.
Facts still read pre-apply state, so the preview is therefore partial, not a
guarantee of the apply run's changes, and the CLI labels it as such. An
explicit `waves` action is used rather than
detection because the drivers differ in return contract, barrier handling and
preview semantics; a barrier-yielding role handed to the default `run` driver
fails with `DeployRequestError` pointing at `run_waves`, while a plain
barrier-free deploy still works with `run`.

The `wave` action is the single-wave counterpart of `waves`: before
execution, `make_wave_deploy` resolves the named factory, resolves its
per-host role variables from the loaded inventory and `-D` overrides, calls
(or awaits) the factory and validates the returned deploy; that deploy then
runs through the identical `run_waves` flow and output modes described
above. An `async` factory such as `roles.datadog` is awaited before the
deploy is validated.

The `operation` action reuses the default `run` driver: the resolved
operation is wrapped in a one-request deploy generator yielding
`OperationRequest(func=operation, kwargs=..., name=...)` for each host, with
`name` the normalized `MODULE.OPERATION` display name (for example
`cargo.packages`, never the `-D` parameter values), so `--dry`, `--yes` and
the confirmation-prompt flow map onto `run` exactly as for `deploy`.

The `fact` action bypasses both deploy drivers entirely and has no plan/apply
split, confirmation prompt, `--dry` or `--yes`: after validation, the CLI
materializes every inventory entry, fans the fact's `process(host, ...)` out
across all hosts concurrently with `reemote.gather_fact`, closes every
connection, and prints a single `--> Fact data for: MODULE.FACT` heading (or
with the supplied values in parentheses) followed by one JSON object mapping
each host name to its result in inventory order as `json.dumps(..., indent=4)`.
Results that are not JSON-native are rendered with `str`.
Fact execution failures surface through the same typed-error handling as
deploy execution errors.

Verbosity is a cumulative trace channel matching pyinfra's `-v`/`-vv`/`-vvv`:
`-v` prints facts when they finish loading (nested and directly-read facts
included), `-vv` adds every command reemote executes (shell commands,
transfers and waits) and `-vvv` adds the command's stdout and stderr lines.
Failed commands always render their command line and output at any verbosity,
including the default, matching pyinfra's failure-output semantics. Trace
lines go to stderr so `fact`'s JSON result on stdout is never mixed with
trace output, and output lines are stripped of remote ANSI escapes and
trailing whitespace (blank lines render as the bare `[host]` prefix). The
reemote library emits `FactTrace` and `CommandTrace` events from its command
and fact seams through `reemote.trace_events`; the CLI passes a `TracePrinter`
(rendering events with `output.format_trace`) as the runner's `on_trace`
keyword for each driver call, so the sink is installed only for the duration
of that call and restored afterwards (including on error). The printer is
always passed -- at verbosity 0 it prints only failed-command traces -- and
elevated commands are traced credential-free with internal askpass setup
shells suppressed.

The default mode reproduces pyinfra's interactive flow: without `--yes` the
detected changes are shown and the message line is printed above a
`Execute? [y/n] (n):` prompt; unlike pyinfra the default is no, so only an
explicit `y`/`yes` proceeds, and a declined prompt exits with status 0 having
executed nothing. A non-interactive stdin (EOF) or an interrupt counts as a
refusal, so an unattended run without `--yes` can never execute. The apply
output ends with a pyinfra-style results summary table derived from the
apply report (`Operation`, `Hosts`, `Success`, `Error`, `No Change`, plus
`Skipped` when anything was guard-skipped, and a `Grand total` row).

Note that a dry run is not necessarily connection-free: the plan is computed
from facts, so an operation whose input reads a fact (e.g. apt's update-stamp
freshness gate) still gathers that fact over SSH.

## Error handling

All loading and execution happens inside the `try` block in `main`. The
handled errors, and the exit statuses:

| Situation | Error | Exit |
| --------- | ----- | ---- |
| Usage error (missing/ambiguous arguments, malformed `-D`/`--define`) | argparse message | 2 |
| Inventory missing, not UTF-8, not JSON, not the reemote schema | `InventoryFileError` | 1 |
| Deploy file missing, not Python, module-level code raises, or the `configure` hook raises | `DeployLoadError` (a hook error names the file and `configure()` with its message flattened to one line) | 1 |
| Named callable missing, not callable, or wrong signature; malformed `configure` hook (bad signature, non-callable, async/generator function or wrapper/callable class whose effective call is async/generator, missing inventory); `-D` overrides supplied without a two-parameter hook | `DeployValidationError` | 1 |
| Malformed/unknown fact name, non-fact class, unknown or missing fact parameter, or unconvertible fact parameter value | `FactValidationError` | 1 |
| Malformed/unknown operation name, non-operation attribute, unknown or missing operation parameter, or unconvertible operation parameter value | `OperationValidationError` | 1 |
| Malformed/unknown wave name, non-callable or badly annotated wave factory, invalid wave role variables, factory exception, or non-deploy return value | `WaveValidationError` | 1 |
| Execution failure (unreachable host, failed command, privilege error, operation error, deploy body breaking the yield contract) | reemote's typed errors (`HostConnectionError`, `CommandError`, `PrivilegeError`, `OperationError`, `DeployRequestError`, `DeterminismError`, `InventoryError`) | 1 |
| Wave-path or role failure (role recursion, action called inside a deploy, barrier action timeout, bad role variable) | `RoleRecursionError`, `ActionInDeployError`, `ConnectionTimeoutError`, `RoleVarsError` | 1 |
| Role body hard error (e.g. a failed probe raising `ValueError`/`TypeError`) or pydantic `ValidationError` from `resolve_vars` during driver execution | plain `ValueError`/`TypeError`, caught only at the driver boundary in `_call_driver` and flattened to one-line errors (exception type when empty); CLI-side bugs of those types still traceback | 1 |
| Pydantic `ValidationError` from `resolve_vars` inside the `configure` hook (or any other hook exception) | wrapped as `DeployLoadError` naming the file and `configure()`, message flattened to one line (exception type when empty) | 1 |
| Interruption | `KeyboardInterrupt` | 1 |

Each handled error prints one `ERROR: ...` line on stderr; none prints a
traceback. An unexpected bug in the CLI's own code is deliberately *not*
caught, so its traceback survives -- including `ValueError`/`TypeError` bugs,
because those are intercepted only around the driver call, not around
loading, formatting or result handling.

## Testing

The pytest suite in `tests/` runs offline: `runner.execute`,
`runner.execute_waves` and `runner.execute_fact` -- the only seams that would
touch the network -- are stubbed, so the CLI's parsing, loading, validation,
output and error paths are all exercised without SSH. The suite covers
argument parsing (including the
`deploy`/`waves`/`wave`/`fact`/`operation` action keywords, the
fact-name, operation-name and wave-name positionals, fact/operation
`-D` parsing (including preserving repeated occurrences for list/tuple
parameters), deploy/waves/wave list/tuple decoding from
commas, escapes, JSON arrays and parenthesized tuples, rejection of the
dropped `--inventory` and `--waves` spellings, and repeatable `-D`/`--define`
parsing: first-`=` split, empty value, last-wins, malformed-value usage
errors, and token-level redaction in unrecognized-argument, ambiguous-option
and ignored-explicit-argument errors, including whitespace-containing tokens,
delimiter-containing values and non-assignment ignored payloads),
inventory loading (missing, directory, non-UTF-8, invalid JSON, schema
failures), deploy loading and signature validation (including ABC callable
checks, parameter shapes, annotation spellings, and the `configure` hook
contract: ordering before lookup, sync/parameter shape checks including
callable-object, partial, wrapped, staticmethod, bound-classmethod and class
hooks, reserved-name
guidance, required inventory, overrides delivery and refusal, sequence
override decoding for role models, flattened error wrapping with
empty-message fallback and spacing preservation), fact
resolution and parameter validation/coercion (real cargo facts, malformed and
unknown names, non-fact attributes, scalar annotations, list/tuple/sequence
values from commas, repeated keys, escapes and JSON arrays, element coercion,
fixed-tuple length checks, unions with scalar alternatives, per-parameter type
hint fallback, missing/unknown parameters, and no raw-value echoing in errors),
operation resolution and parameter validation/coercion (real cargo operations,
CamelCase-to-snake_case fallback, malformed/non-operation attributes, scalar,
sequence/tuple and meta-named parameters, hashability for `OperationRequest`,
and the one-request deploy generator), wave resolution and role-variable
resolution (real `cargo.provision` and `roles.apache`, malformed/unknown
names, non-callable attributes, missing modules/dependencies, submodule
fallback, factory signature and annotation checks, async factory awaiting,
defaults/inventory-roles/override precedence and validation errors, and
factory/deploy-validation error wrapping), and the end-to-end `main` flows
for the `deploy`, `waves`, `wave`, `fact` and `operation` actions: `--dry`,
`--yes`, the confirm prompt
(including EOF), plain pyinfra-style output rendering (`format_table`,
`format_detected_changes`, `format_apply_log`, `format_results`, including
no ANSI escapes, `-` cells, whole-host truncation within 48 characters, the
conditional `Skipped` column and `$ command` lines), driver error exits on
both deploy drivers and on the fact
path (including flattened multi-line errors), fact result printing as one
host-keyed JSON block in inventory order and non-JSON `str` rendering,
`-D` overrides reaching
`resolve_vars`, a fact's keyword arguments or an operation's generated
`OperationRequest` kwargs (including deploy/waves/wave list/tuple values
from commas, JSON arrays and tuple spellings, and fact/operation list values from
comma-separated and repeated keys),
`-v`/`-vv`/`-vvv` verbosity parsing and cumulative counting, `format_trace`
rendering of fact, command and output lines (including always-shown failure
output at every verbosity, missing-exit-status scp failures, ANSI stripping
and blank lines), the runner installing and restoring reemote's
`trace_events` sink around driver calls (including on error, and leaving an
outer sink untouched when `on_trace` is `None`), the `TracePrinter` being
passed to every driver at every verbosity and its trace output appearing on
stderr at the right levels for `deploy`, `waves`, `fact` and `operation`
(with end-to-end failed-command visibility and clean JSON stdout), and the
traceback-preserving behaviour for CLI-side bugs.

A real run against the repository's `inventory.json` with a deploy from the
reemote examples, e.g.:

```
uv run reemote deploy inventory.json /home/kim/reemote/examples/modules/apt/apt_update.py deploy --dry
uv run reemote deploy inventory.json /home/kim/reemote/examples/modules/apt/apt_update.py deploy --yes
uv run reemote operation inventory.json cargo.Packages -D packages=ripgrep --dry
uv run reemote wave inventory.json cargo.provision -D present=True --dry
uv run reemote wave inventory.json roles.apache -D listen_port=8080 --dry
```

## Licence

The project is licensed under the Eclipse Public License 2.0 (EPL-2.0); see
`LICENSE` and the licence section of `README.md`.
