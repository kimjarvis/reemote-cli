# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Argument parsing for the ``reemote`` CLI.

The interface is a deliberately small subset of the pyinfra CLI (``reemote``
is modelled on pyinfra but supports far fewer parameters):

- ``INVENTORY`` -- the inventory JSON file path (positional, or ``-i``/
  ``--inventory``); only a real file in the reemote inventory format is
  supported, no pyinfra ``@local``-style connectors.
- ``DEPLOY_FILE`` -- the Python file containing the deploy.
- ``DEPLOY_FUNCTION`` -- the name of the deploy callable in that file.
- ``-v`` -- verbosity, identical to pyinfra's repeatable flag: each
  occurrence raises the level (``-v`` meta, ``-vv`` input, ``-vvv`` output).
  Only the parsing is implemented; what the levels print is future work.
- ``-y`` / ``--yes`` -- execute immediately, without prompt or change check.
- ``--dry`` -- stop after the prepare phase; touch no host.

``-h``/``--help`` and ``--version`` are standard plumbing, not parameters.
Parsing failures exit with status 2 (argparse's convention) after printing a
usage message; ``parse_args`` returns a populated namespace or raises
``SystemExit``.
"""

import argparse

from reemote_cli import __version__

PROGRAM = "reemote"

EXAMPLES = """\
examples:

  # Run one deploy against the inventory
  reemote inventory.json deploy_web.py deploy

  # The same, naming the inventory with --inventory
  reemote --inventory inventory.json deploy_web.py deploy

  # Print the plan without touching any host
  reemote inventory.json deploy_web.py deploy --dry

  # Execute immediately, without the change prompt
  reemote inventory.json deploy_web.py deploy --yes

  # Raise the verbosity
  reemote inventory.json deploy_web.py deploy -vv"""


def build_parser() -> argparse.ArgumentParser:
    """Build the ``reemote`` argument parser."""
    parser = argparse.ArgumentParser(
        prog=PROGRAM,
        description=(
            "reemote manages the state of one or more servers.\n\n"
            "It runs deploys implemented with the reemote library against an "
            "inventory of hosts. INVENTORY is the path to a JSON file in the "
            "reemote inventory format; DEPLOY_FILE is a Python file defining "
            "the deploy; DEPLOY_FUNCTION names the deploy callable in that "
            "file."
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
        "inventory",
        nargs="?",
        metavar="INVENTORY",
        help="inventory JSON file path (reemote inventory format)",
    )
    parser.add_argument(
        "-i",
        "--inventory",
        dest="inventory_flag",
        metavar="INVENTORY",
        help="inventory JSON file path (alternative to the positional INVENTORY)",
    )
    parser.add_argument(
        "deploy_file",
        nargs="?",
        metavar="DEPLOY_FILE",
        help="Python file containing the deploy",
    )
    parser.add_argument(
        "deploy_function",
        nargs="?",
        metavar="DEPLOY_FUNCTION",
        help="name of the deploy callable in DEPLOY_FILE",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        dest="verbosity",
        action="count",
        default=0,
        help=(
            "print meta (-v), input (-vv) and output (-vvv); repeatable, "
            "interface identical to pyinfra (only the parsing is implemented)"
        ),
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="execute operations immediately without prompt or checking for changes",
    )
    parser.add_argument(
        "--dry",
        action="store_true",
        help="don't execute operations on the target hosts",
    )
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse ``argv`` (default: ``sys.argv[1:]``) and validate the result.

    The INVENTORY positional slot fills first, so when the inventory is named
    with ``--inventory`` the positional values are DEPLOY_FILE and
    DEPLOY_FUNCTION; this function re-maps them accordingly and refuses a run
    that names the inventory both ways. It also refuses a run that leaves any
    of the three required values unset. Validation failures exit with status
    2 through ``argparse``'s ``parser.error``.
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.inventory_flag:
        if args.deploy_function:
            # All three positional slots were filled as well: the inventory
            # was named twice, once positionally and once as a flag.
            parser.error(
                "INVENTORY given twice: as a positional argument and with "
                "--inventory -- use one or the other"
            )
        # Shift the positional values one slot to the right: with the
        # inventory named by the flag, the first positional value is
        # DEPLOY_FILE and the second DEPLOY_FUNCTION.
        args.deploy_function = args.deploy_file
        args.deploy_file = args.inventory
        args.inventory = args.inventory_flag

    missing = [
        name
        for name, value in (
            ("INVENTORY", args.inventory),
            ("DEPLOY_FILE", args.deploy_file),
            ("DEPLOY_FUNCTION", args.deploy_function),
        )
        if not value
    ]
    if missing:
        parser.error(f"the following arguments are required: {', '.join(missing)}")
    return args
