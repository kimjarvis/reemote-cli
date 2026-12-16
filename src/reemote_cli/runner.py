# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Async execution of deploys through the reemote library.

One thin seam between the CLI and reemote's driver: ``execute`` calls
``reemote.run`` with the default host factory, so every inventory entry is
materialized into a plain ``Host`` and commands and facts travel over the real
asyncssh transport built from the entry's ``connection`` data. Keeping the
call in its own module (rather than inside ``main``) is what lets the pytest
suite stub the driver and test the CLI's ``--dry``/``--yes``/prompt behaviour
without touching the network.
"""

from collections.abc import Callable

from reemote import run


async def execute(
    inventory: list[dict], deploy: Callable, dry: bool = False
) -> tuple[dict, object | None, list]:
    """Run ``deploy`` against ``inventory`` with reemote's two-phase driver.

    ``dry=True`` runs the prepare phase only, in planning mode: the plan is
    computed (facts the plan reads are still gathered over SSH) but no command
    that mutates a host is sent, and the returned report is ``None``. With
    ``dry=False`` the prepare phase is followed by the apply phase.

    Returns the ``(plans, report, hosts)`` triple ``reemote.run`` produces:
    ``plans`` maps each host name to its list of planned operations, ``report``
    is the apply-phase report (``None`` when ``dry``), and ``hosts`` is the
    list of materialized ``Host`` objects, whose connections ``run`` closes
    before returning.
    """
    return await run(inventory, deploy, dry=dry)
