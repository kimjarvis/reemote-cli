# The reemote CLI

`reemote` runs reusable waves and roles, and waves defined in local
Python files, implemented with the reemote library against an inventory of
hosts, gathers a reemote fact on every host, or runs one reemote operation on
every host. It is modelled on the pyinfra CLI and supports only a small subset
of its parameters.

## Usage

```
reemote [OPTIONS] wave INVENTORY MODULE.WAVE
reemote [OPTIONS] local INVENTORY LOCAL_FILE LOCAL_WAVE
reemote [OPTIONS] fact INVENTORY MODULE.FACT
reemote [OPTIONS] operation INVENTORY MODULE.OPERATION
```

- `ACTION` -- action keyword: `wave` runs one named reusable wave from the
  top-level `reemote.waves` package (or directly from `reemote.roles` for the
  `roles` namespace) through the wave driver (`run_waves`), `local` runs one
  wave from a local Python file through the same wave driver, `fact` gathers
  one reemote fact on every host, and `operation` runs one reemote operation
  on every host through the two-phase `run` driver.
- `INVENTORY` -- path to a JSON file in the reemote inventory format.
- `LOCAL_FILE` -- for `local`, the path to a Python file containing a wave
  and its pydantic variables class.
- `LOCAL_WAVE` -- for `local`, the name of the wave in `LOCAL_FILE`, such as
  `hello`; it is also the inventory `roles` key.
- `MODULE.WAVE` -- for `wave`, the reusable wave name, such as
  `cargo.provision` (resolved as the factory `provision` in
  `reemote.waves.cargo`) or `roles.apache` (resolved as the factory `apache` in
  `reemote.roles.apache`).
- `MODULE.FACT` -- for `fact`, the reemote fact name, such as
  `cargo.CargoPackages`.
- `MODULE.OPERATION` -- for `operation`, the reemote operation name, such as
  `cargo.Packages`.
- `-D KEY=VALUE` / `--define KEY=VALUE` -- set a call-site role variable
  override (`wave` and `local`) or a fact/operation parameter (`fact` and
  `operation`); repeatable. Last-wins for `wave`/`local` and scalar
  parameters. For `wave` and `local`, list/tuple values use comma-separated
  elements, a JSON array or a parenthesized tuple; both pass the decoded
  mapping directly to `resolve_vars` (under `MODULE.WAVE` or `LOCAL_WAVE`);
  pydantic errors are formatted without echoing input values. Fact and
  operation list/tuple parameters accumulate repeated occurrences.
- `-v` / `--verbose` -- increase verbosity, repeatable and cumulative like
  pyinfra: `-v` prints loaded facts and, for `wave`/`local`, also
  shows resolved barrier outcomes in the wave tree; `-vv` adds executed
  commands (shell commands, transfers and waits) and `-vvv` adds their output;
  trace lines go to stderr and a failed command is always shown (accepted by
  every action, including `fact`).
- `--format {text,json}` -- output format, default `text`. `json` is accepted
  only for `wave` and `local` with `--dry` and prints one machine-readable
  execution-plan JSON document on stdout; module, factory and generator
  `print()` calls and traces go to stderr.

Display the help and the program version with:

```
reemote --help
reemote --version
```

## Parameters

reemote supports **only** the parameters below. The many other parameters the
pyinfra CLI offers are deliberately not implemented.

### ACTION (required)

The action keyword, given as the first positional argument: `wave`
(one named reusable wave from the `reemote.waves` package, or
`reemote.roles` for the `roles` namespace, through the barrier-aware
`reemote.run_waves` driver), `local` (one wave from a local Python file
through `reemote.run_waves`), `fact` (gather one reemote fact on every
inventory host), or `operation` (run one reemote operation on every
inventory host through the two-phase `run` driver). Any other value is a
usage error with exit status 2.

```
reemote wave inventory.json cargo.provision -D present=True
reemote wave inventory.json roles.apache -D listen_port=8080 --dry
reemote local inventory.json develop/hello.py hello -D present=True
reemote local inventory.json develop/hello1.py hello
reemote fact inventory.json cargo.CargoPackages
reemote operation inventory.json cargo.Packages -D packages=ripgrep -D present=true
```

### INVENTORY (required)

The inventory file path, given as the second positional argument:

```
reemote wave inventory.json cargo.provision -D present=True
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

### LOCAL_FILE (required for `local`)

For the `local` action the third positional is a path to a Python file that
defines a wave and, when the wave declares variables, its pydantic variables
class. The file is read as bytes and
parsed with `ast` before it is imported, so Python's own source decoding
applies (a UTF-8 BOM and PEP 263 coding cookies are accepted; invalid source or
a file that raises at module level is a one-line `ERROR: ...`, exit status 1,
from `DeployLoadError`). The wave itself goes through the same checks as a
`wave` action's reusable module; only the source of the wave differs.

The AST check requires:

- an optional module `__all__`: a file without `__all__` is accepted; when
  `__all__` is present it must be a list or tuple of strings containing the
  wave -- and its variables class when the wave declares `VarsSet` (a
  literal list/tuple, `+` concatenation or `+=` is checked statically;
  dynamic or conditional `__all__` values are validated after import, where
  `__all__` must be a list or tuple of strings containing the required
  names);
- a top-level wave function named `LOCAL_WAVE` with either no parameters
  (`def hello() -> Deploy:`) or exactly one positional parameter annotated
  `VarsSet[VarsClass]` (`def hello(v: VarsSet[HelloVars]) -> Deploy:`); a
  return annotation, when present, must be `Deploy` (it may be omitted).
  Declaring `VarsSet` is optional: omitting the parameter declares a wave
  with no variables, while a wave that takes a parameter must annotate it
  `VarsSet[VarsClass]`;
- when the wave declares `VarsSet`, the named variables class defined or
  imported at module level;
- when the wave defines a nested `deploy` function, it must be synchronous;
  its parameter and return annotations are optional, but when present they
  must be `Host` and `Generator[StageItem, Any]` (a third generator output
  type, such as `None`, is also accepted).

After the module is imported and the wave is called (awaiting an `async` wave
factory), the callable it actually returns is validated: one positional
parameter and a synchronous generator function (an `async` deploy, async
generator or plain function returning a non-generator value is rejected);
when the callable annotates its parameter or return, those annotations must
be `Host` and `Generator[StageItem, Any]` (again a third generator output type
is accepted). A deploy built by
a helper is therefore accepted, and an unused valid `deploy` cannot mask an
invalid return value.

### LOCAL_WAVE (required for `local`)

For the `local` action the fourth positional is the name of the top-level wave
function in `LOCAL_FILE`, for example `hello`. The checks described here are
shared with the `wave` action; only the source of the wave and the bare
`LOCAL_WAVE` role key differ. When the wave takes a
`VarsSet[Model]` parameter, the CLI reads the variables class from it, resolves
the variables per host with `resolve_vars(model, "LOCAL_WAVE", inventory,
overrides=...)` -- model defaults, then the host's `roles[LOCAL_WAVE]` mapping,
then the `-D`/`--define` overrides -- and calls the wave with the resolved
`VarsSet`. The inventory role key is the bare `LOCAL_WAVE` name (for
`roles[LOCAL_WAVE]`), not the file path or a dotted name. A wave declared with
no parameters (`def hello() -> Deploy`) has no variables model: the CLI calls
it without arguments, ignores inventory `roles` for it, and rejects any `-D`
override with `WaveValidationError`.

For a wave with `VarsSet`, `-D` keys must be input keys pydantic actually
accepts for the model: field names when pydantic validates by name (or the
field has no alias), and string `alias`, `validation_alias` or
`AliasChoices` keys when it validates by alias, with `validation_alias`
taking precedence over `alias`; unknown keys, missing required fields and
invalid values raise `WaveValidationError` (one-line `ERROR: ...`, exit status
1) before any host is contacted. An empty inventory still validates the model
against the overrides. Pydantic validation errors are formatted with only the
field location and message, omitting the offending input value (which may be a
secret) and the documentation URL. The returned deploy is then run through
`reemote.run_waves` with the same `--dry`, `--yes` and confirmation flow as
`wave`.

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

A wave module receives the same validation as a `local` file -- only the
source of the wave differs: an optional module `__all__` must export the wave
(and its variables class when the wave declares `VarsSet`), the wave is a
top-level function with signature `def wave() -> Deploy` or
`def wave(v: VarsSet[RoleVarsModel]) -> Deploy` (annotations are optional
except the `VarsSet` parameter annotation when a parameter is present), a
declared variables class must be defined or imported at module level, a
nested `deploy` must be synchronous with optional `Host` and
`Generator[StageItem, Any]` annotations (a third generator output type is
accepted), and the returned callable must be a
synchronous one-parameter generator (annotations, when present, must be `Host`
and `Generator[StageItem, Any]`, again allowing a third output type;
helper-built deploys are accepted). Declaring
`VarsSet` is optional: a wave declared as `def wave()` takes no variables and
rejects `-D` overrides. For example:

```python
def provision(v: VarsSet[CargoProvisionVars]) -> Deploy:
    def deploy(host: Host) -> Generator[StageItem, Any]:
        ...
    return deploy
```

A factory may also be `async` (for example `roles.datadog`); the CLI awaits
it before validating the returned deploy. As for `local`, a factory that
raises while building its deploy, an invalid or unknown role variable, an
unknown `-D` key or a non-deploy return value raises `WaveValidationError`.

When the factory declares a `VarsSet[Model]` parameter, the CLI reads the
role-variable model from that annotation, resolves it for every inventory host
with `resolve_vars(model, "MODULE.WAVE", inventory, overrides=...)` -- model
defaults, then the host's `roles["MODULE.WAVE"]` mapping, then the
`-D`/`--define` overrides -- and calls the factory with the resolved `VarsSet`.
A factory declared with no parameters is called without arguments and rejects
`-D` overrides. The returned deploy callable is validated against the same
one-host generator signature a `local` wave's deploy must satisfy, and is then
run through `reemote.run_waves` with the same `--dry`, `--yes` and confirmation
flow as the `local` action. For `cargo.provision`, `present` defaults to `True`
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

Resolution, `__all__`/signature checks, role-variable validation, the factory
call (including awaiting an async factory) and strict deploy validation all
happen before any host is contacted. A malformed name, an unknown wave
namespace, module or wave, a non-callable attribute, a module whose `__all__`
does not export the wave (and its variables class when the wave declares
`VarsSet`), a wave with an invalid signature (including a parameter, when
present, not annotated `VarsSet[Model]`), an invalid or unknown role variable
(from the inventory or `-D`), a factory that raises while building its deploy,
or a factory result that is not a valid one-host deploy is reported as a
`WaveValidationError` (one-line `ERROR: ...`, exit status 1). Pydantic
role-variable errors are formatted with field location and message only,
omitting the offending input value (which may be a secret) and its
documentation URL. The CLI resolves the role variables directly.

### `-D KEY=VALUE` / `--define KEY=VALUE` (repeatable)

Set call-site role variable overrides for `wave` (passed directly to
`resolve_vars(...)` under `MODULE.WAVE`) or `local` (passed directly to
`resolve_vars(...)` under `LOCAL_WAVE`), or keyword parameters for
a `fact`'s `process(host, ...)` or an `operation`'s async generator function:

```
reemote wave inventory.json cargo.provision -D present=True
reemote wave inventory.json roles.apache -D listen_port=8080 --dry
reemote local inventory.json develop/hello.py hello -D present=True
reemote fact inventory.json cargo.CargoAvailableVersion -D package=ripgrep
reemote operation inventory.json cargo.Packages -D packages=ripgrep -D present=true
```

Parsing rules:

- **Repeatable:** `-D listen_port=8080 -D listen_port=9090` sets
  `listen_port` to `"9090"`; passing several keys sets all of them. Repeated
  keys are last-wins for `wave`/`local` and scalar
  `fact`/`operation` parameters, while list/tuple `fact`/`operation`
  parameters accumulate every occurrence in CLI order (see `Fact and
  operation list and tuple parameters` below). For
  `wave`/`local` write a list/tuple value in a single `-D`
  value using the sequence syntax below.
- **Split on the first `=` only:** `-D url=https://host/?a=b=c` sets `url`
  to `https://host/?a=b=c`.
- **Empty value:** `-D api_key=` sets `api_key` to the empty string `""`
  (or `[]`/`()` for a pure list/tuple fact parameter, or `()` for an operation
  sequence parameter). For `wave`/`local` write `-D key=[]`
  or `-D key=()` for an empty sequence.
- **Missing `=` or empty key:** `-D listen_port` and `-D =value` are usage
  errors with exit status 2. The error message does not echo the raw
  definition, which may be a secret.
- **Scalar values for `wave`/`local`:** shell quoting is
  stripped before the CLI sees the value, so `-D listen_port="8080"` arrives
  as `8080` without the quote characters. A value with no sequence syntax
  stays a raw string; `resolve_vars` validates it through the role's pydantic
  model, which coerces scalar fields (`"8080"` to an `int`, `"false"` to a
  `bool`) and keeps `str` fields as strings.
- **List and tuple values for `wave`/`local`:** there is no
  Python signature to inspect at parse time, so sequence values are decoded by
  explicit syntax before they are passed to `resolve_vars`:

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
  be passed as a JSON string array item or decoded in the inventory's `roles`
  mapping. Top-level mapping/`dict` values are still not decoded; set those
  in the inventory's `roles` mapping.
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
- **Delivery:** for `wave`, the deduplicated mapping goes directly to
  `resolve_vars` under the dotted wave name (`MODULE.WAVE`): model defaults,
  then the host's inventory `roles["MODULE.WAVE"]` mapping, then the `-D`
  overrides (last-wins). For `local`, the same deduplicated mapping goes
  to `resolve_vars` under the bare fourth positional `LOCAL_WAVE` (for
  example `hello`), so precedence is model defaults < inventory
  `roles[LOCAL_WAVE]` < `-D` overrides; accepted keys include field names and
  pydantic aliases/validation aliases. `VarsSet` is optional for both `wave`
  and `local`: a wave declared with no parameters (annotations such as
  `-> Deploy` are optional) takes no variables, so any `-D` override is
  rejected with `WaveValidationError`. For `fact`, all occurrences (including repeated
  keys) are validated and converted to the fact's keyword arguments before
  execution: scalar keys are last-wins and list/tuple keys accumulate. For
  `operation`, all occurrences are validated and converted to the operation's
  keyword arguments before execution; the CLI wraps the operation in a
  one-request deploy generator and runs it through the two-phase `run`
  driver (`--dry`, `--yes` and the confirmation prompt behave the same).
- **Secrets:** for `wave`/`local`, the CLI's own messages never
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
  For `wave` and `local`, pydantic validation errors are formatted with
  only field location and message (no input value or documentation URL),
  and unknown keys name only the key. Shell command lines are visible in
  shell history and the process list. For secrets that must not be exposed
  there, read them for `wave`/`local` from the inventory or environment
  instead of passing them with `-D`.
- **Option parsing:** the long spelling is `--define`; argparse also accepts
  the attached short form `-Dlisten_port=8080`. Options stop at `--`
  (everything after it is positional). A value may start with `-` as long
  as the token starts with the key (`-D token=-abc`).

### `-y` / `--yes`

Execute operations immediately, without prompt or checking for changes --
the pyinfra behaviour (the `wave`, `local` and
`operation` actions; rejected as a usage error for `fact`):

```
reemote wave inventory.json cargo.provision --yes
```

The change-detection (dry) phase is skipped entirely; the deploy runs against
the hosts straight away and the apply-phase run log is printed.

### `--dry`

Don't execute operations on the target hosts -- the pyinfra behaviour (the
`wave`, `local` and `operation` actions; rejected as a
usage error for `fact`):

```
reemote operation inventory.json cargo.Packages -D packages=ripgrep --dry
```

With the `operation` action the CLI runs only the prepare phase
(`run(inventory, deploy, dry=True)`), prints the resulting plan and exits
with status 0. No command that mutates a host is sent; note that planning may
still gather facts over SSH when an operation's input reads one.

With the `wave` and `local` actions this is a best-effort full preview
(`run_waves(inventory, deploy, dry=True, preview_barriers=True)`): fact
barriers are resolved over SSH so planning continues with the values they
return, checkpoints are derived, and action and control barriers are resumed
with stand-in values so planning continues past them. Each assumption is
marked `(assumed)`, every line after an assumed barrier on that host is
marked `(estimated)`, a barrier whose stand-in cannot be derived is recorded
as `unknown until run`, and a host whose body fails after an assumption is
truncated with a `preview stopped after assumed barrier: <reason>` line. No
action or control runs and no command that mutates a host is sent. The
preview runs on the deploy built from the named reusable or local wave.

### `--format {text,json}`

Output format, default `text` (the existing plain-text output):

```
reemote wave inventory.json roles.apache --dry --format json > plan.json
```

With `json`, stdout carries exactly one machine-readable execution-plan JSON
document (schema `reemote.plan/v1`) and nothing else: no heading, no
trailing prose. It is accepted only for the `wave` and `local` actions
together with `--dry`, because it is a one-shot planning output that never
prompts and never applies; `--format json` on `fact` or `operation`, with
`--yes` without `--dry`, or in an interactive run (no `--dry`) is a usage
error (exit 2). The document is the deterministic rendering
(`reemote.plan.format_execution_plan`) of the dry wave report:

- `phase` is `"preview"` and `preview` reports `complete`,
  `assumption_free`, `assumed_barriers`, `unknown_barriers`,
  `truncated_hosts` and the `barriers` mode (`"assumed"` for a full
  preview);
- `hosts` lists the hosts in first-appearance order and `records` lists the
  step, barrier and truncated records in report order;
- user `print()` calls in module, factory and generator bodies, `-v` trace
  lines and diagnostics go to **stderr**, so stdout keeps only the JSON
  document and can be piped straight into a JSON consumer;
- it exits 0 even when `preview.complete` or `preview.assumption_free` is
  false (unknown barriers, truncations and assumed barriers are report data,
  not failures).

`--format text` (the default) is unchanged, including its heading and wave
tree.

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

For `wave` and `local`, `-v` also shows each resolved and assumed barrier outcome in the wave tree: a resolved fact value, an assumed action's `assumed exit <code> (not run)`, an assumed control's `assumed <repr> (not run)`, and an assumed checkpoint's `would notify <n> host(s) (assumed)`. Below `-v` a resolved or assumed barrier shows just `    barrier: label` with its `(assumed)`/`(estimated)` markers; the preview markers `(assumed)`, `(estimated)`, `unknown until run` and the truncation line are always shown.

The apply log and wave tree omit generated `$ command` lines; raw commands appear only in the `-vv` trace (with failed commands always shown at any verbosity).

```
reemote operation inventory.json cargo.Packages -v
reemote operation inventory.json cargo.Packages -vv
reemote fact inventory.json cargo.CargoPackages -vvv
```

### The `wave` action

Run one named reusable wave from reemote's `reemote.waves` package (or
directly from `reemote.roles` for the `roles` namespace, e.g. `roles.apache`)
through reemote's barrier-aware `reemote.run_waves` driver. The wave driver
has no separate plan and apply phases -- each request is planned and applied
in the same step and barrier results are delivered back to each host's
generator -- so its `--dry` run is a best-effort full preview: fact barriers
are resolved, checkpoints derived, and action and control barriers resumed
with stand-in values marked assumed, with estimated lines, `unknown until
run` barriers and per-host truncation as described under `--dry`. It is
advisory, not a guarantee of the apply pass. A barrier-yielding role handed
to the default `run` driver fails with `DeployRequestError` telling you to
use `run_waves`.

```
reemote wave inventory.json cargo.provision -D present=True
reemote wave inventory.json cargo.provision -D present=False --yes
reemote wave inventory.json cargo.provision --dry
reemote wave inventory.json roles.apache -D listen_port=8080 --dry
```

The wave name (`MODULE.WAVE`, e.g. `cargo.provision` or `roles.apache`) is
resolved to its wave module and factory, which receive the same validation as
a `local` file (optional `__all__` exports, the wave signature, `VarsSet`
checking and the strict deploy requirement); only the source of the wave
differs. When the factory declares a `VarsSet[RoleVarsModel]` parameter, that
parameter gives the role-variable model, and `resolve_vars` resolves the
variables per inventory host from model defaults, the host's
`roles["MODULE.WAVE"]` mapping and the `-D`/`--define` overrides before the
factory builds the per-host deploy (an `async` factory such as
`roles.datadog` is awaited); a factory declared with no parameters takes no
variables and rejects `-D` overrides. The returned deploy is validated and run
through `run_waves`: `--dry` is a best-effort full preview (facts resolved,
barriers assumed or marked unknown, lines after an assumed barrier marked
estimated), `--yes` applies without prompting, and the default flow previews,
prompts and applies on confirmation. Resolution, `__all__`/signature checks, role-variable
validation, the factory call and deploy validation failures raise
`WaveValidationError` and are printed as one-line `ERROR: ...` messages with
exit status 1 before any host is contacted.

### The `local` action

Run one wave defined in a local Python file through the barrier-aware
`reemote.run_waves` driver:

```
reemote local inventory.json develop/hello.py hello -D present=True
reemote local inventory.json develop/hello.py hello --dry
```

The third positional (`LOCAL_FILE`) is a Python file containing a top-level
wave factory and, when the wave declares variables, its pydantic variables
class; the fourth (`LOCAL_WAVE`) names the wave in that file. Apart from the
source of the wave, it goes through the same shared checks as the `wave`
action. Before the file is imported it is read as bytes and
parsed with `ast` (so UTF-8 BOM and PEP 263 coding cookies work and invalid
source is a single `ERROR:` with exit status 1): it may declare `__all__`,
which when present must list the wave -- and its variables class when it
declares `VarsSet` -- the wave must be declared as `def hello()` or
`def hello(v: VarsSet[HelloVars])`, and a nested `deploy` method, when
present, must be synchronous; their annotations are optional but, when
present, the wave must return `Deploy` and `deploy` must be `def deploy(host:
Host) -> Generator[StageItem, Any]` (a third generator output type is allowed).
After the factory runs, the callable it
returns is validated (one positional parameter and synchronous generator; when
annotated, its parameter must be `Host` and its return
`Generator[StageItem, Any]`), so helper-built deploys are accepted and a
wrong return value is rejected even if a valid `deploy` also exists in the
file. When the wave declares `VarsSet`, role variables are resolved with
`resolve_vars(model, LOCAL_WAVE, inventory, overrides=...)`: model defaults <
host `roles[LOCAL_WAVE]` < `-D` overrides. `-D` keys must be field names or
pydantic aliases/validation aliases; unknown keys and invalid or missing
fields raise `WaveValidationError` (pydantic error inputs are redacted) before
any host is contacted; an empty inventory still validates the model. A wave
declared without `VarsSet` is called with no arguments and rejects `-D`
overrides. The resolved deploy
runs through `run_waves` with the same `--dry`, `--yes` and confirmation flow
as `wave`.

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
name=...)` for each host, then runs it through the two-phase `reemote.run`
driver: `--dry` prints the plan only, `--yes` applies without prompting, and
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
# Run a named reusable wave from the reemote waves package
reemote wave inventory.json cargo.provision -D present=True
reemote wave inventory.json cargo.provision -D present=False --yes

# Run a wave defined in a local Python file
reemote local inventory.json develop/hello.py hello -D present=True
reemote local inventory.json develop/hello.py hello --dry
reemote local inventory.json develop/hello1.py hello

# Run a named role wave through the roles namespace
reemote wave inventory.json roles.apache -D listen_port=8080
reemote wave inventory.json roles.apache -D listen_port=8080 --dry

# Best-effort preview (facts resolved, barriers assumed or marked unknown) of a reusable wave
reemote wave inventory.json cargo.provision --dry

# Write the dry preview as a machine-readable plan (stdout is one JSON document)
reemote wave inventory.json roles.apache --dry --format json > plan.json

# Pass call-site role variable overrides (repeatable; last-wins)
reemote wave inventory.json roles.apache -D listen_port=8080
reemote wave inventory.json roles.apache -D listen_port=8080 -D listen_port=9090

# List/tuple role variable overrides: comma-separated, JSON array or tuple syntax
reemote wave inventory.json roles.apache -D mods_enabled=rewrite,ssl
reemote wave inventory.json roles.apache -D 'mods_disabled=["autoindex", "status"]'
reemote wave inventory.json roles.apache -D 'mods_disabled=(autoindex,status)'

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
reemote operation inventory.json cargo.Packages -v
reemote operation inventory.json cargo.Packages -vv
reemote fact inventory.json cargo.CargoPackages -vvv
```

Running a reusable wave with the repository's example inventory:

```
uv run reemote wave inventory.json cargo.provision -D present=True --dry
uv run reemote wave inventory.json roles.apache -D listen_port=8080 --dry
uv run reemote local inventory.json /home/kim/reemote-examples/develop/hello.py hello -D present=True --dry
uv run reemote local inventory.json /home/kim/reemote-examples/develop/hello1.py hello --dry
```

## Output

Output is plain text with no colour or ANSI escapes. The inventory path and
hosts are not echoed as a banner; the inventory is loaded and validated
silently.

| Mode | Output |
| ---- | ------ |
| `fact` | `--> Fact data for: MODULE.FACT(...)` and one JSON object mapping each host in inventory order to its result |
| `--dry` (including `operation`) | `--> Detected changes:` followed by a plain-text table with columns `Operation`, `Change`, `No Change` and `Skipped` (one row per operation, each cell `-` or `N (host1, host2, ...)`; a long host list keeps whole host names and ends in `...` so the cell fits within 48 characters), then pyinfra's explanatory note |
| `wave --dry` / `local --dry` | `--> Preview (wave driver, --dry: best-effort full preview; facts resolved, barriers assumed or marked unknown):` and the wave tree, with assumed barriers shown as `(assumed)`, lines after an assumed barrier as `(estimated)`, unresolvable barriers as `unknown until run`, truncations as `    preview stopped after assumed barrier: <reason>`, and resolved and assumed barrier outcomes shown only with `-v` (otherwise just the label with its markers) |
| `wave --dry --format json` / `local --dry --format json` | one machine-readable execution-plan JSON document on stdout (schema `reemote.plan/v1`, deterministic, no heading); module, factory and generator `print()` calls and `-v` traces go to stderr |
| default (no `--yes`) | the detected-changes table and note, then the message `Detected changes displayed above, skip this step with -y` and the prompt `Execute? [y/n] (n):`; the default is no, so empty input, `n`, EOF or an interrupt declines; a declined prompt prints `Aborted: no changes were executed.` and exits 0 |
| default with `wave` / `local` | the best-effort wave preview under `--> Detected changes (best-effort preview; lines after an assumed barrier are estimated):`, then the message `Best-effort preview displayed above (assumed barriers are marked; the apply pass starts from wave 0 and may differ), skip this step with -y` and the prompt `Execute? [y/n] (n):` (default no); accepting runs the apply pass from wave 0, whose tree is unmarked and may differ from the preview |
| `--yes` | `--> Skipping change detection`, then the apply log, and `--> Results:` |
| `--yes` or confirmed default | the apply log (`--> Starting operation: <name>` followed by aligned `[host]` lines labelled `Success`, `No changes` or `Skipped`, with the reason when known; generated `$ command` lines are not shown), then `--> Results:` and the summary table |
| `--yes` or confirmed default with `wave` / `local` | `--> Wave tree (apply phase):` and the wave tree, then `--> Results:` and the summary table from the merged wave report |
| `-v` / `-vv` / `-vvv` | in addition to the output above, plain-text trace lines on stderr: `    [host] Loaded fact MODULE.FACT` (`-v`), `    [host] >>> command` (`-vv`, shell commands, transfers and waits), and the command's stdout/stderr lines (`-vvv`), cumulative; a failed command always renders its command line and output at any verbosity |

The results summary table is rendered by reemote's `format_results` (and
`report.results()` for the wave actions) with columns `Operation`, `Hosts`,
`Success` and `No Change`, plus `Skipped` only when at least one entry was
skipped, and a `Grand total` row; zero counts are shown as `-`. There is no
`Error` column because a failure aborts the run before a report is produced,
and an empty report (no applied entries) omits the `--> Results:` heading and table.

## Exit codes

| Code | Meaning |
| ---- | ------- |
| 0 | The run completed, or was declined at the confirmation prompt, or `--dry` finished (including a best-effort preview containing assumed, estimated, unknown or truncated lines, which are report data, not failures); `--format json` likewise exits 0 when the plan's preview is incomplete or not assumption-free. |
| 1 | A reported failure: inventory loading/validation, wave resolution and local wave file loading/validation (missing/non-UTF-8/syntax errors as `DeployLoadError`; AST/invalid `__all__`/wave/deploy signature, role-variable and strict deploy validation errors as `WaveValidationError`, shared by `wave` and `local`), role-variable validation (pydantic inputs redacted for `wave`/`local`), factory call or deploy validation (`WaveValidationError`), fact/operation resolution or parameter validation (`FactValidationError`, `OperationValidationError`), an execution error (unreachable host, failed command, privilege error or unavailable privilege escalation tool, operation error, deploy contract violation, role recursion, action inside a deploy, connection timeout, bad role variable, or a failed fact command), a role body's own `ValueError`/`TypeError` or a pydantic `ValidationError` from `resolve_vars` (at the driver boundary only, so a `ValueError`/`TypeError` bug in CLI code still shows its traceback; for `wave`/`local` it is wrapped as `WaveValidationError`), or an interrupt. The reason is printed as one `ERROR: ...` line on stderr. |
| 2 | Usage error: missing arguments, an extra positional for `fact`/`operation`/`wave`/`local`, `--yes`/`--dry` with `fact`, `--format json` outside `wave`/`local` with `--dry` (on `fact`/`operation`, with `--yes` without `--dry`, or without `--dry`), an unknown `ACTION`, or a malformed `-D`/`--define` value (argparse prints a usage message). |
