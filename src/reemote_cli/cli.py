# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Argument parsing for the ``reemote`` CLI.

The interface is a deliberately small subset of the pyinfra CLI (``reemote``
is modelled on pyinfra but supports far fewer parameters):

- ``ACTION`` -- the keyword selecting the operation: ``wave`` to
  run one named reusable wave from the ``waves`` package (or
  ``reemote.roles`` for the ``roles`` namespace) through ``run_waves``,
  ``local`` to run one wave from a local Python file through ``run_waves``,
  ``fact`` to gather one reemote fact on every host, or ``operation`` to run
  one reemote operation on every host.
- ``INVENTORY`` -- the inventory JSON file path; only a real file in the
  reemote inventory format is supported, no pyinfra ``@local``-style
  connectors.
- ``FACT_NAME`` -- for the ``fact`` action, the third positional is
  ``MODULE.FACT`` (for example ``cargo.CargoPackages``).
- ``OPERATION_NAME`` -- for the ``operation`` action, the third positional is
  ``MODULE.OPERATION`` (for example ``cargo.Packages``; the snake_case
  operation function ``packages`` is resolved when the exact name is not an
  operation).
- ``WAVE_NAME`` -- for the ``wave`` action, the third positional is
  ``MODULE.WAVE`` (for example ``cargo.provision`` or ``roles.apache``),
  resolved as the wave factory ``WAVE`` in the ``reemote.waves.MODULE``
  package, or directly in ``reemote.roles`` for the ``roles`` namespace.
- ``LOCAL_FILE`` / ``LOCAL_WAVE`` -- for the ``local`` action, the third
  positional is the path to a Python file containing a wave and its pydantic
  variables class, and the fourth positional names the wave in that file.
- ``-y`` / ``--yes`` -- execute immediately, without prompt or change check
  (the ``wave``, ``local`` and ``operation`` actions).
- ``--dry`` -- stop after the prepare phase or preview; send no mutating
  command (the ``wave``, ``local`` and ``operation`` actions). The
  ``operation`` action uses the two-phase ``run`` flow (prepare only); the
  ``wave`` and ``local`` actions run a best-effort full preview through
  ``run_waves`` -- facts resolved, barriers assumed or marked unknown, and
  lines after an assumed barrier marked estimated.
- ``--format {text,json}`` -- output format, default ``text`` (the existing
  output). ``json`` is accepted only for ``wave`` and ``local`` together with
  ``--dry``: stdout carries exactly one machine-readable execution-plan JSON
  document (``reemote.plan``), with user ``print()`` calls and ``-v`` traces
  redirected to stderr. Any other combination is a usage error (exit 2).
- ``-v`` / ``--verbose`` -- increase verbosity, repeatable and cumulative
  like pyinfra: ``-v`` prints loaded facts (and resolved and assumed barrier
  outcomes in the ``wave``/``local`` tree), ``-vv`` adds the commands
  executed (shell commands, transfers and waits) and ``-vvv`` adds their
  output. Trace lines go to stderr so stdout keeps the structured result;
  a failed command always prints its command line and output, even at
  verbosity 0. Accepted by every action, including ``fact``.
- ``-D`` / ``--define KEY=VALUE`` -- set a call-site role variable override,
  or a fact/operation parameter. Repeatable; each value is split on the first
  ``=`` only. For wave/local a scalar value stays a raw string
  for the role model to coerce, while a list/tuple spelling (unescaped
  commas, a JSON array, or a parenthesized tuple) decodes to a Python
  list/tuple before ``resolve_vars`` receives it. For fact and
  operation the raw value is coerced against the callable parameter
  annotation, with list and tuple parameters accepting comma-separated
  elements, JSON arrays and repeated keys; operation sequence parameters
  become tuples because reemote request kwargs must be hashable. ``KEY=``
  sets the empty string (or an empty collection for pure list/tuple
  parameters). A repeated key is last-wins for scalar overrides;
  list/tuple fact/operation parameters accumulate repeated occurrences in
  order. A missing ``=`` or an empty key is a usage error.

``-h``/``--help`` and ``--version`` are standard plumbing, not parameters.
Parsing failures exit with status 2 (argparse's convention) after printing a
usage message; ``parse_args`` returns a populated namespace or raises
``SystemExit``.
"""

import argparse
from typing import Any

from reemote_cli import __version__
from reemote_cli.overrides import decode_override_value

PROGRAM = "reemote"

EXAMPLES = """\
examples:

  # Run a wave defined in a local Python file
  reemote local inventory.json develop/hello.py hello -D present=True

  # Run a named reusable wave from the reemote waves package
  reemote wave inventory.json cargo.provision -D present=True
  reemote wave inventory.json cargo.provision -D present=False --yes

  # Run a role through the wave action with the roles.<role> namespace
  reemote wave inventory.json roles.apache -D listen_port=8080
  reemote wave inventory.json roles.apache -D listen_port=8080 --dry

  # Best-effort preview (facts resolved, barriers assumed or marked unknown)
  reemote wave inventory.json cargo.provision --dry
  reemote wave inventory.json roles.apache -v --dry

  # Write the dry preview as a machine-readable plan (stdout is one JSON document)
  reemote wave inventory.json roles.apache --dry --format json > plan.json

  # Set a call-site role variable override (repeatable; a repeated key is last-wins)
  reemote wave inventory.json roles.apache -D listen_port=8080
  reemote wave inventory.json roles.apache -D listen_port=8080 -D state=restarted

  # List/tuple role variables accept comma-separated, JSON array or tuple syntax
  reemote wave inventory.json roles.apache -D mods_enabled=rewrite,ssl
  reemote wave inventory.json roles.apache -D 'mods_enabled=("rewrite", "ssl")'

  # Gather a reemote fact on every inventory host
  reemote fact inventory.json cargo.CargoPackages

  # Gather a fact with parameters (-D KEY=VALUE becomes its keyword argument)
  reemote fact inventory.json cargo.CargoAvailableVersion -D package=ripgrep

  # List/tuple parameters accept comma-separated values or repeated -D keys
  reemote fact inventory.json sysctl.Sysctl -D keys=net.ipv4.ip_forward,vm.swappiness
  reemote fact inventory.json sysctl.Sysctl -D keys=net.ipv4.ip_forward -D keys=vm.swappiness

  # Run one reemote operation on every host, passing its parameters as kwargs
  reemote operation inventory.json cargo.Packages -D packages=ripgrep -D present=true

  # Operation sequence parameters become hashable tuples for reemote
  reemote operation inventory.json cargo.Packages -D packages=ripgrep,fd-find --dry

  # Increase verbosity: -v facts, -vv commands, -vvv command output (on stderr)
  reemote fact inventory.json cargo.CargoPackages -vvv"""


def _redact_assignment(token: str) -> str:
    """Redact the value part of a token containing ``=``."""
    name, separator, _ = token.partition("=")
    if not separator:
        return token
    return f"{name}=<redacted>"


class _RedactingArgumentParser(argparse.ArgumentParser):
    """Argument parser that hides ``NAME=VALUE`` values in parse errors.

    argparse echoes raw argv in its ``unrecognized arguments``, ``ambiguous
    option`` and ``ignored explicit argument`` messages. A misplaced or
    mistyped ``-D``/``--define`` value may be a secret, so assignment tokens
    are redacted at token level before argparse joins them with spaces (which
    keeps tokens containing whitespace intact), preserving the name before
    ``=``. This CLI's own malformed ``-D`` messages never include the raw
    definition and pass through unchanged.
    """

    def parse_known_args(self, args=None, namespace=None):
        namespace, extras = super().parse_known_args(args, namespace)
        return namespace, [_redact_assignment(token) for token in extras]

    def error(self, message: str) -> None:
        ignored = "ignored explicit argument "
        ambiguous = "ambiguous option: "
        ignored_at = message.find(ignored)
        ambiguous_at = message.find(ambiguous)
        if ambiguous_at != -1 and (ignored_at == -1 or ambiguous_at < ignored_at):
            prefix, _, payload = message.partition(ambiguous)
            option, separator, matches = payload.rpartition(" could match ")
            if separator and "=" in option:
                message = (
                    f"{prefix}{ambiguous}{_redact_assignment(option)}"
                    f"{separator}{matches}"
                )
        elif ignored_at != -1:
            prefix, _, _ = message.partition(ignored)
            message = f"{prefix}{ignored}'<redacted>'"
        super().error(message)


def build_parser() -> argparse.ArgumentParser:
    """Build the ``reemote`` argument parser."""
    parser = _RedactingArgumentParser(
        prog=PROGRAM,
        description=(
            "reemote manages the state of one or more servers.\n\n"
            "It runs reusable waves and roles, waves defined in local Python "
            "files, gathers reemote facts, or runs reemote operations, against "
            "an inventory of hosts. ACTION is 'wave' (run one named "
            "reusable wave from the reemote.waves package, or a role via the roles "
            "namespace), 'local' (run a wave from a local Python file), 'fact' "
            "(gather one fact on every host) or 'operation' "
            "(run one operation on every host); INVENTORY is the path to a JSON "
            "file in the reemote inventory format. Reusable 'wave' modules and 'local' Python files share the same validation checks; only the source of the wave differs. For 'local', "
            "LOCAL_FILE is the Python file containing the wave and "
            "LOCAL_WAVE names the wave in that file; an optional __all__ "
            "must list the wave (and its pydantic variables class when the "
            "wave declares VarsSet) when present, the wave signature is "
            "def wave() -> Deploy or "
            "def wave(v: VarsSet[Model]) -> Deploy, the wave name is the "
            "inventory roles key, and -D overrides its fields (a wave without "
            "VarsSet takes no -D overrides). For "
            "'fact', 'operation' and 'wave', the third positional is "
            "FACT_NAME/OPERATION_NAME/WAVE_NAME, written MODULE.FACT, "
            "MODULE.OPERATION or MODULE.WAVE (for example cargo.CargoPackages, "
            "cargo.Packages, cargo.provision or roles.apache), and -D KEY=VALUE "
            "supplies its parameters or role variable overrides."
        ),
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"reemote: v{__version__}",
    )
    parser.add_argument(
        "action",
        choices=("wave", "local", "fact", "operation"),
        metavar="ACTION",
        help=(
            "the action keyword: "
            "'wave' to run one named reusable wave from the reemote.waves package, or "
            "a role via roles.<role>, 'local' to run a wave from a local Python "
            "file, 'fact' to gather a reemote fact on every "
            "host, or 'operation' to run a reemote operation on every host"
        ),
    )
    parser.add_argument(
        "inventory",
        metavar="INVENTORY",
        help="inventory JSON file path (reemote inventory format)",
    )
    parser.add_argument(
        "deploy_file",
        nargs="?",
        metavar="LOCAL_FILE",
        help=(
            "for local, the path to the Python file containing the wave; for "
            "fact, the fact name MODULE.FACT (for example cargo.CargoPackages); "
            "for operation, the operation name MODULE.OPERATION (for example "
            "cargo.Packages); for wave, the wave name MODULE.WAVE (for example "
            "cargo.provision or roles.apache)"
        ),
    )
    parser.add_argument(
        "deploy_function",
        nargs="?",
        metavar="LOCAL_WAVE",
        help="for local, the name of the wave in LOCAL_FILE",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help=(
            "execute operations immediately without prompt or checking for "
            "changes (wave, local and operation; rejected by fact)"
        ),
    )
    parser.add_argument(
        "--dry",
        action="store_true",
        help=(
            "don't execute operations on the target hosts (wave, local and "
            "operation; rejected by fact); for wave/local a best-effort full "
            "preview resolves facts and assumes or marks unknown each barrier"
        ),
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help=(
            "output format for a dry wave/local preview: 'text' (default) "
            "renders the preview tree, while 'json' prints one machine-readable "
            "execution-plan document on stdout (only for wave/local with --dry; "
            "user prints and traces go to stderr)"
        ),
    )
    parser.add_argument(
        "-v",
        "--verbose",
        dest="verbosity",
        action="count",
        default=0,
        help=(
            "print meta info (-v facts, resolved and assumed wave barrier outcomes), commands (-vv shell, transfers and "
            "waits) and command output (-vvv) on stderr; repeatable and "
            "cumulative, and failed command output is always shown"
        ),
    )
    parser.add_argument(
        "-D",
        "--define",
        dest="overrides",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help=(
            "set a call-site role variable override for "
            "wave/local, or a fact/operation parameter "
            "(repeatable; split on the first '='; a repeated KEY is last-wins "
            "except for list/tuple fact/operation parameters, where occurrences "
            "accumulate). Wave/local scalar values stay raw "
            "strings for the role model; list/tuple "
            "values use comma-separated elements, a JSON array or a "
            "parenthesized tuple. Fact/operation values are coerced against "
            "the callable parameter's annotation, with list/tuple values "
            "comma-separated, JSON arrays or repeated; operation sequences "
            "become tuples)"
        ),
    )
    return parser


def _parse_overrides(
    parser: argparse.ArgumentParser,
    definitions: list[str],
    *,
    decode: bool = True,
) -> tuple[dict[str, Any], list[tuple[str, str]]]:
    """Turn repeated ``-D KEY=VALUE`` strings into overrides and raw items.

    Values are split on the first ``=`` only, so values may contain ``=``
    themselves; ``KEY=`` yields the empty string; a repeated key is last-wins
    in the returned dict (used by wave/local and scalar
    semantics). When
    ``decode`` is true (wave/local), sequence spellings are decoded
    to Python lists/tuples via :func:`decode_override_value`; for
    fact/operation the dict
    keeps the raw strings. The returned ``(key, value)`` list preserves every
    raw occurrence in CLI order so fact/operation list/tuple parameters can
    accumulate repeated keys. A missing ``=`` or an empty key is a usage error.
    Error messages do not echo the raw value, which may be a secret.
    """
    overrides: dict[str, Any] = {}
    items: list[tuple[str, str]] = []
    for definition in definitions:
        key, separator, value = definition.partition("=")
        if not separator:
            parser.error(
                "invalid -D/--define value: expected KEY=VALUE "
                "(use KEY= for an empty value)"
            )
        if not key:
            parser.error("invalid -D/--define value: KEY must not be empty")
        overrides[key] = decode_override_value(value) if decode else value
        items.append((key, value))
    return overrides, items


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse ``argv`` (default: ``sys.argv[1:]``) and validate the result.

    ``local`` takes ``reemote local INVENTORY FILE WAVE`` plus options;
    ``fact`` takes ``reemote fact INVENTORY MODULE.FACT`` plus options;
    ``operation`` takes ``reemote operation INVENTORY MODULE.OPERATION`` plus
    options; ``wave`` takes ``reemote wave INVENTORY MODULE.WAVE`` plus
    options. Missing values, extra positionals for
    ``fact``/``operation``/``wave``, ``--dry``/``--yes`` on ``fact``, an
    unknown ACTION and malformed ``-D`` definitions exit with status 2
    through ``argparse``'s ``parser.error``. For ``fact`` the third positional
    is exposed as ``args.fact_name``; for ``operation`` it is
    ``args.operation_name``; for ``wave`` it is ``args.wave_name`` (and
    ``deploy_file``/``deploy_function`` are ``None``). For ``local`` the third
    and fourth positionals are exposed as ``args.deploy_file`` (the local
    Python file) and ``args.deploy_function`` (the wave name), and missing
    values are reported as ``LOCAL_FILE``/``LOCAL_WAVE``. ``-v``/``--verbose``
    counts into ``args.verbosity`` (0 when omitted). ``--format json`` is
    accepted only for ``wave`` and ``local`` together with ``--dry``; any
    other action or a missing ``--dry`` (including with ``--yes``) is a usage
    error (exit 2).
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    args.overrides, args.override_items = _parse_overrides(
        parser, args.overrides, decode=args.action not in ("fact", "operation")
    )
    if args.action in ("fact", "operation", "wave"):
        if args.deploy_file is None:
            labels = {
                "fact": "FACT_NAME",
                "operation": "OPERATION_NAME",
                "wave": "WAVE_NAME",
            }
            parser.error(
                f"the following arguments are required: {labels[args.action]}"
            )
        if args.deploy_function is not None:
            parser.error(
                "unrecognized arguments: "
                f"{_redact_assignment(args.deploy_function)}"
            )
        if args.action == "fact" and (args.dry or args.yes):
            parser.error(
                "--dry and --yes are not supported by the 'fact' action"
            )
        args.fact_name = args.deploy_file if args.action == "fact" else None
        args.operation_name = (
            args.deploy_file if args.action == "operation" else None
        )
        args.wave_name = args.deploy_file if args.action == "wave" else None
        args.deploy_file = None
        args.deploy_function = None
    else:
        missing = []
        if args.deploy_file is None:
            missing.append("LOCAL_FILE")
        if args.deploy_function is None:
            missing.append("LOCAL_WAVE")
        if missing:
            parser.error(
                "the following arguments are required: " + ", ".join(missing)
            )
        args.fact_name = None
        args.operation_name = None
        args.wave_name = None
    if args.format == "json":
        if args.action not in ("wave", "local"):
            parser.error(
                "--format json is only supported by the 'wave' and 'local' actions"
            )
        if args.yes and not args.dry:
            parser.error("--format json is not supported with --yes without --dry")
        if not args.dry:
            parser.error("--format json requires --dry")
    return args
