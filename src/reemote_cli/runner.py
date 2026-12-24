# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Async execution of deploys through the reemote library.

One thin seam between the CLI and reemote's drivers: ``execute`` calls
``reemote.run`` (the two-phase prepare/apply driver), ``execute_waves`` calls
``reemote.run_waves`` (the barrier-aware wave driver), and ``execute_fact``
calls ``reemote.gather_fact`` for the ``fact`` action. All three use the
default host factory, so every inventory entry is materialized into a plain
``Host`` and commands and facts travel over the real asyncssh transport built
from the entry's ``connection`` data. Each accepts an optional ``on_trace``
callback and, when given, runs the driver inside ``reemote.trace_events`` so
it receives the command/fact trace events for that call (the ``-v``/``-vv``/
``-vvv`` verbosity plumbing). Keeping the calls in their own module (rather
than inside ``main``) is what lets the pytest suite stub the drivers and test
the CLI's ``--dry``/``--yes``/``wave``/``local``/prompt/fact behaviour without touching
the network.
"""

import asyncio
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from typing import Any

from reemote import Host, WaveReport, gather_fact, run, run_waves, trace_events


@contextmanager
def _tracing(on_trace: Callable[[Any], None] | None):
    """Install ``on_trace`` as reemote's trace sink, if one was given."""
    if on_trace is None:
        yield
    else:
        with trace_events(on_trace):
            yield


async def execute(
    inventory: list[dict],
    deploy: Callable,
    dry: bool = False,
    *,
    on_trace: Callable[[Any], None] | None = None,
) -> tuple[dict, object | None, list[Host]]:
    """Run ``deploy`` against ``inventory`` with reemote's two-phase driver.

    ``dry=True`` runs the prepare phase only, in planning mode: the plan is
    computed (facts the plan reads are still gathered over SSH) but no command
    that mutates a host is sent, and the returned report is ``None``. With
    ``dry=False`` the prepare phase is followed by the apply phase.

    Returns the ``(plans, report, hosts)`` triple ``reemote.run`` produces:
    ``plans`` maps each host name to its list of planned operations, ``report``
    is the apply-phase report (``None`` when ``dry``), and ``hosts`` is the
    list of materialized ``Host`` objects, whose connections ``run`` closes
    before returning. ``on_trace``, when given, receives the command/fact
    trace events emitted during the call.
    """
    with _tracing(on_trace):
        return await run(inventory, deploy, dry=dry)


async def execute_waves(
    inventory: list[dict],
    deploy: Callable,
    dry: bool = False,
    *,
    on_trace: Callable[[Any], None] | None = None,
) -> tuple[WaveReport, list[Host]]:
    """Run ``deploy`` against ``inventory`` with reemote's wave driver.

    ``run_waves`` is the resumable-deploy driver a barrier-aware role needs:
    each request is planned and applied in the same step, and when every
    active host parks on a barrier (a fact probe, an action, a checkpoint or
    a control call) the parked barriers run concurrently before each generator
    is resumed with its own result.

    ``dry=True`` is a best-effort full preview (``preview_barriers=True``):
    fact barriers are resolved (they may contact hosts over SSH), derived
    checkpoints continue, and action/control barriers are resumed with their
    stand-in values so planning continues past them; every line after an
    assumption is marked estimated, a barrier whose stand-in cannot be
    derived stays unknown, and a host whose body fails after an assumption is
    truncated with the reason recorded. No action or control runs and no
    command that mutates a host is sent.

    Returns the ``(report, hosts)`` pair ``reemote.run_waves`` produces:
    ``report`` is the ``WaveReport`` whose ``tree()`` renders the wave tree,
    and ``hosts`` is the list of materialized ``Host`` objects, whose
    connections ``run_waves`` closes before returning. ``on_trace``, when
    given, receives the command/fact trace events emitted during the call.
    """
    with _tracing(on_trace):
        return await run_waves(
            inventory, deploy, dry=dry, preview_barriers=dry
        )


async def execute_fact(
    inventory: list[dict],
    fact_cls: type,
    kwargs: Mapping[str, Any] | None = None,
    *,
    on_trace: Callable[[Any], None] | None = None,
) -> dict[str, Any]:
    """Gather ``fact_cls`` on every inventory host, concurrently.

    Materializes each inventory entry with ``Host.from_inventory``, fans the
    fact's ``process`` out across all hosts with ``reemote.gather_fact`` (the
    kwargs are the validated ``-D`` parameters), and closes every host's
    connection in a ``finally`` block. Returns the host-name-keyed mapping
    ``gather_fact`` produces. ``on_trace``, when given, receives the
    command/fact trace events emitted during the call.
    """
    hosts = [Host.from_inventory(entry) for entry in inventory]
    try:
        with _tracing(on_trace):
            return await gather_fact(hosts, fact_cls, **dict(kwargs or {}))
    finally:
        await asyncio.gather(*(host.aclose() for host in hosts))
