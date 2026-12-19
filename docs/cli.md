# The reemote CLI

`reemote` runs deploys and reusable waves and roles implemented with the
reemote library against an inventory of hosts, gathers a reemote fact on every
host, or runs one reemote operation on every host. It is modelled on the
pyinfra CLI and supports only a small subset of its parameters.

## Usage

```
reemote [OPTIONS] ACTION INVENTORY DEPLOY_FILE DEPLOY_FUNCTION
reemote [OPTIONS] wave INVENTORY MODULE.WAVE
reemote [OPTIONS] fact INVENTORY MODULE.FACT
reemote [OPTIONS] operation INVENTORY MODULE.OPERATION
```

- `ACTION` -- action keyword: `deploy` runs the default two-phase `run`
  driver, `waves` runs a barrier-aware role through the wave driver
  (`run_waves`), `wave` runs one named reusable wave from the top-level
  `reemote.waves` package (or directly from `reemote.roles` for the `roles`
  namespace) through the same wave driver, `fact` gathers one reemote fact on
  every host, and `operation` runs one reemote operation on every host.
- `INVENTORY` -- path to a JSON file in the reemote inventory format.
- `DEPLOY_FILE` -- path to a Python file containing the deploy (`deploy` and
  `waves` only).
- `DEPLOY_FUNCTION` -- name of the deploy callable in `DEPLOY_FILE` (`deploy`
  and `waves` only).
- `MODULE.WAVE` -- for `wave`, the reusable wave name, such as
  `cargo.provision` (resolved as the factory `provision` in
  `reemote.waves.cargo`) or `roles.apache` (resolved as the factory `apache` in
  `reemote.roles.apache`).
- `MODULE.FACT` -- for `fact`, the reemote fact name, such as
  `cargo.CargoPackages`.
- `MODULE.OPERATION` -- for `operation`, the reemote operation name, such as
  `cargo.Packages`.
- `-D KEY=VALUE` / `--define KEY=VALUE` -- set a call-site role variable
  override (`deploy`, `waves` and `wave`) or a fact/operation parameter (`fact`
  and `operation`); repeatable. Last-wins for `deploy`/`waves`/`wave` and
  scalar parameters. For `deploy`, `waves` and `wave`, list/tuple values use
  comma-separated elements, a JSON array or a parenthesized tuple; `wave`
  passes the decoded mapping directly to `resolve_vars` (under
  `MODULE.WAVE`); fact and operation list/tuple parameters accumulate
  repeated occurrences.
- `-v` / `--verbose` -- increase verbosity, repeatable and cumulative like
  pyinfra: `-v` prints loaded facts, `-vv` adds executed commands (shell
  commands, transfers and waits) and `-vvv` adds their output; trace lines go
  to stderr and a failed command is always shown (accepted by every action,
  including `fact`).

Display the help and the program version with:

```
reemote --help
reemote --version
```

## Parameters

reemote supports **only** the parameters below. The many other parameters the
pyinfra CLI offers are deliberately not implemented.

### ACTION (required)

The action keyword, given as the first positional argument: `deploy`
(two-phase `reemote.run`), `waves` (barrier-aware `reemote.run_waves`), `wave`
(one named reusable wave from the `reemote.waves` package, or
`reemote.roles` for the `roles` namespace, through `reemote.run_waves`),
`fact` (gather one
reemote fact on every inventory host), or `operation` (run one reemote
operation on every inventory host through the two-phase `run` driver). Any
other value is a usage error with exit status 2.

```
reemote deploy inventory.json deploy_web.py deploy
reemote waves inventory.json deploy_apache.py deploy
reemote wave inventory.json cargo.provision -D present=True
reemote wave inventory.json roles.apache -D listen_port=8080 --dry
reemote fact inventory.json cargo.CargoPackages
reemote operation inventory.json cargo.Packages -D packages=ripgrep -D present=true
```

### INVENTORY (required)

The inventory file path, given as the second positional argument:

```
reemote deploy inventory.json deploy_web.py deploy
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

### DEPLOY_FILE (required for `deploy` and `waves`)

The path of a Python file containing the deploy. The file must be valid
Python: it is loaded as a module (so `__file__` resolves and the file's own
`sys.path` setup runs), and a `SyntaxError` or an error raised by its
module-level code is reported as `ERROR: ...` with exit status 1. Not used by
the `fact`, `operation` or `wave` actions, where the third positional
is `MODULE.FACT`, `MODULE.OPERATION` or `MODULE.WAVE`.

### DEPLOY_FUNCTION (required for `deploy` and `waves`)

The name of the deploy callable within `DEPLOY_FILE`. The named object must
be a **callable with the correct parameters** -- the deploy signature:

```python
def deploy(host: Host) -> Generator[OperationRequest]:
    yield op(...)
```

A barrier-aware role (run with the `waves` action) has the same shape with a
`Generator[StageItem]` return annotation, since its body yields requests and
barriers:

```python
def deploy(host: Host) -> Generator[StageItem]:
    ...
```

The check uses the `collections.abc` ABCs: the object must be an instance of
`collections.abc.Callable`, its signature must bind exactly one positional
parameter (the host), and a return annotation, when present, must resolve to
`collections.abc.Generator`. Anything else -- a missing attribute, a
non-callable, a wrong parameter list, a non-generator annotation -- is
reported as `ERROR: ...` with exit status 1.

The module may also define a module-level synchronous `configure(inventory)`
or `configure(inventory, overrides)` callable. The name `configure` is
reserved in deploy modules: omitting it or setting `configure = None` means
no hook. When present it is called once with the loaded inventory before the
named deploy callable is looked up and validated, so a module wrapping a role
can resolve its variables with `resolve_vars` from the exact inventory the
CLI loaded (and the `-D`/`--define` overrides) and may define or rebind the
named deploy callable:

```python
def configure(inventory, overrides):
    global VARS
    VARS = resolve_vars(ApacheVars, "apache", inventory, overrides=overrides)
```

The hook takes one or two positional parameters: `inventory` (the live list
of entry dictionaries; treat it as read-only unless deliberately adjusting
the inventory before execution) and, optionally, `overrides` (a fresh
`dict[str, str]` of the parsed `-D`/`--define` overrides). A one-parameter
`configure(inventory)` hook remains valid only when no `-D` overrides are
given; supplying `-D` to a module with no hook or a one-parameter hook is a
`DeployValidationError` rather than silently dropping the overrides. A
two-parameter hook receives `{}` when no `-D` was given. The hook must be
synchronous: async or generator functions are refused, as are callable
objects, `functools.partial` wrappers, `functools.wraps` wrappers whose
`__wrapped__` chain leads to one, or `staticmethod` descriptors whose
effective call is async or a generator. A literal `classmethod(...)`
descriptor is not callable and is rejected as such, while a bound classmethod
such as `Class.configure` is inspected as a bound method. A class hook is
invoked through its constructor rather than an instance `__call__`. The hook
requires the inventory to be passed and its return value is ignored. Because
`configure` is reserved, validation errors about an existing `configure`
attribute explain the reservation and point at the `configure = None` opt-out
(or renaming an unrelated `configure`); an error about a missing hook when
`-D` was supplied tells you to define `def configure(inventory, overrides):`.
A malformed hook is reported as a `DeployValidationError` with exit status 1;
an exception raised by the hook is reported as a `DeployLoadError` naming the
file and the hook with its message flattened to one line (falling back to the
exception type when the message is empty).

### FACT_NAME (`fact` action)

For the `fact` action the third positional is the name of a reemote fact,
written `MODULE.FACT` and resolved as the class `FACT` in the reemote module
`reemote.modules.MODULE` -- for example `cargo.CargoPackages` is
`reemote.modules.cargo.CargoPackages` (defined in
`reemote/modules/cargo/cargo.py`).

The name must have exactly one `.` with identifier-shaped module and class
parts; the module must exist and expose the named class with a callable
`process(host, ...)` method. A malformed name, an unknown module or class, or
an attribute that is not a fact is reported as a `FactValidationError`
(one-line `ERROR: ...`, exit status 1) before any host is contacted:

```
reemote fact inventory.json cargo.CargoPackages
reemote fact inventory.json cargo.CargoAvailableVersion -D package=ripgrep
```

### OPERATION_NAME (`operation` action)

For the `operation` action the third positional is the name of a reemote
operation, written `MODULE.OPERATION` and resolved to an async generator
function in the reemote module `reemote.modules.MODULE` -- for example
`cargo.Packages` resolves `reemote.modules.cargo.packages` (defined in
`reemote/modules/cargo/cargo.py`). Exact attribute lookup is tried first; a
CamelCase/PascalCase spelling falls back to snake_case (`Packages` ->
`packages`, `CacheClean` -> `cache_clean`).

The name must have exactly one `.` with identifier-shaped module and operation
parts; the module must exist and expose an async generator function whose
first parameter can receive reemote's `OpContext` positionally. A malformed
name, an unknown module or operation, or an attribute that is not an operation
is reported as an `OperationValidationError` (one-line `ERROR: ...`, exit
status 1) before any host is contacted:

```
reemote operation inventory.json cargo.Packages -D packages=ripgrep -D present=true
```

### WAVE_NAME (`wave` action)

For the `wave` action the third positional is the name of a reusable reemote
wave, written `MODULE.WAVE`. It is resolved under the `reemote.waves`
package: the module `reemote.waves.MODULE` is imported and its `WAVE` attribute
is used when present; when the package does not re-export it, the matching
`reemote.waves.MODULE.WAVE` submodule is imported and searched for the `WAVE`
factory. For example `cargo.provision` resolves the `provision` factory
exported by `reemote.waves.cargo` (defined in `reemote/waves/cargo/provision.py`). The `roles` namespace
is resolved directly against `reemote.roles` instead, so `roles.apache`
resolves the `apache` factory from `reemote/roles/apache.py` with no
intermediate re-export.

A wave factory takes exactly one positional parameter annotated
`VarsSet[RoleVarsModel]` and returns a per-host deploy:

```python
def provision(v: VarsSet[CargoProvisionVars]) -> Deploy:
    def deploy(host: Host) -> Generator[StageItem]:
        ...
    return deploy
```

A factory may also be `async` (for example `roles.datadog`); the CLI awaits
it before validating the returned deploy.

The CLI reads the role-variable model from that annotation, resolves it for
every inventory host with `resolve_vars(model, "MODULE.WAVE", inventory,
overrides=...)` -- model defaults, then the host's `roles["MODULE.WAVE"]`
mapping, then the `-D`/`--define` overrides -- and calls the factory with the
resolved `VarsSet`. The returned deploy callable is validated against the same
one-host generator signature a deploy file's deploy must satisfy, and is then
run through `reemote.run_waves` with the same `--dry`, `--yes` and confirmation
flow as the `waves` action. For `cargo.provision`, `present` defaults to `True`
and an inventory entry may set per-host values under `roles`:

```json
{
  "host": "ubuntu26",
  "family": "Ubuntu",
  "connection": {
    "address": "192.168.0.113",
    "username": "supervisor",
    "known_hosts": null,
    "key_path": "~/.ssh/id_ed25519"
  },
  "roles": {"cargo.provision": {"present": false}}
}
```

```
reemote wave inventory.json cargo.provision -D present=True
reemote wave inventory.json cargo.provision -D present=False --yes
reemote wave inventory.json cargo.provision --dry
```

Resolution, role-variable validation, the factory call (including awaiting an
async factory) and deploy validation all happen before any host is contacted.
A malformed name, an unknown wave namespace, module or wave, a non-callable
attribute, a factory whose parameter is not annotated `VarsSet[Model]`, an
invalid or unknown role variable (from the inventory or `-D`), a factory that
raises while building its deploy, or a factory result that is not a valid
one-host deploy is reported as a `WaveValidationError` (one-line `ERROR: ...`,
exit status 1). Unlike `deploy`/`waves`, the `wave` action needs no
`configure` hook: the CLI resolves the role variables directly.

### `-D KEY=VALUE` / `--define KEY=VALUE` (repeatable)

Set call-site role variable overrides for `deploy`/`waves` (passed to
`resolve_vars(...)` through the deploy module's `configure(inventory,
overrides)` hook) or `wave` (passed directly to `resolve_vars(...)` under
`MODULE.WAVE`), or keyword parameters for
a `fact`'s `process(host, ...)` or an `operation`'s async generator function:

```
reemote waves inventory.json deploy_apache.py deploy -D listen_port=8080
reemote waves inventory.json deploy_datadog.py deploy -D api_key=secretkey
reemote wave inventory.json cargo.provision -D present=True
reemote wave inventory.json roles.apache -D listen_port=8080 --dry
reemote fact inventory.json cargo.CargoAvailableVersion -D package=ripgrep
reemote operation inventory.json cargo.Packages -D packages=ripgrep -D present=true
```

Parsing rules:

- **Repeatable:** `-D listen_port=8080 -D listen_port=9090` sets
  `listen_port` to `"9090"`; passing several keys sets all of them. Repeated
  keys are last-wins for `deploy`/`waves`/`wave` and scalar
  `fact`/`operation` parameters, while list/tuple `fact`/`operation`
  parameters accumulate every occurrence in CLI order (see `Fact and
  operation list and tuple parameters` below). For `deploy`/`waves`/`wave`
  write a list/tuple value in a single `-D` value using the sequence
  syntax below.
- **Split on the first `=` only:** `-D url=https://host/?a=b=c` sets `url`
  to `https://host/?a=b=c`.
- **Empty value:** `-D api_key=` sets `api_key` to the empty string `""`
  (or `[]`/`()` for a pure list/tuple fact parameter, or `()` for an operation
  sequence parameter). For `deploy`/`waves`/`wave` write `-D key=[]` or
  `-D key=()` for an empty sequence.
- **Missing `=` or empty key:** `-D listen_port` and `-D =value` are usage
  errors with exit status 2. The error message does not echo the raw
  definition, which may be a secret.
- **Scalar values for `deploy`/`waves`/`wave`:** shell quoting is
  stripped before the CLI sees the value, so `-D listen_port="8080"` arrives
  as `8080` without the quote characters. A value with no sequence syntax
  stays a raw string; `resolve_vars` validates it through the role's pydantic
  model, which coerces scalar fields (`"8080"` to an `int`, `"false"` to a
  `bool`) and keeps `str` fields as strings.
- **List and tuple values for `deploy`/`waves`/`wave`:** there is no
  Python signature to inspect at parse time, so sequence values are decoded by
  explicit syntax before the `configure(inventory, overrides)` hook (for
  `deploy`/`waves`) or `resolve_vars` (for `wave`) receives them:

  - **Comma-separated:** `-D mods_enabled=rewrite,ssl` becomes the list
    `["rewrite", "ssl"]` (pydantic validates it into a list or tuple role
    field; Apache's `mods_enabled` is a `tuple[str, ...]`). `\,` and `\\`
    escape a literal comma and backslash as for fact parameters; elements are
    not whitespace-trimmed.
  - **JSON array literal:** `-D 'ports=[80, 443]'` becomes the list
    `[80, 443]` with JSON-native element types, useful for values containing
    commas or nested JSON values (for example an array of objects).
  - **Parenthesized tuple:** `-D 'ignoreip=("127.0.0.1/8", "::1")'` and the
    bare spelling `-D 'mods_disabled=(autoindex,status)'` become tuples;
    `-D 'one=(ssl,)'` is a one-element tuple and `-D 'empty=()'` is the empty
    tuple. A valid Python tuple literal keeps its element types.

  `-D key=[]` is an empty list. A parenthesized scalar or non-tuple Python
  literal (for example `(unchanged)` or `("a,b")`) is not split on commas and
  stays raw. Other values with no unescaped comma, JSON array or parenthesized
  tuple syntax remain raw strings, so a scalar string containing a comma must
  be passed as a JSON string array item or parsed in the hook.
  Top-level mapping/`dict` values are still not decoded; set those in the
  inventory's `roles` mapping or (for `deploy`/`waves`) parse them in the hook
  before calling `resolve_vars`.
- **Fact and operation parameters for `fact`/`operation`:** each
  `-D KEY=VALUE` becomes a keyword argument to the fact's `process(host, ...)`
  or to the operation (after reemote's driver-supplied `ctx` parameter). The
  keys must match that signature's parameter names (the host/context
  parameter is supplied by the CLI and cannot be overridden); an unknown
  parameter (unless the function accepts `**kwargs`) or a missing required
  parameter is a `FactValidationError`/`OperationValidationError` with exit
  status 1. Shell quoting is stripped as above, then the raw value is coerced
  against the parameter's annotation before any host is contacted: `bool`
  accepts true-style spellings (`true`, `t`, `yes`, `y`, `on`, `1`) and
  false-style spellings (`false`, `f`, `no`, `n`, `off`, `0`), `int` and
  `float` are parsed, and `Literal` values are checked against their allowed
  values. `str`, unannotated, `Any` and mapping annotations keep the raw
  string; optional scalar types (`int | None`, `bool | None`, ...) coerce to
  the non-`None` type. List and tuple annotations (including
  `Sequence`/`Iterable`/`MutableSequence`/`Collection` variants) accept multiple
  values as described next. A value that cannot be coerced is a
  `FactValidationError`/`OperationValidationError` with exit status 1 whose
  message names the parameter but never echoes the raw value.
- **Fact and operation list and tuple parameters:** a parameter annotated
  `list[T]`, `Sequence[T]`, `MutableSequence[T]`, `Iterable[T]` or
  `Collection[T]` becomes a list for a fact (a tuple for an operation, because
  reemote's `OperationRequest` requires hashable keyword arguments); `tuple[T,
  ...]` becomes a tuple; a fixed tuple `tuple[A, B]` checks its length and
  coerces each position; bare `list`/`tuple` elements stay strings. Optional
  and union annotations are unwrapped: a union with a scalar alternative
  (`str`, `int`, `bool`, ...) keeps a single comma-free value as that scalar
  (`str` stays the raw string, `int | list[int]` coerces `3` to `3`) and turns
  comma-separated, JSON-array or repeated values into the sequence member
  (preferring list if both list and tuple are allowed; otherwise tuple when
  only tuple is allowed; for an operation every sequence result is a tuple).
  Elements are coerced against `T`/position annotations (for example
  `ports=80,443` for `list[int]` gives `[80, 443]`, while `list[str]` keeps
  `"6.2"` as text).

  Values can be written in three ways, combined left-to-right in CLI order:

  - **Comma-separated:** `-D keys=a,b,c` or `-D keys=a,b`.
  - **Repeated keys:** `-D keys=a -D keys=b` (each occurrence appends; an
    occurrence may itself be comma-separated).
  - **JSON array literal:** `-D 'keys=["a,b", "c"]'` (used when the raw
    value is a valid JSON array; elements are then coerced by `T`).

  Escapes in comma-separated values: `\,` is a literal comma and `\\` is a
  literal backslash; other backslashes are preserved verbatim. Elements are
  not whitespace-trimmed. `-D keys=` contributes no elements, so a pure list
  parameter becomes `[]` (or `()` for an operation) and a tuple parameter
  `()`. A repeated scalar key is still last-wins. Mapping annotations (such as
  `Mapping[str, str]`) are not parsed as lists and receive the raw string.
- **Delivery:** for `deploy`/`waves` the hook receives a fresh mapping in CLI
  order whose values are scalar strings or decoded lists/tuples (a repeated
  key keeps its original position and takes the last value); it may mutate
  that copy. Without a
  `configure(inventory, overrides)` hook, `-D` is refused with exit status 1.
  For `wave`, the same deduplicated mapping goes directly to `resolve_vars`
  under the dotted wave name (`MODULE.WAVE`), with no hook involved: model
  defaults, then the host's inventory `roles["MODULE.WAVE"]` mapping, then the
  `-D` overrides (last-wins). For `fact`, all occurrences (including repeated
  keys) are validated and converted to the fact's keyword arguments before
  execution: scalar keys are last-wins and list/tuple keys accumulate. For
  `operation`, all occurrences are validated and converted to the operation's
  keyword arguments before execution; the CLI wraps the operation in a
  one-request deploy generator and runs it through the same two-phase `run`
  driver as `deploy` (`--dry`, `--yes` and the confirmation prompt behave the
  same).
- **Secrets:** for `deploy`/`waves`/`wave`, the CLI's own messages never
  print parsed override values: its output, prompts and malformed `-D` errors
  exclude them, and override definitions are never displayed. For `fact`, the
  validated parameter values are shown in the single result heading (for
  example `--> Fact data for: cargo.CargoAvailableVersion(ripgrep)`), so do
  not pass secrets as fact parameters; fact validation errors never echo an
  invalid raw value. For `operation`, parameter values are not
  echoed in CLI output or errors (the generated deploy is run through the
  normal plan/run log). In addition, tokens containing `=` in
  argparse errors are redacted at token level: the part before the first `=`
  is kept and the rest replaced with `<redacted>`. In `unrecognized arguments`
  errors this keeps the name (for example `api_key=<redacted>` or
  `--unknown=<redacted>`), including tokens containing whitespace and a
  misplaced `-D` after `--`; in `ambiguous option` errors the echoed option
  token is redacted the same way (for example `--d=api_key=secret` reports
  `--d=<redacted>`), including values containing ` could match ` or
  `ignored explicit argument `; in `ignored explicit argument` errors (for
  example `--dry=api_key=secret` or `--dry=mysecret`) the payload is shown as
  `'<redacted>'`. Other unrecognized tokens may still be echoed verbatim.
  Validation errors raised by
  `resolve_vars`/pydantic inside the hook (or during direct resolution for
  `wave`), or custom hook errors, may still quote the offending value
  (the message is flattened to one line), and shell
  command lines are visible in shell history and the process list. For
  secrets that must not be exposed there, read them in the hook (or for
  `wave`, from the inventory or environment) instead of passing them
  with `-D`.
- **Option parsing:** the long spelling is `--define`; argparse also accepts
  the attached short form `-Dlisten_port=8080`. Options stop at `--`
  (everything after it is positional). A value may start with `-` as long
  as the token starts with the key (`-D token=-abc`).

### `-y` / `--yes`

Execute operations immediately, without prompt or checking for changes --
the pyinfra behaviour (the `deploy`, `waves`, `wave` and `operation`
actions; rejected as a usage error for `fact`):

```
reemote deploy inventory.json deploy_web.py deploy --yes
```

The change-detection (dry) phase is skipped entirely; the deploy runs against
the hosts straight away and the apply-phase run log is printed.

### `--dry`

Don't execute operations on the target hosts -- the pyinfra behaviour (the
`deploy`, `waves`, `wave` and `operation` actions; rejected as a usage
error for `fact`):

```
reemote deploy inventory.json deploy_web.py deploy --dry
```

The CLI runs only the prepare phase (`run(inventory, deploy, dry=True)`),
prints the resulting plan and exits with status 0. No command that mutates a
host is sent; note that planning may still gather facts over SSH when an
operation's input reads one.

With the `waves` action this is a partial preview
(`run_waves(inventory, deploy, dry=True, preview_fact_barriers=True)`):
read-only fact barriers are resolved over SSH so planning continues with the
values they return, and each host stops at the first barrier it cannot
resolve without applying (an action, checkpoint or control barrier), which is
recorded as `unknown until run`. No command that mutates a host is sent.
With the `wave` action this is the same partial preview, run on the deploy
built from the named reusable wave.

### `-v` / `--verbose` (repeatable)

Increase verbosity, following pyinfra's cumulative `-v`/`-vv`/`-vvv`
semantics:

| Flags | Trace lines printed |
| ----- | ------------------- |
| `-v` | `    [host] Loaded fact MODULE.FACT` for each fact load |
| `-vv` | also `    [host] >>> command` for each command executed (shell commands, transfers and waits) |
| `-vvv` | also each stdout and stderr line of the command, prefixed `    [host] ` |

The levels are cumulative: `-vv` includes the `-v` fact lines and `-vvv`
includes both. `-v` and `--verbose` may be repeated (`-v -v` equals `-vv`) and
combined (`-v -vv` counts three). Every action accepts the flag, including
`fact`. Trace lines are plain text on **stderr** with no colour or ANSI
escapes (remote ANSI escapes are stripped from output lines and lines are
right-stripped; a blank output line renders as the bare `    [host]` prefix),
so stdout keeps only the action's results or `fact`'s JSON block. A failed
command (non-zero exit status, or an scp failure with no exit status and
captured stderr) always prints its command line and output at every verbosity,
including the default, matching pyinfra's failure-output semantics.

The lines are emitted by the reemote library's `trace_events` hook, which
reemote-cli installs as a callback for the duration of each driver call via
`runner.execute`, `runner.execute_waves` and `runner.execute_fact` (the
runner's `on_trace` keyword). `-v` is driven by reemote's `FactTrace` events
(including nested and directly-read facts) and `-vv`/`-vvv` by `CommandTrace`
events (shell commands, transfers and waits). Elevated commands are rendered
without any askpass credential, internal askpass setup shells are not traced,
and fact lines appear only when a fact finishes loading successfully. With no
verbosity flag a silent `TracePrinter(0)` is still installed, so failed
commands are reported in the trace; it prints nothing else.

```
reemote deploy inventory.json deploy_web.py deploy -v
reemote deploy inventory.json deploy_web.py deploy -vv
reemote fact inventory.json cargo.CargoPackages -vvv
```

### The `waves` action

Run a barrier-aware role (one whose generator yields barriers -- fact probes,
actions, checkpoints or control calls -- and resumes on their results) through
`reemote.run_waves` instead of the default two-phase `reemote.run` driver:

```
reemote waves inventory.json deploy_apache.py deploy
```

The wave driver has no separate plan and apply phases: each request is planned
and applied in the same step and barrier results are delivered back to each
host's generator. Consequently its `--dry` run is a partial preview that
resolves read-only fact barriers and stops at the first barrier it cannot
resolve without applying, not a complete plan, and the default flow labels the
preview as partial before the confirmation prompt. A plain barrier-free deploy
handed to the default `run` driver still works as before; a barrier-yielding
role run with the `deploy` action fails with `DeployRequestError` telling you
to use `run_waves`.

### The `wave` action

Run one named reusable wave from reemote's `reemote.waves` package (or
directly from `reemote.roles` for the `roles` namespace, e.g. `roles.apache`)
through the same barrier-aware `reemote.run_waves` driver as `waves`:

```
reemote wave inventory.json cargo.provision -D present=True
reemote wave inventory.json cargo.provision -D present=False --yes
reemote wave inventory.json cargo.provision --dry
reemote wave inventory.json roles.apache -D listen_port=8080 --dry
```

The wave name (`MODULE.WAVE`, e.g. `cargo.provision` or `roles.apache`) is
resolved to its wave factory, the factory's `VarsSet[RoleVarsModel]` parameter gives the
role-variable model, and `resolve_vars` resolves the variables per inventory
host from model defaults, the host's `roles["MODULE.WAVE"]` mapping and the
`-D`/`--define` overrides before the factory builds the per-host deploy (an
`async` factory such as `roles.datadog` is awaited). The returned deploy is
validated and run exactly like a `waves` role: `--dry` is a
partial preview that resolves fact barriers and stops at the first barrier it
cannot resolve without applying, `--yes` applies without prompting, and the
default flow previews, prompts and applies on confirmation. Resolution,
role-variable validation, the factory call and deploy validation failures
raise `WaveValidationError` and are printed as
one-line `ERROR: ...` messages with exit status 1 before any host is
contacted.

### The `fact` action

Gather one reemote fact on every inventory host and print the results as a
single host-keyed JSON block:

```
reemote fact inventory.json cargo.CargoPackages
reemote fact inventory.json cargo.CargoAvailableVersion -D package=ripgrep
reemote fact inventory.json sysctl.Sysctl -D keys=net.ipv4.ip_forward,vm.swappiness
reemote fact inventory.json sysctl.Sysctl -D keys=net.ipv4.ip_forward -D keys=vm.swappiness
```

The fact is resolved and its `-D` parameters are validated before any host is
contacted. The CLI then materializes every inventory entry with
`Host.from_inventory`, fans the fact's `process(host, ...)` out across all
hosts concurrently with `reemote.gather_fact`, and closes every connection.
The fact action is read-only: it has no confirmation prompt and accepts
neither `--yes` nor `--dry`. It prints a single
heading `--> Fact data for: MODULE.FACT` (with the parameter values in
parentheses when supplied, for example `--> Fact data for:
cargo.CargoAvailableVersion(ripgrep)`) followed by one JSON object mapping
each host name to its result in inventory order, rendered as
`json.dumps(..., indent=4)` (non-JSON-native values are rendered with `str`).
Fact resolution, parameter validation and execution failures are reported as
one-line `ERROR: ...` messages with exit status 1, without a traceback.

### The `operation` action

Run one reemote operation on every inventory host:

```
reemote operation inventory.json cargo.Packages -D packages=ripgrep -D present=true
reemote operation inventory.json cargo.Packages -D packages=ripgrep,fd-find --dry
```

The operation is resolved and its `-D` parameters are validated and coerced
before any host is contacted. The CLI wraps the operation in a one-request
deploy generator that yields `OperationRequest(func=operation, kwargs=...,
name=...)` for each host, then runs it through the same two-phase
`reemote.run` driver as
`deploy`: `--dry` prints the plan only, `--yes` applies without prompting, and
the default flow shows the detected changes, prompts, and applies on
confirmation. Operation parameters are forwarded verbatim as keyword arguments
after reemote's `ctx` parameter; sequence values are built as tuples so the
request stays hashable. The request's display name is the normalized
`MODULE.OPERATION` (for example `cargo.Packages` becomes `cargo.packages`)
without the `-D` parameter values. Resolution, parameter validation and
execution
failures are reported as one-line `ERROR: ...` messages with exit status 1,
without a traceback.

## Calls

```
# Run one deploy against the inventory (plan first, then a confirmation prompt)
reemote deploy inventory.json deploy_web.py deploy

# Print the plan without sending any mutating command
reemote deploy inventory.json deploy_web.py deploy --dry

# Execute immediately, without the change prompt
reemote deploy inventory.json deploy_web.py deploy --yes

# Run a barrier-aware role through the wave driver
reemote waves inventory.json deploy_apache.py deploy

# Run a named reusable wave from the reemote waves package
reemote wave inventory.json cargo.provision -D present=True
reemote wave inventory.json cargo.provision -D present=False --yes

# Run a named role wave through the roles namespace
reemote wave inventory.json roles.apache -D listen_port=8080
reemote wave inventory.json roles.apache -D listen_port=8080 --dry

# Partial preview (resolves fact barriers) of a barrier-aware role or reusable wave
reemote waves inventory.json deploy_apache.py deploy --dry
reemote wave inventory.json cargo.provision --dry

# Pass call-site role variable overrides (repeatable; last-wins)
reemote waves inventory.json deploy_apache.py deploy -D listen_port=8080
reemote waves inventory.json deploy_datadog.py deploy -D api_key=secretkey -D site=datadoghq.eu

# List/tuple role variable overrides: comma-separated, JSON array or tuple syntax
reemote waves inventory.json deploy_apache.py deploy -D mods_enabled=rewrite,ssl
reemote waves inventory.json deploy_apache.py deploy -D 'mods_disabled=["autoindex", "status"]'
reemote waves inventory.json deploy_apache.py deploy -D 'ignoreip=("127.0.0.1/8", "::1")'

# Gather a reemote fact on every host
reemote fact inventory.json cargo.CargoPackages

# Gather a fact with parameters (-D KEY=VALUE becomes its keyword argument)
reemote fact inventory.json cargo.CargoAvailableVersion -D package=ripgrep

# List/tuple parameters: comma-separated, repeated keys, or a JSON array literal
reemote fact inventory.json sysctl.Sysctl -D keys=net.ipv4.ip_forward,vm.swappiness
reemote fact inventory.json sysctl.Sysctl -D keys=net.ipv4.ip_forward -D keys=vm.swappiness
reemote fact inventory.json sysctl.Sysctl -D 'keys=["net.ipv4.ip_forward", "vm.swappiness"]'

# Run one reemote operation on every host
reemote operation inventory.json cargo.Packages -D packages=ripgrep -D present=true

# Operation sequence parameters (comma-separated, repeated, or JSON array)
reemote operation inventory.json cargo.Packages -D packages=ripgrep,fd-find
reemote operation inventory.json cargo.Packages -D packages=ripgrep -D packages=fd-find
reemote operation inventory.json cargo.Packages -D 'features=["foo", "bar"]' --dry

# Increase verbosity: -v facts, -vv commands, -vvv command output (cumulative)
reemote deploy inventory.json deploy_web.py deploy -v
reemote deploy inventory.json deploy_web.py deploy -vv
reemote fact inventory.json cargo.CargoPackages -vvv
```

Running a deploy or reusable wave with the repository's example inventory:

```
uv run reemote deploy inventory.json /home/kim/reemote/examples/modules/apt/apt_update.py deploy --dry
uv run reemote wave inventory.json cargo.provision -D present=True --dry
uv run reemote wave inventory.json roles.apache -D listen_port=8080 --dry
```

## Output

Output is plain text with no colour or ANSI escapes. The inventory path and
hosts are not echoed as a banner; the inventory is loaded and validated
silently.

| Mode | Output |
| ---- | ------ |
| `fact` | `--> Fact data for: MODULE.FACT(...)` and one JSON object mapping each host in inventory order to its result |
| `--dry` (including `operation`) | `--> Detected changes:` followed by a plain-text table with columns `Operation`, `Change`, `No Change` and `Skipped` (one row per operation, each cell `-` or `N (host1, host2, ...)`; a long host list keeps whole host names and ends in `...` so the cell fits within 48 characters), then pyinfra's explanatory note |
| `waves --dry` / `wave --dry` | `--> Preview (wave driver, --dry: resolves fact barriers; stops at the first barrier it cannot resolve):` and the wave tree, with unresolvable barriers shown as `unknown until run` and resolved fact barriers showing their values |
| default (no `--yes`) | the detected-changes table and note, then the message `Detected changes displayed above, skip this step with -y` and the prompt `Execute? [y/n] (n):`; the default is no, so empty input, `n`, EOF or an interrupt declines; a declined prompt prints `Aborted: no changes were executed.` and exits 0 |
| default with `waves` / `wave` | the partial wave preview under `--> Detected changes (partial preview: resolves fact barriers; stops at the first barrier it cannot resolve):`, then the message `Partial preview displayed above (resolves fact barriers; stops at the first barrier it cannot resolve), skip this step with -y` and the prompt `Execute? [y/n] (n):` (default no) |
| `--yes` | `--> Skipping change detection`, then the apply log, and `--> Results:` |
| `--yes` or confirmed default | the apply log (`--> Starting operation: <name>` followed by aligned `[host]` lines labelled `Success`, `No changes` or `Skipped`, with the reason when known, and an indented `$ command` line for each command sent on a changed host), then `--> Results:` and the summary table |
| `--yes` or confirmed default with `waves` / `wave` | `--> Wave tree (apply phase):` and the wave tree, then `--> Results:` and the summary table from the merged wave report |
| `-v` / `-vv` / `-vvv` | in addition to the output above, plain-text trace lines on stderr: `    [host] Loaded fact MODULE.FACT` (`-v`), `    [host] >>> command` (`-vv`, shell commands, transfers and waits), and the command's stdout/stderr lines (`-vvv`), cumulative; a failed command always renders its command line and output at any verbosity |

The results summary table has columns `Operation`, `Hosts`, `Success`, `Error`
and `No Change`, plus `Skipped` only when at least one entry was skipped, and a
`Grand total` row; zero counts are shown as `-`.

## Exit codes

| Code | Meaning |
| ---- | ------- |
| 0 | The run completed, or was declined at the confirmation prompt, or `--dry` finished. |
| 1 | A reported failure: inventory or deploy loading/validation (including `configure` hook shape and hook errors, and `-D` overrides supplied without a two-parameter hook), wave resolution, role-variable validation, factory call or deploy validation (`WaveValidationError`), fact/operation resolution or parameter validation (`FactValidationError`, `OperationValidationError`), an execution error (unreachable host, failed command, privilege error, operation error, deploy contract violation, role recursion, action inside a deploy, connection timeout, bad role variable, or a failed fact command), a role body's own `ValueError`/`TypeError` or a pydantic `ValidationError` from `resolve_vars` (at the driver boundary only, so a `ValueError`/`TypeError` bug in CLI code still shows its traceback; when raised inside the `configure` hook it is wrapped as `DeployLoadError` instead, while for `wave` it is wrapped as `WaveValidationError`), or an interrupt. The reason is printed as one `ERROR: ...` line on stderr. |
| 2 | Usage error: missing arguments, an extra positional for `fact`/`operation`/`wave`, `--yes`/`--dry` with `fact`, an unknown `ACTION`, or a malformed `-D`/`--define` value (argparse prints a usage message). |
