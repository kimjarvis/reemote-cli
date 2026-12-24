# reemote-cli
Command line for configuration management

## Installation

Install [uv](https://docs.astral.sh/uv/) first, then install `reemote-cli` as a
uv tool so the `reemote` command is available on your `PATH`:

```
# From the git repository
uv tool install git+https://github.com/kimjarvis/reemote-cli.git

# Or from a local checkout
uv tool install .
```

Run it without installing:

```
uvx --from git+https://github.com/kimjarvis/reemote-cli.git reemote --help
```

Or install it into an existing uv project:

```
uv add git+https://github.com/kimjarvis/reemote-cli.git
```

For development in a local checkout, install the dependencies and run from the
project environment:

```
uv sync
uv run reemote --help
```

## Usage

```
reemote [OPTIONS] wave INVENTORY MODULE.WAVE
reemote [OPTIONS] local INVENTORY LOCAL_FILE LOCAL_WAVE
reemote [OPTIONS] fact INVENTORY MODULE.FACT
reemote [OPTIONS] operation INVENTORY MODULE.OPERATION
```

`reemote` manages the state of one or more servers using the
[reemote](https://github.com/kimjarvis/reemote) library. It runs reusable
waves and roles and waves defined in local Python files, gathers facts, or
runs operations against an inventory of hosts.

### Actions

| Action | Description |
| ------ | ----------- |
| `wave` | Run one named reusable wave from reemote's `reemote.waves` package through the `run_waves` driver, e.g. `cargo.provision` (`--dry` is a best-effort full preview: facts are resolved, barriers are assumed or marked unknown, and lines after an assumed barrier are marked estimated). The `roles` namespace resolves directly against `reemote.roles`, e.g. `roles.apache`. Wave modules receive the same validation as `local` files (optional `__all__` exports, the wave signature, `VarsSet` checking and the strict deploy requirement); only the source of the wave differs. |
| `local` | Run one wave defined in a local Python file through the `run_waves` driver (same `--dry`/`--yes`/prompt flow as `wave`). The file may declare `__all__` listing the wave (and its pydantic variables class when the wave declares `VarsSet`); a file without `__all__` is accepted; the wave must be `def wave()` or `def wave(v: VarsSet[Model])`, and the callable it returns must take one positional parameter; annotations are optional, but when present must be `-> Deploy` on the wave, `host: Host` on the deploy and `-> Generator[StageItem, Any]` as its return (a third generator output type is accepted). The wave name is the inventory `roles` key and `-D` overrides its fields; a wave without `VarsSet` takes no variables and rejects `-D` overrides. |
| `fact` | Gather one reemote fact on every inventory host and print the results as one host-keyed JSON block. Read-only: no confirmation prompt, and `--dry`/`--yes` are rejected as a usage error. |
| `operation` | Run one reemote operation on every inventory host through the two-phase `run` driver. |

### Arguments

| Argument | Description |
| -------- | ----------- |
| `INVENTORY` | Path to an existent UTF-8 JSON inventory file in the reemote inventory format. A missing or invalid inventory is reported as `ERROR:` with exit status 1 before any host is contacted. |
| `LOCAL_FILE` | Python file defining or importing a local wave and, optionally, its pydantic variables class (`local`). May declare `__all__` listing the wave (and the variables class when the wave declares `VarsSet`); when present it must contain them, and a file without `__all__` is accepted. Must define or import the variables class at module level, define the wave as `def wave()` or `def wave(v: VarsSet[Model])`, and define any nested `deploy` as a synchronous function; type annotations are optional, but when present are validated (`-> Deploy`, `host: Host`, `-> Generator[StageItem, Any]`, with a third generator output type accepted); parsed with `ast` before import (UTF-8 BOM and PEP 263 coding cookies accepted). |
| `LOCAL_WAVE` | Name of the wave function in `LOCAL_FILE` (`local`), for example `hello`. When the wave declares `VarsSet`, it is also the inventory role key: per-host variables are read from `roles[LOCAL_WAVE]`; a wave without `VarsSet` takes no variables and rejects `-D` overrides. The returned callable is validated as a synchronous one-parameter generator whose annotations, when present, must be `Host` and `Generator[StageItem, Any]` (a third generator output type is accepted), so helper-built deploys are accepted. |
| `MODULE.FACT` | Reemote fact name (`fact`), resolved as class `FACT` in `reemote.modules.MODULE`, for example `cargo.CargoPackages`. |
| `MODULE.OPERATION` | Reemote operation name (`operation`), resolved as an async generator function in `reemote.modules.MODULE`, for example `cargo.Packages` (snake_case `packages`; CamelCase/PascalCase names fall back to snake_case). |
| `MODULE.WAVE` | Reusable wave name (`wave`), resolved as the wave factory `WAVE` in `reemote.waves.MODULE`, for example `cargo.provision` (`reemote.waves.cargo.provision`). The `roles` namespace resolves directly against `reemote.roles` (with a `reemote.roles.WAVE` submodule fallback), for example `roles.apache` (`reemote.roles.apache.apache`). The wave module is validated like a `local` file: optional `__all__` must export the wave (and its variables class when the wave declares `VarsSet`), the factory is `def wave()` or `def wave(v: VarsSet[RoleVarsModel])` (annotations optional except `VarsSet`), and the returned deploy must be a synchronous one-parameter generator whose annotations, when present, must be `Host` and `Generator[StageItem, Any]` (a third generator output type is accepted); an `async` factory is awaited. |

### Options

| Option | Description |
| ------ | ----------- |
| `-h`, `--help` | Show the help message and exit. |
| `--version` | Show the program version and exit. |
| `-y`, `--yes` | Execute immediately without prompt or checking for changes (`wave`, `local`, `operation`; rejected by `fact`). |
| `--dry` | Run only the planning/preview phase; send no mutating commands (`wave`, `local`, `operation`; rejected by `fact`). For `wave`/`local` it runs a best-effort full preview: fact barriers are resolved, action and control barriers are resumed with stand-in values marked assumed (a barrier whose stand-in cannot be derived stays `unknown until run`), and lines after an assumed barrier are marked estimated. |
| `--format {text,json}` | Output format, default `text` (the existing plain-text output). `json` is accepted only for `wave` and `local` together with `--dry`: stdout carries one deterministic machine-readable execution-plan JSON document (schema `reemote.plan/v1`, no heading), while module, factory and generator `print()` calls and `-v` traces go to stderr. It never prompts or applies, and exits 0 even when the preview is incomplete or not assumption-free; any other combination is a usage error (exit 2). |
| `-v`, `--verbose` | Increase verbosity, repeatable and cumulative like pyinfra: `-v` prints loaded facts (`[host] Loaded fact MODULE.FACT`) and resolved and assumed barrier outcomes in the `wave`/`local` tree, `-vv` adds executed commands (`[host] >>> command`, for shell commands, transfers and waits) and `-vvv` adds their stdout/stderr output. A failed command always prints its command line and output at any verbosity. Accepted by every action. |
| `-D KEY=VALUE`, `--define KEY=VALUE` | Set a call-site role variable override (`wave`/`local`) or a fact/operation parameter (`fact`/`operation`). Repeatable; split on the first `=` only; a missing `=` or empty key is a usage error (exit 2). |

Verbosity is cumulative, like pyinfra's `-v`/`-vv`/`-vvv`. Trace lines are plain
text on stderr (output lines stripped of ANSI escapes and trailing whitespace,
so stdout keeps only the results or `fact`'s JSON block), prefixed with an
indented `[host]`, and come from the reemote library's `trace_events` callback:
elevated commands are printed without any askpass credential, fact lines are
emitted when a fact finishes loading (nested and directly-read facts
included), and a failed command always prints its command line and output at
any verbosity, matching pyinfra's failure-output semantics. With no verbosity
flag the trace callback is still installed but silent apart from those failed
commands.

For `wave`/`local`, scalar `-D` values stay raw strings for
the role's pydantic model; a list/tuple value must be written in a single `-D`
using comma-separated elements, a JSON array or a parenthesized tuple, and
repeated keys are last-wins. For both `wave` and `local`, the CLI reads the wave factory's
`VarsSet[Model]` parameter (when present) and calls `resolve_vars` with role
name `MODULE.WAVE` for `wave` or `LOCAL_WAVE` for `local` (the fourth
positional, for example `hello`), so per-host values live under
`roles[MODULE.WAVE]` or `roles["hello"]`; `-D` keys must be input keys
pydantic actually binds for the model (field names when name validation is
enabled or the field has no alias; string aliases or
`validation_alias`/`AliasChoices` when alias validation is enabled), unknown
keys and missing required fields raise `WaveValidationError`, and pydantic
validation errors are formatted without echoing input values (which may be
secrets). An
empty inventory still validates the model. `VarsSet` is optional for either
action: a wave declared as `def hello()` (with no parameters; annotations
such as `-> Deploy` are optional) takes no variables, may omit `__all__` (when
present, it only needs the wave name), and rejects `-D` overrides.
Thus inventory hosts may set
per-host values under `roles[MODULE.WAVE]` (for example
`roles["cargo.provision"]` or `roles["roles.apache"]`) or `roles[LOCAL_WAVE]`;
model defaults apply
when neither the inventory nor `-D` supplies a value, and `-D` overrides win
over both.

For `fact`/`operation`, `-D` values are validated and coerced against the
callable's signature before any host is contacted. List/tuple parameters
accept comma-separated elements (`-D packages=ripgrep,fd-find`), repeated keys
(`-D packages=ripgrep -D packages=fd-find`, accumulating left-to-right), or a
JSON array literal (`-D 'features=["foo", "bar"]'`); operation sequence
values become tuples so reemote request kwargs stay hashable. `KEY=` yields an
empty value or collection, and validation errors name the parameter without
echoing the raw value.

### Examples

#### `fact`

```
reemote fact inventory.json cargo.CargoPackages
```

Gathers the `CargoPackages` fact on every inventory host and prints one
host-keyed JSON block under `--> Fact data for: cargo.CargoPackages`, with hosts
in inventory order. The command is read-only; on success it exits with status 0.

```
reemote fact inventory.json cargo.CargoAvailableVersion -D package=ripgrep
```

Gathers the latest published version of the `ripgrep` crate on every host and
prints one host-keyed JSON block under `--> Fact data for: cargo.CargoAvailableVersion(ripgrep)`.

```
reemote fact inventory.json cargo.CargoPackages -vvv
```

Prints the loaded fact line (`[host] Loaded fact cargo.CargoPackages`), the
commands the fact executed and their output to stderr, leaving the JSON result
block on stdout.

#### `operation`

```
reemote operation inventory.json cargo.Packages -D packages=ripgrep -D present=true --dry
```

Resolves `cargo.Packages` to reemote's `cargo.packages` operation, coerces the
parameters to `packages="ripgrep"` and `present=True`, and runs only the plan
phase. It prints the detected-changes table, reporting the package operation as
changed (for example with reason `1 package(s) to install`) where ripgrep is
missing, without sending mutating commands.

```
reemote operation inventory.json cargo.Packages -D packages=ripgrep -D present=true --yes
```

Runs the operation on every host without prompting: ripgrep is installed where
it is missing (add `-vv` to see the `cargo install ripgrep` command in the
trace), already-present hosts report no change, and a results summary is
printed.

#### `wave`

```
reemote wave inventory.json cargo.provision -D present=True
```

Resolves the reusable `cargo.provision` wave from reemote's `reemote.waves` package,
reads its `VarsSet[CargoProvisionVars]` role-variable model, resolves
`present=True` for every inventory host, and runs the wave through
`run_waves`: it runs a best-effort full preview (fact barriers resolved, action
and control barriers assumed with marked stand-ins, lines after an assumed
barrier marked estimated) and prompts unless `--yes` is given, then installs
cargo (rustup on Ubuntu 24+, plain cargo on older Ubuntu, RedHat and Alpine)
and prints the apply-phase wave tree and results summary.
`present` defaults to
`True` and can also be set per host in the inventory under
`roles["cargo.provision"]`; a `-D` override wins over both.

```
reemote wave inventory.json cargo.provision -D present=False --yes
```

Removes cargo and its per-user toolchain directories from every inventory
host without prompting, printing the apply-phase wave tree and results summary.

```
reemote wave inventory.json cargo.provision --dry
```

Runs a best-effort full preview of the wave and prints the wave tree: fact
barriers are resolved, checkpoints are derived, and action and control
barriers are resumed with stand-in values, each marked `(assumed)` with the
lines after it marked `(estimated)`; a barrier whose stand-in cannot be
derived is shown as `unknown until run`, and a host whose body fails after an
assumption is truncated with the reason recorded. No action, control or
mutating command runs; on success (even with assumed, estimated, unknown or
truncated lines) the exit status is 0.

```
reemote wave inventory.json roles.apache -D listen_port=8080 --dry
```

Runs the `roles` namespace directly against `reemote.roles`: `roles.apache`
resolves `reemote.roles.apache.apache`, reads its `VarsSet[ApacheVars]` model
and runs the same best-effort full preview without an intermediate `waves`
re-export.
An `async` factory such as `roles.datadog` is awaited while building its
deploy.

```
reemote wave inventory.json roles.apache --dry --format json > plan.json
```

Writes the dry preview to `plan.json` as one machine-readable
execution-plan JSON document on stdout (no heading), safe to pipe into any
JSON consumer. `--format json` is only valid for `wave` and `local` with
`--dry`; user `print()` calls from module, factory and generator bodies and
`-v` traces are
redirected to stderr, and the command exits 0 even when the plan records
assumed, unknown or truncated preview data.

#### `local`

```
reemote local inventory.json develop/hello.py hello -D present=True
```

Loads the local wave file `develop/hello.py` as the wave `hello`: the file is
parsed with `ast` (UTF-8 BOM and PEP 263 coding cookies are accepted), may
list `HelloVars` and `hello` in `__all__` (when present, `__all__` must
include them), and must define the wave as
`def hello(v: VarsSet[HelloVars]) -> Deploy` with a nested synchronous
`deploy` (type annotations on the wave's return and on `deploy`'s parameter
and return are optional, but when present are validated as `Deploy`,
`host: Host` and `Generator[StageItem, Any]`, a third generator output type
is also accepted; a helper-built deploy is also accepted). The CLI resolves `HelloVars` per host from model defaults,
`roles["hello"]` in the inventory and the `-D` overrides, calls the wave and
validates the returned deploy, then runs it through the same `run_waves` flow
as `wave`:

```
reemote local inventory.json develop/hello.py hello --dry
```

The `VarsSet` parameter is optional. A wave without variables is declared
`def hello()` (annotations such as `-> Deploy` are optional), may export
itself as `__all__ = ["hello"]` or omit `__all__`, and run without `-D`
overrides:

```
reemote local inventory.json develop/hello1.py hello
```

Pydantic variable errors, unknown `-D` keys and `-D` overrides passed to a
wave without `VarsSet` are reported as one-line
`ERROR:` messages with exit status 1 before any host is contacted, and pydantic
errors omit the offending input value (which may be a secret).

See [docs/cli.md](docs/cli.md) for the complete CLI reference.

Exit status is `0` on success (or when a prompt is declined, or when a
`--dry --format json` plan is emitted even with assumed, unknown or
truncated preview data), `1` on a reported error (printed as one `ERROR:`
line on stderr), and `2` on a usage error.

## License & Intellectual Property

### License
This project is licensed under the Eclipse Public License 2.0 (EPL-2.0).
SPDX-License-Identifier: EPL-2.0

### Origin & Open Source Release
This software is part of a commercially available application. It is being released to the open source community under the EPL-2.0 to foster collaborative development, improve software reliability, and encourage community contributions and issue identification.

### Originality & Attribution
This codebase was independently developed and was inspired by the design concepts of Pyinfra by Nick Mills-Barrett. This project is an original work and does not contain, incorporate, or derive from any source code or copyrighted material of Pyinfra.
