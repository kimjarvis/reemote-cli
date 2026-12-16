# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Entry point of the ``reemote`` CLI.

The flow mirrors pyinfra's, scaled down to reemote's two-phase model:

1. Parse the arguments (``cli.parse_args``).
2. Load and validate the inventory (``inventory.load_inventory``).
3. Load and validate the deploy callable (``deploy.load_deploy``).
4. Execute:

   - ``--dry``: prepare only (``run(..., dry=True)``), print the plan, exit.
   - ``--yes``: run prepare + apply immediately, without the change check.
   - otherwise: prepare first, print the plan as the detected changes and
     prompt (pyinfra's "skip this step with -y"); a declined prompt exits
     without executing, an accepted one runs prepare + apply.

Every step runs inside a ``try`` block in ``main`` that turns the typed
errors -- from the CLI's own loading and from reemote's execution -- into a
one-line ``ERROR:`` message on stderr and exit status 1. An unexpected bug
still shows its traceback.
"""

import asyncio
import sys

from reemote import (
    CommandError,
    DeployRequestError,
    DeterminismError,
    HostConnectionError,
    InventoryError,
    OperationError,
    PrivilegeError,
    format_log,
    format_plan,
)

from reemote_cli.cli import parse_args
from reemote_cli.deploy import load_deploy
from reemote_cli.errors import ReemoteCliError
from reemote_cli.inventory import load_inventory
from reemote_cli.runner import execute

# The typed errors reemote raises while running a deploy: a failed or missing
# command, an unreachable host, a privilege problem, an operation whose
# prerequisites are missing, or a deploy body that broke the yield contract.
# Each message already names the host and the cause, so printing it is the
# whole report.
DEPLOY_ERRORS = (
    CommandError,
    HostConnectionError,
    InventoryError,
    PrivilegeError,
    OperationError,
    DeployRequestError,
    DeterminismError,
)

YES_PROMPT = "Detected changes displayed above, skip this step with -y"


def confirm(message: str) -> bool:
    """Ask the user to confirm; only an explicit ``y``/``yes`` proceeds.

    A closed stdin (EOF) or an interrupt counts as a refusal, so a non-interactive
    run without ``--yes`` can never block or execute.
    """
    try:
        answer = input(f"{message} [y/N]: ")
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer.strip().lower() in ("y", "yes")


async def async_main(args) -> int:
    """Load the inventory and the deploy, then execute; return the exit status."""
    inventory = load_inventory(args.inventory)
    deploy = load_deploy(args.deploy_file, args.deploy_function)

    print(f"== Inventory loaded from {args.inventory} ==")
    print(", ".join(entry["host"] for entry in inventory))

    if args.dry:
        # Prepare only, in planning mode: no command that mutates a host is
        # sent, and reemote returns no apply-phase report.
        plans, _, _ = await execute(inventory, deploy, dry=True)
        print("\n== Plan (prepare phase, --dry) ==")
        print(format_plan(plans))
        return 0

    if not args.yes:
        # pyinfra's change detection: show the plan, then ask. A declined
        # prompt exits cleanly -- nothing was executed.
        plans, _, _ = await execute(inventory, deploy, dry=True)
        print("\n== Detected changes: ==")
        print(format_plan(plans))
        if not confirm(YES_PROMPT):
            print("Aborted: no changes were executed.")
            return 0

    plans, report, _ = await execute(inventory, deploy)
    print("\n== Run log (apply phase) ==")
    if report is not None:
        print(format_log(report))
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
