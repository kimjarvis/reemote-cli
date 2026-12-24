# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.runner``: driver seams and trace plumbing.

The three seams forward to reemote's drivers, which are stubbed here so no
host is contacted. The trace tests prove that ``on_trace`` installs reemote's
``trace_events`` sink for the duration of the driver call, is called with the
events the library emits, and is restored afterwards (including on error).
"""

import asyncio

from reemote import CommandTrace, FactTrace, trace_events
from reemote.trace import notify_command, notify_fact_loaded

from reemote_cli import runner

from .conftest import VALID_ENTRY


class _Result:
    """Minimal command result for ``notify_command``."""

    exit_status = 0
    stdout = "ok\n"
    stderr = ""


class _DemoFact:
    """Fact class only used to derive a trace fact name."""


class _FakeHost:
    """Host stand-in with an async ``aclose``."""

    def __init__(self, entry):
        self.entry = entry
        self.closed = False

    @classmethod
    def from_inventory(cls, entry):
        return cls(entry)

    async def aclose(self):
        self.closed = True


def _emit():
    notify_command("ubuntu26", "echo ok", _Result())
    notify_fact_loaded("ubuntu26", _DemoFact)


def _noop_deploy(host):
    if False:
        yield None


def test_execute_installs_trace_sink_only_during_the_driver_call(monkeypatch):
    events = []
    observed = []

    async def fake_run(inventory, deploy, dry=False):
        _emit()
        observed.append(list(events))
        return {}, None, []

    monkeypatch.setattr(runner, "run", fake_run)

    result = asyncio.run(
        runner.execute([VALID_ENTRY], _noop_deploy, on_trace=events.append)
    )
    assert result == ({}, None, [])
    assert len(observed[0]) == 2
    assert isinstance(observed[0][0], CommandTrace)
    assert observed[0][0].host == "ubuntu26"
    assert observed[0][0].command == "echo ok"
    assert observed[0][0].stdout == "ok\n"
    assert isinstance(observed[0][1], FactTrace)
    assert observed[0][1].fact == "test_runner._DemoFact"
    # The sink is restored after the call: further events are not delivered.
    _emit()
    assert len(events) == 2


def test_execute_without_on_trace_leaves_trace_state_untouched(monkeypatch):
    events = []

    async def fake_run(inventory, deploy, dry=False):
        _emit()
        return {}, None, []

    monkeypatch.setattr(runner, "run", fake_run)

    with trace_events(events.append):
        asyncio.run(runner.execute([VALID_ENTRY], _noop_deploy))
    assert len(events) == 2


def test_execute_restores_trace_sink_when_driver_raises(monkeypatch):
    events = []

    async def failing_run(inventory, deploy, dry=False):
        _emit()
        raise RuntimeError("boom")

    monkeypatch.setattr(runner, "run", failing_run)

    try:
        asyncio.run(
            runner.execute([VALID_ENTRY], _noop_deploy, on_trace=events.append)
        )
    except RuntimeError as exc:
        assert str(exc) == "boom"
    else:
        raise AssertionError("expected RuntimeError")
    assert len(events) == 2
    _emit()
    assert len(events) == 2


def test_execute_waves_installs_trace_sink_during_the_driver_call(monkeypatch):
    events = []
    calls = []

    async def fake_run_waves(
        inventory, deploy, *, dry=False, preview_barriers=False
    ):
        calls.append({"dry": dry, "preview_barriers": preview_barriers})
        _emit()
        return "report", []

    monkeypatch.setattr(runner, "run_waves", fake_run_waves)

    result = asyncio.run(
        runner.execute_waves(
            [VALID_ENTRY], _noop_deploy, dry=True, on_trace=events.append
        )
    )
    assert result == ("report", [])
    assert calls == [{"dry": True, "preview_barriers": True}]
    assert len(events) == 2
    _emit()
    assert len(events) == 2


def test_execute_waves_forwards_preview_barriers_equal_to_dry(monkeypatch):
    calls = []

    async def fake_run_waves(
        inventory, deploy, *, dry=False, preview_barriers=False
    ):
        calls.append((dry, preview_barriers))
        return "report", []

    monkeypatch.setattr(runner, "run_waves", fake_run_waves)

    asyncio.run(runner.execute_waves([VALID_ENTRY], _noop_deploy, dry=True))
    asyncio.run(runner.execute_waves([VALID_ENTRY], _noop_deploy, dry=False))
    assert calls == [(True, True), (False, False)]


def test_execute_fact_installs_trace_sink_and_closes_hosts(monkeypatch):
    events = []
    captured = {}

    async def fake_gather_fact(hosts, fact_cls, **kwargs):
        _emit()
        captured["hosts"] = list(hosts)
        captured["fact_cls"] = fact_cls
        captured["kwargs"] = kwargs
        return {host.entry["host"]: True for host in hosts}

    monkeypatch.setattr(runner, "Host", _FakeHost)
    monkeypatch.setattr(runner, "gather_fact", fake_gather_fact)

    result = asyncio.run(
        runner.execute_fact(
            [VALID_ENTRY],
            _DemoFact,
            {"package": "ripgrep"},
            on_trace=events.append,
        )
    )
    assert result == {"ubuntu26": True}
    assert captured["fact_cls"] is _DemoFact
    assert captured["kwargs"] == {"package": "ripgrep"}
    assert len(captured["hosts"]) == 1
    assert captured["hosts"][0].closed is True
    assert len(events) == 2
    _emit()
    assert len(events) == 2
