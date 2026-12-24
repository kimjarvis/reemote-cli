# reemote-cli design

`reemote` is a command line program that runs reusable waves and local wave
files against an inventory of hosts, gathers a reemote fact on every host, or
runs one reemote operation on every host. It is modelled on the
[pyinfra](https://docs.pyinfra.com/en/3.x/cli.html) CLI -- inventory, deploy,
then execute, with `--dry` and `--yes` controlling how far a run goes -- but it
is much smaller: waves are implemented with the
[reemote](https://github.com/kimjarvis/reemote) library and executed through
its barrier-aware `run_waves` driver for the `wave` and `local`
actions, while the `fact` action
gathers one reemote fact across the inventory with `gather_fact`, and the
`operation` action wraps a reemote operation in a one-request deploy and runs
it through the two-phase `run` driver. The CLI accepts only the handful of parameters
listed below.

## Purpose

One invocation of the CLI does this:

1. Load an **inventory** -- a JSON file in the reemote inventory format: a list
   of dictionaries, each carrying at least `host`, `family` and `connection`
   (the SSH data asyncssh uses: address, username, key path, ...). The file
   must exist and be valid; it is read with `encoding="utf-8"` and validated
   with `reemote.validate_inventory` before anything else happens, so a
   malformed file fails before any host is contacted.
2. For the `wave` action, resolve the third positional `MODULE.WAVE` (for
   example `cargo.provision`) against the `reemote.waves` package: import
   `reemote.waves.MODULE` and read the callable `WAVE` attribute, falling back
   to the `reemote.waves.MODULE.WAVE` submodule. The `roles` namespace resolves
   directly against `reemote.roles` instead, so `roles.apache` runs
   `reemote.roles.apache.apache` without an intermediate `waves` re-export.
   After resolution the module goes through the same `wave_loader` checks as
   a `local` file (only the wave source differs): optional `__all__` exports,
   the `def wave() -> Deploy` or `def wave(v: VarsSet[Model]) -> Deploy`
   signature, the `VarsSet` model and per-host variable resolution under the
   dotted role key `MODULE.WAVE`, and the strict one-host generator deploy
   requirement (awaiting an `async` factory such as `roles.datadog`). A
   malformed or unknown name, a non-callable factory, invalid exports or
   signature, invalid role variables, a factory exception or a non-deploy
   return value raises `WaveValidationError` before any host is materialized
   or contacted.
3. For the `local` action, load a wave from a local Python file. The only
   difference from the `wave` action is the source: the third positional
   `LOCAL_FILE` is read as bytes and parsed with `ast` before it is imported
   (Python's source decoding applies, so a UTF-8 BOM and PEP 263 coding
   cookies are accepted; unreadable files, invalid source and errors raised
   at module level raise `DeployLoadError`), and its role key is the bare
   `LOCAL_WAVE`. The fourth positional `LOCAL_WAVE` names a top-level wave
   function in the file, which must have signature `def wave() -> Deploy` or
   `def wave(v: VarsSet[VarsClass]) -> Deploy`. Type annotations are optional,
   but when present they are
   validated: a return annotation must be `Deploy`, a parameter annotation
   must be `VarsSet[VarsClass]` (and is still required when the wave takes a
   parameter, because the CLI reads the variables model from it), and when
   present the variables class must be defined at module level. The file may
   declare `__all__`: when present it must be a list or tuple of strings
   containing the wave (and the variables class when declared), a literal
   list/tuple, `+` concatenation or `+=` is checked statically, and dynamic
   or conditional `__all__` values are validated after import; a file
   without `__all__` is accepted. Any nested synchronous `deploy` defined
   directly by the wave must
   take one positional parameter and be a generator; its `Host` parameter and
   `Generator[StageItem, Any]` return annotations are optional, but when
   present they are validated (a third generator output type is accepted).
   After import, the module passes through the same shared loader as the
   `wave` action: a wave with `VarsSet[VarsClass]` has its pydantic model
   identified by that parameter; the CLI checks `-D` keys against field names,
   aliases and `validation_alias`/`AliasChoices`, resolves per-host variables
   with `resolve_vars(model, LOCAL_WAVE, inventory, overrides=...)` -- defaults
   < inventory `roles["LOCAL_WAVE"]` < overrides, with the bare wave name as
   the role key -- and validates the model against the overrides even when the
   inventory is empty. A wave declared without parameters takes no variables,
   is called with no arguments, and rejects any `-D` override. The CLI calls
   (or awaits) the wave and strictly validates the
   callable it actually returns: one positional parameter and a synchronous
   generator, whose `Host` parameter and `Generator[StageItem, Any]` return
   annotations are optional but validated when present (a third generator
   output type is accepted). A deploy built by a
   helper is therefore accepted, and an unused valid `deploy` cannot mask an
   invalid return value. Unknown `-D` keys, invalid or missing variables,
   `-D` overrides on a no-`VarsSet` wave, factory exceptions, invalid AST and
   invalid returned deploys raise `WaveValidationError` before any host is
   materialized or contacted, with pydantic validation errors formatted as
   field location and message only (no offending value or documentation URL).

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
   and executed through the two-phase `run` driver (`--dry`, `--yes` and the
   confirmation prompt behave the same).
5. **Execute** the selected action against the inventory:

   ```python
   # operation: two-phase run driver
   plans, _, _hosts = await run(inventory, deploy, dry=True)   # --dry
   plans, report, _hosts = await run(inventory, deploy)        # apply

   # wave/local: barrier-aware run_waves driver
   report, _hosts = await run_waves(
       inventory, deploy, dry=True, preview_barriers=True
   )  # --dry
   report, _hosts = await run_waves(inventory, deploy)  # apply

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
│       ├── deploy.py         # deploy signature validation
│       ├── facts.py          # fact resolution and -D parameter validation/coercion
│       ├── operations.py     # operation resolution, -D coercion, one-request deploy
│       ├── waves.py          # wave resolution and source preparation
│       ├── local.py          # local Python-file waves: source preparation
│       ├── wave_loader.py    # shared wave validation and deploy construction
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
| `cli.py`        | Defines the argument parser and validates the parsed arguments (the ACTION keyword, inventory, local file/local wave, fact, operation or wave name, and options, including the repeatable `-v`/`--verbose` count in `args.verbosity`). Parses repeatable `-D`/`--define` definitions, decoding wave/local list/tuple spellings and preserving raw occurrence items for facts and operations. For `fact` the third positional becomes `fact_name` and `--dry`/`--yes` are refused; for `operation` it becomes `operation_name` and `--dry`/`--yes` are accepted; for `wave` it becomes `wave_name` and `--dry`/`--yes` are accepted; for `local` the third and fourth positionals are stored in `deploy_file`/`deploy_function`, required with `LOCAL_FILE`/`LOCAL_WAVE` labels, and `--dry`/`--yes` are accepted. The `--format {text,json}` option (default `text`) is accepted only for `wave`/`local` together with `--dry`; any other combination is a usage error. Exits with status 2 on a usage error. |
| `inventory.py`  | Reads the inventory file as UTF-8, parses it as JSON, and validates the document against the reemote inventory schema. Any failure raises `InventoryFileError` naming the path. |
| `deploy.py`     | Low-level deploy callable validation shared by `wave` and `local` (ABC-based: a callable with exactly one positional parameter and, when annotated, a `Generator` return), also exposing the synchronous-call unwrapping helper `_hook_sync_targets`. Failures raise `DeployValidationError`, which the shared wave loader wraps as `WaveValidationError` after applying the stricter synchronous generator and `Host` / `Generator[StageItem, Any]` checks. |
| `facts.py`      | Resolves `MODULE.FACT` to a class under `reemote.modules` (`resolve_fact`) and validates/coerces `-D` overrides against the fact's `process(host, ...)` signature (`validate_fact_parameters`), including list/tuple/sequence values from repeated keys, comma-separated values (with escapes) or JSON array literals. Unknown names, non-facts, unknown/missing parameters, wrong fixed-tuple lengths and unconvertible element/scalar values raise `FactValidationError` before any host is contacted. |
| `operations.py` | Resolves `MODULE.OPERATION` to a reemote async generator operation under `reemote.modules` (`resolve_operation`, exact name then snake_case fallback), validates/coerces `-D` overrides against its signature (`validate_operation_parameters`, building sequences as tuples), and wraps the operation in a one-request deploy generator (`make_operation_deploy`) yielding `OperationRequest(func=operation, kwargs=...)`. Unknown names, non-operations, unknown/missing parameters and unconvertible values raise `OperationValidationError` before any host is contacted. |
| `waves.py`      | Resolves `MODULE.WAVE` to a wave factory and its module under the `reemote.waves` package, or directly under `reemote.roles` for the `roles` namespace (`resolve_wave`, exact attribute then `<target>.WAVE` submodule fallback), locates the defining source file for optional static AST validation and delegates the rest to `wave_loader.load_wave_deploy` (`make_wave_deploy`). The shared loader validates `__all__` exports, the wave signature and `VarsSet` model, resolves per-host variables with `resolve_vars(model, "MODULE.WAVE", inventory, overrides=...)`, calls (or awaits) the factory and strictly validates the returned deploy -- the same checks as `local`, with only the wave source differing. `resolve_wave_variables`, `wave_vars_model` and `format_variable_error` are re-exported from `wave_loader` as compatibility helpers: `resolve_wave_variables` wraps `resolve_vars` directly (without the loader's `-D` key precheck or empty-inventory validation), and `wave_vars_model` is the legacy one-parameter factory-model extractor that neither accepts zero-argument waves nor checks the return annotation. Malformed/unknown names, non-callable factories, invalid exports/signatures/variables, factory exceptions and non-deploy return values raise `WaveValidationError` before any host is contacted. |
| `local.py`      | Loads a wave from a local Python file for the `local` action: reads the file as bytes and parses it with `ast` (UTF-8 BOM and PEP 263 coding cookies accepted) before import; statically validates the top-level wave signature `() -> Deploy` or `VarsSet[VarsClass] -> Deploy`, the module-level variables class when declared, optional `__all__` exports and any nested `deploy` signature via `wave_loader.validate_wave_ast`; imports the module and delegates to `wave_loader.load_wave_deploy` with the bare `LOCAL_WAVE` role key. The shared loader checks `__all__`, `-D` keys against field names, aliases and `validation_alias`/`AliasChoices`, validates the model when the inventory is empty, resolves variables with `resolve_vars(model, LOCAL_WAVE, inventory, overrides=...)`, calls (or awaits) the wave -- with no arguments and rejecting `-D` overrides when no `VarsSet` is declared -- and validates the returned callable (one positional parameter and synchronous generator; its `Host` parameter and `Generator[StageItem, Any]` return annotations are optional but validated when present, so helper-built deploys are accepted and an unused valid `deploy` cannot mask an invalid return). Failures raise `DeployLoadError` / `WaveValidationError`. |
| `wave_loader.py` | Shared validation and deploy construction for both `wave` and `local`: `PreparedWaveSource` carries the resolved wave module and source labels; `validate_wave_ast` checks optional `__all__` exports, the `def wave()` / `def wave(v: VarsSet[Model]) -> Deploy` signature, the module-level variables class and any nested `deploy(host: Host) -> Generator[StageItem, Any]`; `load_wave_deploy` performs the runtime `__all__` check, factory signature and return-annotation check, `-D` key checks against field names/aliases/`validation_alias`/`AliasChoices`, empty-inventory model validation, `resolve_vars` under the source's role key, factory call/await and strict one-host synchronous-generator deploy validation. Pydantic errors are formatted via `format_variable_error` without echoing input values; `resolve_wave_variables` and `wave_vars_model` are compatibility helpers, and a third generator output type is accepted in deploy return annotations. |
| `parameters.py` | Shared signature-based coercion for facts and operations: scalar annotation coercion (`bool`/`int`/`float`/`Literal`, pass-through strings), sequence/tuple building from repeated keys, comma-separated values (with escapes) or JSON array literals, element coercion, fixed-tuple length checks, union-with-scalar handling and per-parameter type-hint fallback. Errors name the parameter without echoing its value. |
| `overrides.py`  | Shared `-D` value syntax helpers: comma splitting with `\,`/`\\` escapes, and syntax-driven decoding for wave/local values (JSON arrays to lists, parenthesized/bare tuples to tuples, unescaped commas to element lists; scalar spellings unchanged). |
| `runner.py`     | The call sites of `reemote.run` (`execute`), `reemote.run_waves` (`execute_waves`) and `reemote.gather_fact` (`execute_fact`, which also closes every materialized host), kept in their own module so tests can stub them and run the CLI offline. Each accepts a keyword-only `on_trace` callback and, when given, wraps the driver call in `reemote.trace_events(on_trace)` so trace events reach it for that call only. |
| `output.py`     | Plain-text renderers for the CLI output (`format_detected_changes`, `format_apply_log`) and the verbosity trace renderer `format_trace(event, verbosity)`, all without colour or ANSI escapes; the shared `format_table` and `format_results` renderers live in reemote. |
| `main.py`       | Entry point `main()`: parse, load/resolve, execute, print. Owns the `try` block that converts typed errors into exit status 1, and always passes a `TracePrinter(args.verbosity)` as the runner's `on_trace` (at verbosity 0 it prints only failed-command traces) printing trace lines to stderr. For `--format json`, stdout is redirected to stderr around deploy construction (`make_wave_deploy`/`make_local_wave_deploy`, covering local module `exec_module` and factory `print()`s) and around the dry `execute_waves` call (covering generator body `print()`s), and only `format_execution_plan(report)` is printed to stdout. |
| `errors.py`     | `ReemoteCliError` base class with `InventoryFileError`, `DeployLoadError`, `DeployValidationError`, `FactValidationError`, `OperationValidationError` and `WaveValidationError`. |

## CLI parameters

`reemote` supports only the following parameters. Everything else the pyinfra
CLI offers (privilege escalation flags, SSH overrides, `--limit`, `--data`,
`--json`, ...) is out of scope.

| Parameter | Meaning |
| --------- | ------- |
| `ACTION` | Action keyword: `wave` (resolve one `MODULE.WAVE` wave factory and run its deploy through the barrier-aware `reemote.run_waves` driver), `local` (load one wave and optional pydantic variables class from a local Python file and run its deploy through the barrier-aware `reemote.run_waves` driver), `fact` (gather one reemote fact on every host), or `operation` (run one reemote operation on every host through the `run` driver). Any other value is a usage error (exit 2). |
| `INVENTORY` | Inventory file path (second positional argument). Must be an existing JSON file in the reemote inventory format, read with `encoding="utf-8"`. Only a real file path is supported: pyinfra connectors such as `@local` are not. |
| `LOCAL_FILE` | Python file path for `local` (third positional). Read as bytes and parsed with `ast` before import (UTF-8 BOM and PEP 263 coding cookies accepted; unreadable files, invalid source and module-level errors raise `DeployLoadError`). May export the wave named `LOCAL_WAVE` (and its pydantic variables class when the wave declares `VarsSet`) through `__all__`; when present, `__all__` must be a list or tuple of strings containing those names. Must define or import that variables class at module level, define the wave as `def wave()` or `def wave(v: VarsSet[Model])`, and define any nested `deploy` as a synchronous function; annotations are optional but when present are validated (`-> Deploy`, `host: Host`, `-> Generator[StageItem, Any]`); signature failures raise `WaveValidationError`. |
| `LOCAL_WAVE` | Wave name for `local` (fourth positional), for example `hello`. Names a top-level wave function in `LOCAL_FILE`. When the wave declares `VarsSet`, it is also the inventory role key (`roles[LOCAL_WAVE]`, the bare wave name, not the file path or a dotted name) and variables are resolved via `resolve_vars(model, LOCAL_WAVE, inventory, overrides=...)` (defaults < inventory `roles[LOCAL_WAVE]` < `-D` overrides); `-D` keys must be input keys pydantic binds for the model (field names when name validation is enabled or the field has no alias; string `alias`/`validation_alias`/`AliasChoices` keys when alias validation is enabled, with `validation_alias` taking precedence), unknown or missing keys raise `WaveValidationError`, and an empty inventory still validates the model. `VarsSet` is optional: a no-argument wave takes no variables and rejects `-D` overrides. The callable the wave returns is validated as a synchronous one-parameter generator whose annotations, when present, must be `Host` and `Generator[StageItem, Any]`. |
| `MODULE.FACT` | Fact name for the `fact` action (third positional). Resolved as class `FACT` in `reemote.modules.MODULE` (for example `cargo.CargoPackages` -> `reemote.modules.cargo.CargoPackages`); must be a class with a callable `process(host, ...)` method. Malformed/unknown names and non-facts raise `FactValidationError` (exit 1) before any host is contacted. |
| `MODULE.OPERATION` | Operation name for the `operation` action (third positional). Resolved as an async generator function in `reemote.modules.MODULE` (for example `cargo.Packages` -> `reemote.modules.cargo.packages`, with a CamelCase-to-snake_case fallback). Malformed/unknown names, non-operation attributes and invalid parameters raise `OperationValidationError` (exit 1) before any host is contacted. |
| `MODULE.WAVE` | Wave name for the `wave` action (third positional). Resolved as the callable `WAVE` in the `reemote.waves.MODULE` package (with a `reemote.waves.MODULE.WAVE` submodule fallback), for example `cargo.provision` -> `reemote.waves.cargo.provision`; the `roles` namespace resolves directly against `reemote.roles`, for example `roles.apache` -> `reemote.roles.apache.apache`. The resolved module receives the same checks as a `local` file (only the source differs): optional `__all__` must export the wave (and its variables class when declared), the factory is `def wave()` or `def wave(v: VarsSet[RoleVarsModel])` with a pydantic `BaseModel` subclass, the CLI resolves its variables via `resolve_vars(model, "MODULE.WAVE", inventory, overrides=...)` (defaults < inventory `roles["MODULE.WAVE"]` < `-D` overrides; a no-`VarsSet` wave rejects `-D`), calls (or awaits) the factory and strictly validates the returned deploy callable. Malformed/unknown names, non-factories, bad exports/signatures/annotations, invalid role variables, factory exceptions and non-deploy return values raise `WaveValidationError` (exit 1) before any host is contacted. |
| `-y`, `--yes` | Execute operations immediately, without prompt or checking for changes -- pyinfra's behaviour (`wave`, `local` and `operation`; rejected as a usage error for `fact`). The plan/dry phase is skipped entirely and the apply run happens straight away. |
| `--dry` | Don't execute operations on the target hosts -- pyinfra's behaviour (`wave`, `local` and `operation`; rejected as a usage error for `fact`). With the `operation` action the CLI runs the prepare phase only (`run(inventory, deploy, dry=True)`), prints the resulting plan and exits; with the `wave` and `local` actions it runs a best-effort full preview (`run_waves(inventory, deploy, dry=True, preview_barriers=True)`) that resolves fact barriers, derives checkpoints and resumes action and control barriers with stand-in values, marking assumptions `(assumed)`, lines after an assumed barrier `(estimated)`, unresolvable barriers `unknown until run` and post-assumption body failures as a per-host truncation line. No action or control runs and no command that mutates a host is sent. |
| `--format {text,json}` | Output format, default `text` (the existing plain-text output). `json` is accepted only for `wave` and `local` together with `--dry`: stdout carries exactly one deterministic machine-readable execution-plan JSON document from `reemote.plan.format_execution_plan` (schema `reemote.plan/v1`, no heading), with module, factory and generator `print()` calls and `-v` traces redirected to stderr; it never prompts or applies, and exits 0 even when the preview is incomplete or not assumption-free. Any other combination (`fact`/`operation`, `--yes` without `--dry`, or no `--dry`) is a usage error (exit 2). |
| `-v`, `--verbose` | Increase verbosity, repeatable and cumulative like pyinfra (`action="count"`, default 0 in `args.verbosity`; accepted by every action including `fact`). `-v` prints loaded fact lines (`[host] Loaded fact MODULE.FACT`) and, for `wave`/`local`, resolved and assumed barrier outcomes in the wave tree; `-vv` adds executed commands (`[host] >>> command`, shell commands, transfers and waits) and `-vvv` adds each stdout/stderr line. A failed command always prints its command line and output at any verbosity. Trace lines are plain text on stderr (stdout stays results/JSON); a silent `TracePrinter(0)` is installed when the count is 0 so failed commands are still shown. |
| `-D KEY=VALUE`, `--define KEY=VALUE` | Set a call-site role variable override (`resolve_vars(..., overrides=...)`) for `wave`/`local`, or a keyword parameter of a `fact`'s `process(host, ...)` or an `operation` function. Repeatable; each value is split on the first `=` only, a repeated key is last-wins for wave/local and scalar parameters, and `KEY=` means the empty string. A missing `=` or an empty key is a usage error (exit 2). Wave/local scalar values stay raw strings and list/tuple spellings decode to Python lists/tuples before they are passed directly to `resolve_vars` for the wave's role-variable model, with pydantic errors formatted without echoing input values; a wave without `VarsSet` (reusable or local) rejects any `-D` overrides; fact/operation values (scalar and list/tuple) are coerced/validated against the parameter's annotation before any host is contacted (operation sequences build tuples for hashable `OperationRequest` kwargs). |

`-h` / `--help` and `--version` are standard plumbing, not parameters.

### Call-site overrides (`-D` / `--define`)

`-D` follows the common *define* convention (`-D KEY=VALUE`; `--define` is
its long spelling, and argparse also accepts the attached `-DKEY=VALUE`).
The parsing rules are deliberately explicit:

- **Repeatable:** each `-D` adds one entry. Passing the same key again is
  last-wins for `wave`/`local` and scalar fact/operation
  parameters while keeping the key's original position; for fact/operation
  list/tuple parameters every occurrence is preserved and accumulates
  left-to-right. For `wave`/`local` write a list/tuple value
  in a single `-D` value using the sequence syntax below.
- **Split on the first `=` only:** `-D url=https://host/?a=b=c` sets `url` to
  `https://host/?a=b=c`.
- **Empty value:** `-D api_key=` sets `api_key` to `""` (for a pure list/tuple
  fact parameter it contributes no elements, yielding `[]` or `()`; for an
  operation sequence parameter `()`). For `wave`/`local` write
  `-D key=[]` or `-D key=()` for an empty sequence.
- **Malformed value:** a missing `=` (for example `-D listen_port`) or an
  empty key (`-D =value`) is a usage error with exit status 2. Error
  messages never echo the raw definition, since it may be a secret.
- **Scalar values for `wave`/`local`:** the shell strips quotes, so
  `-D listen_port="8080"` arrives as the string `8080` (without quote
  characters). A scalar spelling stays a raw string; `resolve_vars` validates
  it through the role's pydantic model, which coerces scalar fields (`"8080"`
  to an `int`, `"false"` to a `bool`) and leaves string fields as strings.
- **List and tuple values for `wave`/`local`:** because there is no Python
  signature to inspect at parse time, sequence values are decoded by explicit
  syntax before they are passed to `resolve_vars`: unescaped commas split into
  a list of element strings (with `\,`/`\\` escapes and no trimming), a valid
  JSON array literal becomes a list with JSON-native elements, and a
  parenthesized
  Python tuple literal or bare-token tuple (`(a,b)`, `(ssl,)`, `()`) becomes a
  tuple. `-D key=[]` is an empty list. A parenthesized scalar or non-tuple
  Python literal (for example `(unchanged)` or `("a,b")`) is not split on
  commas and stays raw. pydantic then validates the decoded list/tuple against
  the role field (Apache's tuple fields accept a list and convert it to a
  tuple). Values without these explicit sequence spellings remain raw strings;
  top-level mapping/`dict` values are still not decoded and belong in the
  inventory's `roles` mapping.
- **Delivery for `wave` and `local`:** the deduplicated mapping (scalar
  strings or decoded lists/tuples) is passed directly as `overrides` to
  `resolve_vars` for the wave's role-variable model, under `MODULE.WAVE` for
  `wave` (precedence model defaults < inventory `roles["MODULE.WAVE"]` <
  overrides) or under the bare wave name `LOCAL_WAVE` for `local` (precedence
  model defaults < inventory `roles[LOCAL_WAVE]` < overrides). For both, keys
  must be input keys pydantic binds for the model (field names when name
  validation is enabled or the field has no alias; string
  `alias`/`validation_alias`/`AliasChoices` keys when alias validation is
  enabled, with `validation_alias` taking precedence), unknown or missing
  keys are rejected, an empty inventory still validates the model, and
  pydantic/`resolve_vars` failures are wrapped as `WaveValidationError` with
  pydantic errors formatted without the offending input value. A wave (local
  or reusable) that declares no `VarsSet` takes no variables, so any `-D`
  override is rejected with `WaveValidationError`.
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
- **No value echoing (except the fact heading):** for `wave`/`local`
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
  Pydantic validation errors raised by `resolve_vars` for direct `wave` and
  `local` resolution are formatted with only the field location and message,
  omitting the offending input value and the documentation URL. `-D` values
  also appear in the invoking shell's history and process list. Prefer the
  inventory or environment reading for secrets that must not be exposed
  there.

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
| `--yes` | `run(inventory, deploy)` once | `--> Skipping change detection`, then the apply log (`format_apply_log`), and `--> Results:` (`format_results` from reemote, omitted when the report is empty) |
| default | `run(..., dry=True)`, prompt, then `run(inventory, deploy)` on confirmation | detected-changes table and note, pyinfra's `... skip this step with -y` message and `Execute?` prompt, then the apply log and results summary |

With the `wave` and `local` actions the same modes map onto `run_waves`,
printing the wave report tree (`report.tree()`, which renders planned lines in
a dry preview, applied log lines in an apply run, and barrier labels, with
resolved and assumed barrier outcomes only at `-v` and the preview markers
always shown):

| Mode | Calls | Output |
| ---- | ----- | ------ |
| `--dry` | `run_waves(inventory, deploy, dry=True, preview_barriers=True)` once | `--> Preview (wave driver, --dry: best-effort full preview; facts resolved, barriers assumed or marked unknown):` plus the wave tree |
| `--dry --format json` | `run_waves(inventory, deploy, dry=True, preview_barriers=True)` once, with stdout redirected to stderr | one machine-readable execution-plan JSON document (`reemote.plan.format_execution_plan`) on stdout, with no heading; user prints and traces go to stderr |
| `--yes` | `run_waves(inventory, deploy)` once | `--> Skipping change detection`, `--> Wave tree (apply phase):`, then `--> Results:` from `report.results()` (empty and omitted when nothing was applied) |
| default | `run_waves(..., dry=True, preview_barriers=True)`, prompt, then `run_waves(inventory, deploy)` on confirmation | best-effort preview wave tree, labelled `--> Detected changes (best-effort preview; lines after an assumed barrier are estimated):`, the prompt `Best-effort preview displayed above (assumed barriers are marked; the apply pass starts from wave 0 and may differ), skip this step with -y`, then the unmarked apply wave tree and results summary |

All output is plain text with no colour or ANSI escapes, rendered by
`reemote_cli.output` and reemote's report renderers; the inventory path and
hosts are not echoed as a banner
(the inventory is loaded and validated silently). Detected-changes cells show
`N (hosts)`; when the full list would exceed 48 characters, whole host names
are dropped from the end (sorted order) and replaced by a trailing `...`, so
the cell fits within 48 characters without cutting a host name mid-word.

The wave driver has no plan/apply split: its `dry=True` call is a best-effort
full preview (`preview_barriers=True` is passed when `dry=True`). Fact
barriers are resolved so planning continues with the values they return,
checkpoints derive their notified hosts from planned records, and action and
control barriers resume with stand-in values (marked `assumed`, with lines
after an assumed barrier marked `estimated`); a barrier whose stand-in cannot
be derived stays `unknown until run`, and a host whose body fails after an
assumption is truncated with the reason recorded. No action or control runs
and no mutating command is sent. Facts still read pre-apply state, so the
preview is advisory, not a guarantee of the apply run's changes (the apply
pass starts from wave 0 and may differ), and the CLI labels it as such. The
explicit `wave` and `local` actions use this driver rather than change
detection because the drivers differ in return contract, barrier handling and
preview semantics; a barrier-yielding role handed to the default `run` driver
fails with `DeployRequestError` pointing at `run_waves`, while a plain
barrier-free deploy still works with `run`.

With `--format json`, stdout is reserved for the single execution-plan
document: deploy construction in `async_main` (`make_wave_deploy` and
`make_local_wave_deploy`, covering local module `exec_module` and factory
`print()`s) and the dry `execute_waves` call in `waves_flow` (covering
generator body `print()`s) run under `contextlib.redirect_stdout(sys.stderr)`,
and `-v` trace output already goes to stderr. The CLI prints only
`format_execution_plan(report)` and exits 0 even when `preview.complete` or
`preview.assumption_free` is false; `--format text` output is unchanged.

The `wave` action resolves a reusable wave: before execution,
`make_wave_deploy` resolves the named module and factory, validates the same
source checks as `local` (optional `__all__` exports, wave signature,
`VarsSet` model and returned deploy -- only the source differs) through
`wave_loader.load_wave_deploy`, resolves per-host role variables from the
loaded inventory and `-D` overrides under `MODULE.WAVE`, calls (or awaits)
the factory and strictly validates the returned deploy; that deploy then runs
through the identical `run_waves` flow and output modes described above. An
`async` factory such as `roles.datadog` is awaited before the deploy is
validated.

The `local` action is the local-file counterpart of `wave`: before execution,
`make_local_wave_deploy` prepares the source (byte-based `ast` check, import
under a unique module name derived from its resolved path) and then delegates
to the same `wave_loader.load_wave_deploy` checks under the bare `LOCAL_WAVE`
role key. That deploy then runs through the identical `run_waves` flow and
output modes described above, with the wave tree and `show_outcomes`
controlled by `-v` exactly as for `wave`.

The `operation` action reuses the two-phase `run` driver: the resolved
operation is wrapped in a one-request deploy generator yielding
`OperationRequest(func=operation, kwargs=..., name=...)` for each host, with
`name` the normalized `MODULE.OPERATION` display name (for example
`cargo.packages`, never the `-D` parameter values), so `--dry`, `--yes` and
the confirmation-prompt flow map onto `run` exactly as in the table above.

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
shells suppressed. In the `wave`/`local` tree, `-v` shows resolved and assumed barrier outcomes (fact values, `assumed exit <code> (not run)`, `assumed <repr> (not run)` and `would notify <n> host(s) (assumed)`); below that the CLI passes `show_outcomes=False`, rendering just the label, while the preview markers `(assumed)`, `(estimated)`, `unknown until run` and the truncation line are always shown. The apply log and wave tree omit generated `$ command` lines (`format_apply_log` defaults to `show_commands=False`, and the CLI passes `show_commands=False` to `report.tree()`); the full command stream is rendered only by the `-vv` trace, with failed commands always shown at any verbosity.

The default mode reproduces pyinfra's interactive flow: without `--yes` the
detected changes are shown and the message line is printed above a
`Execute? [y/n] (n):` prompt; unlike pyinfra the default is no, so only an
explicit `y`/`yes` proceeds, and a declined prompt exits with status 0 having
executed nothing. A non-interactive stdin (EOF) or an interrupt counts as a
refusal, so an unattended run without `--yes` can never execute. The apply
output ends with a pyinfra-style results summary table derived from the
apply report by reemote's `format_results` (`Operation`, `Hosts`, `Success`,
`No Change`, plus `Skipped` when anything was guard-skipped, and a
`Grand total` row; there is no `Error` column because failures abort the run
before a report is produced, and an empty report renders no table).

Note that a dry run is not necessarily connection-free: the plan is computed
from facts, so an operation whose input reads a fact (e.g. apt's update-stamp
freshness gate) still gathers that fact over SSH.

## Error handling

All loading and execution happens inside the `try` block in `main`. The
handled errors, and the exit statuses:

| Situation | Error | Exit |
| --------- | ----- | ---- |
| Usage error (missing/ambiguous arguments, malformed `-D`/`--define`, rejected `--format json` combinations: on `fact`/`operation`, with `--yes` without `--dry`, or without `--dry`) | argparse message | 2 |
| Inventory missing, not UTF-8, not JSON, not the reemote schema | `InventoryFileError` | 1 |
| Local wave file missing, unreadable, invalid Python (including non-UTF-8 bytes), or module-level code raises | `DeployLoadError` | 1 |
| Deploy callable not callable or wrong signature in the low-level `deploy.py` validator (the shared wave loader wraps failures as `WaveValidationError` for `wave`/`local`) | `DeployValidationError` | 1 |
| Malformed/unknown fact name, non-fact class, unknown or missing fact parameter, or unconvertible fact parameter value | `FactValidationError` | 1 |
| Malformed/unknown operation name, non-operation attribute, unknown or missing operation parameter, or unconvertible operation parameter value | `OperationValidationError` | 1 |
| Malformed/unknown wave name, non-callable or badly annotated wave factory, invalid or incomplete `__all__` when present, wrong wave or nested deploy signature, unknown `-D` keys, `-D` overrides on a wave without `VarsSet`, invalid/missing variables (including on an empty inventory), factory exception, or a returned callable that fails the strict `Host` / `Generator[StageItem, Any]` check (a third generator output type is allowed; the same checks apply to `wave` and `local`, only the wave source differs) | `WaveValidationError` | 1 |
| Execution failure (unreachable host, failed command, privilege error, no privilege escalation tool available, operation error, deploy body breaking the yield contract) | reemote's typed errors (`HostConnectionError`, `CommandError`, `PrivilegeError`, `PrivilegeUnavailableError`, `OperationError`, `DeployRequestError`, `DeterminismError`, `InventoryError`) | 1 |
| Wave-path or role failure (role recursion, action called inside a deploy, barrier action timeout, bad role variable) | `RoleRecursionError`, `ActionInDeployError`, `ConnectionTimeoutError`, `RoleVarsError` | 1 |
| Role body hard error (e.g. a failed probe raising `ValueError`/`TypeError`) or pydantic `ValidationError` from `resolve_vars` during driver execution | plain `ValueError`/`TypeError`, caught only at the driver boundary in `_call_driver` and flattened to one-line errors (exception type when empty); CLI-side bugs of those types still traceback | 1 |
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
`wave`/`local`/`fact`/`operation` action keywords, rejection of the
removed `waves` action, the
fact-name, operation-name, wave-name and local file/wave positionals with
`LOCAL_FILE`/`LOCAL_WAVE` missing-argument labels, fact/operation
`-D` parsing (including preserving repeated occurrences for list/tuple
parameters), wave/local list/tuple decoding from
commas, escapes, JSON arrays and parenthesized tuples, rejection of the
dropped `--inventory` and `--waves` spellings, and repeatable `-D`/`--define`
parsing: first-`=` split, empty value, last-wins, malformed-value usage
errors, and token-level redaction in unrecognized-argument, ambiguous-option
and ignored-explicit-argument errors, including whitespace-containing tokens,
delimiter-containing values and non-assignment ignored payloads),
inventory loading (missing, directory, non-UTF-8, invalid JSON, schema
failures), deploy signature validation (including ABC callable checks,
parameter shapes and annotation spellings), fact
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
factory/deploy-validation error wrapping, and redaction of invalid override
values in pydantic errors), wave/local parity checks (the `wave` action
applying the same `__all__`, signature, `VarsSet`, zero-argument and strict
deploy rules to resolved modules and source files), local file wave loading
and validation
(byte-based `ast` parsing including UTF-8 BOM and PEP 263 coding cookies,
non-UTF-8/invalid-syntax/module-level errors, optional `__all__` (absent
accepted; static literal/`+`/`+=` and dynamic values validated), missing and
invalid wave/variables class/nested
deploy signatures, rejection of async deploys (nested and helper-built),
optional `VarsSet` (no-argument waves accepted and `-D` rejected),
imported/aliased variables classes and same-basename files in different
directories, helper-built deploys and strict validation of the returned
callable including an unused valid `deploy` masking an invalid return,
pydantic field names/aliases/`validation_alias`/`AliasChoices` according to
pydantic name/alias configuration, `typing.Generator` return annotations,
empty-inventory validation, unknown/missing override errors, redacted
pydantic errors (including factory-raised validation errors), bare
`LOCAL_WAVE` role binding and factory failure wrapping), and the
end-to-end `main` flows
for the `wave`, `local`, `fact` and `operation` actions: `--dry`,
`--yes`, the confirm prompt
(including EOF), plain pyinfra-style output rendering (`format_table` and
`format_results` from reemote, `format_detected_changes` and
`format_apply_log` from the CLI, including no ANSI escapes, `-` cells,
whole-host truncation within 48 characters, the conditional `Skipped` column
and hidden-by-default `$ command` lines), driver error exits on
both deploy drivers and on the fact
path (including flattened multi-line errors), fact result printing as one
host-keyed JSON block in inventory order and non-JSON `str` rendering,
`-D` overrides reaching
`resolve_vars`, a fact's keyword arguments or an operation's generated
`OperationRequest` kwargs (including wave/local list/tuple values
from commas, JSON arrays and tuple spellings, and fact/operation list values from
comma-separated and repeated keys),
`-v`/`-vv`/`-vvv` verbosity parsing and cumulative counting, `format_trace`
rendering of fact, command and output lines (including always-shown failure
output at every verbosity, missing-exit-status scp failures, ANSI stripping
and blank lines), the runner installing and restoring reemote's
`trace_events` sink around driver calls (including on error, and leaving an
outer sink untouched when `on_trace` is `None`), the `TracePrinter` being
passed to every driver at every verbosity and its trace output appearing on
stderr at the right levels for `wave`, `fact` and `operation`
(with end-to-end failed-command visibility and clean JSON stdout),
`--format {text,json}` parsing and usage validation (default `text`;
`json` accepted only for `wave`/`local` with `--dry`; `parser.error` exit 2
for every rejected combination), and the JSON flow (one parseable
execution-plan document on stdout with no heading, exit 0 with
unknown/truncated records, `--format text` matching the existing output,
trace on stderr, and stdout purity with `print()` noise in module, factory
and generator bodies), and the traceback-preserving behaviour for CLI-side
bugs.

A real run against the repository's `inventory.json` with a deploy from the
reemote examples, e.g.:

```
uv run reemote operation inventory.json cargo.Packages -D packages=ripgrep --dry
uv run reemote wave inventory.json cargo.provision -D present=True --dry
uv run reemote wave inventory.json roles.apache -D listen_port=8080 --dry
uv run reemote wave inventory.json roles.apache -D listen_port=8080 --dry --format json > plan.json
uv run reemote local inventory.json /home/kim/reemote-examples/develop/hello.py hello -D present=True --dry
uv run reemote local inventory.json /home/kim/reemote-examples/develop/hello1.py hello --dry
```

## Licence

The project is licensed under the Eclipse Public License 2.0 (EPL-2.0); see
`LICENSE` and the licence section of `README.md`.
