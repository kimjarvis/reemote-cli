# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Entry point of the ``reemote`` CLI.

The flow mirrors pyinfra's, scaled down to reemote's two drivers plus facts
and operations:

1. Parse the arguments (``cli.parse_args``).
2. Load and validate the inventory (``inventory.load_inventory``).
3. Prepare the selected wave source and run it through the shared wave loader
   (``wave_loader``): for ``wave``, resolve the named reusable wave from the
   ``reemote.waves`` package (or from ``reemote.roles`` for the ``roles``
   namespace, e.g. ``roles.apache``) with optional static validation of its
   defining source (``waves.make_wave_deploy``); for ``local``, read and parse
   the local Python file with :mod:`ast` before importing it
   (``local.make_local_wave_deploy``). Both then share the same checks: the
   optional module ``__all__`` exports, the ``def wave() -> Deploy`` or
   ``def wave(v: VarsSet[Model]) -> Deploy`` signature and ``VarsSet`` model
   (a wave without ``VarsSet`` takes no variables and rejects ``-D``), role
   variable resolution from the loaded inventory's ``roles[MODULE.WAVE]`` or
   ``roles[LOCAL_WAVE]`` mapping and the parsed ``-D`` overrides without
   echoing input values in pydantic errors, and the strict
   ``deploy(host: Host) -> Generator[StageItem, Any]`` callable check after
   calling (or awaiting) the factory -- all before any host is contacted. Only
   the wave source differs between ``wave`` and ``local``.
   For ``fact``,
   resolve the named reemote fact and validate the ``-D`` overrides as its
   keyword arguments (``facts.resolve_fact`` /
   ``facts.validate_fact_parameters``) before any host is materialized or
   contacted. For ``operation``, resolve the named reemote operation and
   validate the ``-D`` overrides as its keyword arguments
   (``operations.resolve_operation`` /
   ``operations.validate_operation_parameters``), then wrap the operation in a
   one-request deploy generator (``operations.make_operation_deploy``) that
   yields ``OperationRequest(func=operation, kwargs=..., name=...)``.
4. Execute through the path the arguments select:

   - ``operation`` (whose generated deploy uses the two-phase
     driver): reemote's ``run`` driver (``runner.execute``);
   - ``wave`` and ``local``: reemote's barrier-aware
     ``run_waves`` driver (``runner.execute_waves``);
   - ``fact``: ``reemote.gather_fact`` across every host
     (``runner.execute_fact``), printing one host-keyed JSON block.

   The deploy drivers share the same mode flow:

   - ``--dry``: preview only, print it, exit. With ``--format json`` on
     ``wave``/``local`` stdout carries only the machine-readable execution-plan
     JSON document (``reemote.plan.format_execution_plan``); user ``print()``
     calls in module, factory and generator bodies are redirected to stderr so
     the document stays parseable.
   - ``--yes``: run immediately, without the change check.
   - otherwise: preview first, print it as the detected changes and
     prompt (pyinfra's "skip this step with -y"); a declined prompt exits
     without executing, an accepted one runs the apply pass.

   The wave driver has no plan/apply split: its ``dry=True`` call runs a
   best-effort full preview (``preview_barriers=True``) that resolves fact
   barriers, derives checkpoints, resumes action and control barriers with
   stand-in values and marks assumptions (downstream lines estimated); it
   stops or truncates a host only when a stand-in cannot be derived or a
   resumed body fails after an assumption, so the wording never claims the
   preview is the apply pass.

   Every driver call also carries the ``-v``/``--verbose`` trace plumbing:
   a ``TracePrinter`` for the parsed verbosity is passed as the runner's
   ``on_trace`` callback (at verbosity 0 it prints nothing except failed
   commands), which installs reemote's ``trace_events`` sink for the
   duration of that call and prints to stderr ``-v`` fact loads, ``-vv``
   commands (shell commands, transfers and waits) and ``-vvv`` command
   output cumulatively, in pyinfra's plain ``[host]`` style. A failed
   command always prints its command line and output at any verbosity,
   matching pyinfra, and keeping stdout clean for ``fact``'s JSON block.
   The apply log and wave tree omit generated ``$ command`` lines; raw
   commands appear only in the ``-vv`` trace (and failed-command output at any
   verbosity). In the wave tree, ``-v`` also shows resolved and assumed barrier
   outcomes (fact values, action results and control stand-in reprs); without
   it a resolved or assumed barrier renders as just its label, while the
   preview markers -- ``(assumed)``, ``(estimated)``, ``unknown until run``
   and the truncation line -- are always shown.

Every step runs inside a ``try`` block in ``main`` that turns the typed
errors -- from the CLI's own loading and from reemote's execution on either
path -- into a one-line ``ERROR:`` message on stderr and exit status 1. An
unexpected bug still shows its traceback.
"""

import asyncio
import contextlib
import json
import sys

from reemote import (
    ActionInDeployError,
    CommandError,
    ConnectionTimeoutError,
    DeployRequestError,
    DeterminismError,
    HostConnectionError,
    InventoryError,
    OperationError,
    PrivilegeError,
    RoleRecursionError,
    RoleVarsError,
    format_execution_plan,
    format_results,
)
from reemote.hosts import PrivilegeUnavailableError

from reemote_cli.cli import parse_args
from reemote_cli.errors import ReemoteCliError
from reemote_cli.facts import resolve_fact, validate_fact_parameters
from reemote_cli.inventory import load_inventory
from reemote_cli.local import make_local_wave_deploy
from reemote_cli.operations import (
    make_operation_deploy,
    operation_display_name,
    resolve_operation,
    validate_operation_parameters,
)
from reemote_cli.output import (
    format_apply_log,
    format_detected_changes,
    format_trace,
)
from reemote_cli.runner import execute, execute_fact, execute_waves
from reemote_cli.waves import make_wave_deploy

# The typed errors reemote raises while running a deploy, on the two-phase
# ``run`` path and the ``run_waves`` path alike: a failed or missing command,
# an unreachable host, a connection timeout in a barrier action, a privilege
# problem (or no escalation tool available), an operation whose prerequisites
# are missing, a deploy body that broke the yield contract, a role that
# recursed, an action called from inside a deploy, or a bad role variable.
# Each typed error's message names the host and the cause, so printing it is
# the whole report. Plain ``ValueError``/``TypeError`` are deliberately NOT
# in this tuple: role-body hard errors and pydantic's ``ValidationError`` are
# caught only at the driver boundary in ``_call_driver``, so a bug of either
# type in CLI-side code still surfaces as a traceback.
DEPLOY_ERRORS = (
    ActionInDeployError,
    CommandError,
    ConnectionTimeoutError,
    DeployRequestError,
    DeterminismError,
    HostConnectionError,
    InventoryError,
    OperationError,
    PrivilegeError,
    PrivilegeUnavailableError,
    RoleRecursionError,
    RoleVarsError,
)

YES_PROMPT = "Detected changes displayed above, skip this step with -y"

DETECTED_CHANGES_NOTE = (
    "    Detected changes may not include every change reemote will execute.\n"
    "    Hidden side effects of operations may alter behaviour of future "
    "operations,\n"
    "    this will be shown in the results. The remote state will always be "
    "updated\n"
    "    to reflect the state defined by the input operations."
)

# Wave-driver headings and prompt. The wave driver has no plan/apply window,
# so a dry run is a best-effort full preview: fact barriers are resolved,
# derived checkpoints continue and action/control barriers resume with
# stand-in values (marked assumed, downstream lines marked estimated); it
# stops or truncates a host only when a stand-in cannot be derived or a
# resumed body fails after an assumption. The wording never claims that all
# changes were detected or that the apply pass matches the preview.
WAVES_DRY_HEADING = (
    "--> Preview (wave driver, --dry: best-effort full preview; facts "
    "resolved, barriers assumed or marked unknown):"
)
WAVES_PREVIEW_HEADING = (
    "--> Detected changes (best-effort preview; lines after an assumed "
    "barrier are estimated):"
)
WAVES_PROMPT = (
    "Best-effort preview displayed above (assumed barriers are marked; the "
    "apply pass starts from wave 0 and may differ), skip this step with -y"
)
WAVES_LOG_HEADING = "--> Wave tree (apply phase):"


def confirm(message: str) -> bool:
    """Ask the user to confirm in pyinfra's style, defaulting to ``no``.

    The message is printed indented on its own line, then ``Execute?`` is
    prompted with a ``(n)`` default, so only an explicit ``y``/``yes`` proceeds.
    A closed stdin (EOF) or an interrupt counts as a refusal, so a non-interactive
    run without ``--yes`` can never block or execute.
    """
    print()
    print(f"    {message}")
    try:
        answer = input("    Execute? [y/n] (n): ")
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer.strip().lower() in ("y", "yes")


class TracePrinter:
    """Trace sink printing reemote command/fact events at a verbosity level.

    Installed as reemote's trace callback for the duration of a driver call
    (``runner.execute*``'s ``on_trace``): ``-v`` prints loaded facts, ``-vv``
    adds the executed commands and ``-vvv`` adds their output, cumulatively,
    in pyinfra's style and plain text (no colour), on stderr so stdout stays
    the structured result output. A failed command always prints its command
    line and output, even at verbosity 0.
    """

    def __init__(self, verbosity: int):
        self.verbosity = verbosity

    def __call__(self, event) -> None:
        for line in format_trace(event, self.verbosity):
            print(line, file=sys.stderr)


async def _call_driver(awaitable):
    """Await a runner call, turning role-body failures into reported errors.

    Role bodies (and role composition) raise plain ``ValueError``/``TypeError``
    for their own hard failures -- e.g. an apache version probe that failed --
    and ``resolve_vars``' pydantic ``ValidationError`` is a ``ValueError``.
    Catching those only here, at the driver boundary, reports them as one-line
    errors while letting a ``ValueError``/``TypeError`` bug in the CLI's own
    loading, formatting or result handling surface as a traceback. Reemote's
    typed execution errors are re-raised unchanged for ``main`` to handle.
    """
    try:
        return await awaitable
    except DEPLOY_ERRORS:
        raise
    except (ValueError, TypeError) as exc:
        # Flatten newlines so pydantic ValidationError and other multi-line
        # role-body failures stay one ERROR line; an empty message falls back
        # to the exception type.
        detail = " ".join(str(exc).split())
        raise ReemoteCliError(detail or type(exc).__name__) from exc


async def async_main(args) -> int:
    """Load the inventory and deploy/fact/operation/wave, then execute."""
    inventory = load_inventory(args.inventory)
    if args.action == "fact":
        fact_cls = resolve_fact(args.fact_name)
        fact_kwargs = validate_fact_parameters(
            fact_cls, args.fact_name, args.override_items
        )
    elif args.action == "operation":
        operation = resolve_operation(args.operation_name)
        operation_kwargs = validate_operation_parameters(
            operation, args.operation_name, args.override_items
        )
        deploy = make_operation_deploy(
            operation,
            operation_kwargs,
            operation_display_name(args.operation_name),
        )
    elif args.action == "wave":
        if getattr(args, "format", "text") == "json":
            # A wave factory body (and, for local, the module itself) may
            # print before waves_flow starts; keep stdout for the JSON plan.
            with contextlib.redirect_stdout(sys.stderr):
                deploy = await make_wave_deploy(
                    args.wave_name, inventory, args.overrides
                )
        else:
            deploy = await make_wave_deploy(
                args.wave_name, inventory, args.overrides
            )
    elif args.action == "local":
        if getattr(args, "format", "text") == "json":
            # Module-level and factory prints (module exec_module included)
            # happen here, before waves_flow; keep stdout for the JSON plan.
            with contextlib.redirect_stdout(sys.stderr):
                deploy = await make_local_wave_deploy(
                    args.deploy_file,
                    args.deploy_function,
                    inventory,
                    args.overrides,
                )
        else:
            deploy = await make_local_wave_deploy(
                args.deploy_file,
                args.deploy_function,
                inventory,
                args.overrides,
            )

    if args.action == "fact":
        return await fact_flow(inventory, fact_cls, fact_kwargs, args)
    if args.action in ("wave", "local"):
        return await waves_flow(inventory, deploy, args)
    return await run_flow(inventory, deploy, args)


async def fact_flow(
    inventory: list[dict], fact_cls: type, fact_kwargs: dict, args
) -> int:
    """Gather ``fact_cls`` on every host and print one host-keyed JSON block.

    A single heading (``--> Fact data for: MODULE.FACT``, with the validated
    parameter values in parentheses when any were supplied) is followed by one
    JSON object mapping each host name to its result in inventory order,
    rendered with ``json.dumps(..., indent=4)``. Non-JSON-native values are
    rendered with ``str`` rather than failing the whole run after the fact was
    already gathered. Verbosity trace lines go to stderr, so stdout remains
    just the heading and the JSON block.
    """
    trace = TracePrinter(getattr(args, "verbosity", 0))
    results = await _call_driver(
        execute_fact(inventory, fact_cls, fact_kwargs, on_trace=trace)
    )
    label = args.fact_name
    if fact_kwargs:
        values = ", ".join(str(value) for value in fact_kwargs.values())
        label = f"{label}({values})"
    host_results = {
        entry["host"]: results[entry["host"]] for entry in inventory
    }
    print(f"--> Fact data for: {label}")
    print(json.dumps(host_results, indent=4, default=str))
    return 0


def _print_detected_changes(plans) -> None:
    """Print the pyinfra-style detected-changes table and explanatory note."""
    print("--> Detected changes:")
    print(format_detected_changes(plans))
    print()
    print(DETECTED_CHANGES_NOTE)


async def run_flow(inventory: list[dict], deploy, args) -> int:
    """Execute ``deploy`` through the two-phase ``run`` driver."""
    trace = TracePrinter(getattr(args, "verbosity", 0))
    if args.dry:
        # Prepare only, in planning mode: no command that mutates a host is
        # sent, and reemote returns no apply-phase report.
        plans, _, _ = await _call_driver(
            execute(inventory, deploy, dry=True, on_trace=trace)
        )
        _print_detected_changes(plans)
        return 0

    if not args.yes:
        # pyinfra's change detection: show the plans table, then ask. A
        # declined prompt exits cleanly -- nothing was executed.
        plans, _, _ = await _call_driver(
            execute(inventory, deploy, dry=True, on_trace=trace)
        )
        _print_detected_changes(plans)
        if not confirm(YES_PROMPT):
            print("Aborted: no changes were executed.")
            return 0
    else:
        print("--> Skipping change detection")

    plans, report, _ = await _call_driver(
        execute(inventory, deploy, on_trace=trace)
    )
    if report is not None:
        print(format_apply_log(report))
    results = format_results(report) if report is not None else ""
    if results:
        print("\n--> Results:")
        print(results)
    return 0


async def waves_flow(inventory: list[dict], deploy, args) -> int:
    """Execute ``deploy`` through the barrier-aware ``run_waves`` driver.

    The dry/preview pass is a best-effort full preview: fact barriers are
    resolved, checkpoints derived and action/control barriers resumed with
    stand-in values. When present, ``(assumed)``, ``(estimated)``, ``unknown
    until run`` and truncation markers are always shown in the tree (never
    hidden by verbosity). Resolved and assumed barrier outcomes appear only
    at ``-v``. Generated ``$ command`` lines are omitted from the tree; the
    full command stream is the ``-vv`` trace.
    """
    verbosity = getattr(args, "verbosity", 0)
    trace = TracePrinter(verbosity)
    show_outcomes = verbosity >= 1
    if args.dry:
        # Best-effort full preview: fact barriers are resolved, checkpoints
        # derived and action/control barriers resumed with stand-in values
        # (assumed, not executed), marking downstream lines estimated. A
        # barrier whose stand-in cannot be derived stays unknown and a host
        # failing after an assumption is truncated with the reason; no
        # action or control runs and no command that mutates a host is sent.
        if getattr(args, "format", "text") == "json":
            # Full pass-through executes generator bodies that may print();
            # keep stdout for the single JSON plan document (traces already
            # go to stderr through TracePrinter).
            with contextlib.redirect_stdout(sys.stderr):
                report, _ = await _call_driver(
                    execute_waves(inventory, deploy, dry=True, on_trace=trace)
                )
            print(format_execution_plan(report))
            return 0
        report, _ = await _call_driver(
            execute_waves(inventory, deploy, dry=True, on_trace=trace)
        )
        print(WAVES_DRY_HEADING)
        print(report.tree(show_outcomes=show_outcomes, show_commands=False))
        return 0

    if not args.yes:
        # The preview is best-effort (assumptions are marked and downstream
        # lines estimated), and the apply pass starts from wave 0 again -- it
        # is not a determinism-checked plan. Label it honestly before asking.
        report, _ = await _call_driver(
            execute_waves(inventory, deploy, dry=True, on_trace=trace)
        )
        print(WAVES_PREVIEW_HEADING)
        print(report.tree(show_outcomes=show_outcomes, show_commands=False))
        if not confirm(WAVES_PROMPT):
            print("Aborted: no changes were executed.")
            return 0
    else:
        print("--> Skipping change detection")

    report, _ = await _call_driver(
        execute_waves(inventory, deploy, on_trace=trace)
    )
    print(WAVES_LOG_HEADING)
    print(report.tree(show_outcomes=show_outcomes, show_commands=False))
    results = report.results()
    if results:
        print("\n--> Results:")
        print(results)
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: parse, load, execute; report errors, never crash.

    Returns the exit status: 0 for a completed (or declined) run, 1 for any
    reported failure. The ``reemote`` console script passes the return value
    to ``sys.exit``.
    """
    args = parse_args(argv)
    try:
        return asyncio.run(async_main(args))
    except (*DEPLOY_ERRORS, ReemoteCliError, OSError) as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted", file=sys.stderr)
        return 1
