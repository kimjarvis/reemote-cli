# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""End-to-end tests for ``reemote_cli.main``.

``reemote_cli.runner.execute``, ``reemote_cli.runner.execute_waves`` and
``reemote_cli.runner.execute_fact`` -- the only seams that would touch the
network -- are stubbed with in-memory drivers, so the ``--dry``, ``--yes``,
``wave``, ``local``, ``fact``, ``operation``, prompt and error paths
of the CLI run offline. Everything else (argument parsing, inventory loading,
wave/fact/operation resolution and ``-D`` validation) is
the real implementation.
"""

import datetime
import json
import sys
import types
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, ConfigDict

from reemote import (
    ActionInDeployError,
    ActionRequest,
    ApplyReport,
    CheckpointRequest,
    CommandError,
    CommandTrace,
    ConnectionTimeoutError,
    FactTrace,
    LogEntry,
    OperationRequest,
    PlannedOperation,
    PrivilegeUnavailableError,
    Result,
    RoleRecursionError,
    RoleVarsError,
    Shell,
    StageRecord,
    VarsSet,
    WaveReport,
    execution_plan,
    format_execution_plan,
    format_results,
)

from reemote_cli import main as main_module
from reemote_cli import runner as runner_module
from reemote_cli.main import confirm, main

from .conftest import VALID_ENTRY


# ---------------------------------------------------------------------------
# Stub driver: shapes format_plan/format_log read, records every call.
# ---------------------------------------------------------------------------

PLANNED = SimpleNamespace(
    request=SimpleNamespace(
        name="Update apt repositories",
        func=SimpleNamespace(__name__="apt_update"),
    ),
    skipped=False,
    changed=True,
    reason="no fact read",
)

REPORT = SimpleNamespace(
    log=[
        SimpleNamespace(
            host="ubuntu26",
            name="Update apt repositories",
            skipped=False,
            changed=True,
            reason="no fact read",
            commands=(),
            sudo=True,
            sudo_user=None,
            su=False,
            su_user=None,
            doas=False,
            doas_user=None,
            env=(),
        ),
    ]
)


class StubDriver:
    """In-memory replacement for ``reemote_cli.runner.execute``."""

    def __init__(self, error: Exception | None = None):
        self.calls: list[dict] = []
        self.error = error

    async def __call__(
        self, inventory, deploy, dry=False, *, on_trace=None
    ):
        self.calls.append(
            {
                "inventory": inventory,
                "deploy": deploy,
                "dry": dry,
                "on_trace": on_trace,
            }
        )
        if self.error is not None:
            raise self.error
        plans = {"ubuntu26": [PLANNED]}
        report = None if dry else REPORT
        return plans, report, []


WAVE_TREE = (
    "(root)\n"
    "  wave 0\n"
    "    ubuntu26: Update apt repositories    [changed: no fact read]\n"
    "    barrier: apache -v \u2192 unknown until run"
)


WAVE_TREE_WITH_OUTCOMES = (
    WAVE_TREE
    + "\n  wave 1\n"
    "    barrier: probe → True"
)


class StubWaveReport:
    """Minimal WaveReport stand-in exposing ``tree()``, ``results()`` and ``merged()``."""

    def __init__(self):
        self.show_outcomes_calls: list[bool] = []
        self.show_commands_calls: list[bool] = []

    def tree(
        self, *, show_outcomes: bool = True, show_commands: bool = False
    ) -> str:
        self.show_outcomes_calls.append(show_outcomes)
        self.show_commands_calls.append(show_commands)
        tree = WAVE_TREE_WITH_OUTCOMES if show_outcomes else WAVE_TREE
        if show_commands:
            tree += "\n        $ sudo anything"
        return tree

    def merged(self):
        return REPORT

    def results(self) -> str:
        return format_results(self.merged())


class StubWavesDriver:
    """In-memory replacement for ``reemote_cli.runner.execute_waves``."""

    def __init__(self, error: Exception | None = None):
        self.calls: list[dict] = []
        self.reports: list[StubWaveReport] = []
        self.error = error

    async def __call__(
        self, inventory, deploy, dry=False, *, on_trace=None
    ):
        self.calls.append(
            {
                "inventory": inventory,
                "deploy": deploy,
                "dry": dry,
                "on_trace": on_trace,
            }
        )
        if self.error is not None:
            raise self.error
        report = StubWaveReport()
        self.reports.append(report)
        return report, []


class StubFactDriver:
    """In-memory replacement for ``reemote_cli.runner.execute_fact``."""

    def __init__(self, error: Exception | None = None, results: dict | None = None):
        self.calls: list[dict] = []
        self.error = error
        self.results = results

    async def __call__(
        self, inventory, fact_cls, kwargs=None, *, on_trace=None
    ):
        self.calls.append(
            {
                "inventory": inventory,
                "fact_cls": fact_cls,
                "kwargs": kwargs,
                "on_trace": on_trace,
            }
        )
        if self.error is not None:
            raise self.error
        if self.results is not None:
            return self.results
        return {entry["host"]: {"ok": True} for entry in inventory}


@pytest.fixture
def driver(monkeypatch):
    """Install a fresh StubDriver as the CLI's execute seam."""
    stub = StubDriver()
    monkeypatch.setattr(main_module, "execute", stub)
    return stub


@pytest.fixture
def waves_driver(monkeypatch):
    """Install a fresh StubWavesDriver as the CLI's execute_waves seam."""
    stub = StubWavesDriver()
    monkeypatch.setattr(main_module, "execute_waves", stub)
    return stub


@pytest.fixture
def fact_driver(monkeypatch):
    """Install a fresh StubFactDriver as the CLI's execute_fact seam."""
    stub = StubFactDriver()
    monkeypatch.setattr(main_module, "execute_fact", stub)
    return stub


def test_confirm_accepts_only_yes(monkeypatch):
    answers = iter(["", "n", "no", "y", "yes"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert confirm("proceed?") is False  # empty -> default N
    assert confirm("proceed?") is False  # n
    assert confirm("proceed?") is False  # no
    assert confirm("proceed?") is True   # y
    assert confirm("proceed?") is True   # yes


# ---------------------------------------------------------------------------
# error paths
# ---------------------------------------------------------------------------


def test_missing_inventory_reports_and_exits_one(
    tmp_path, waves_driver, capsys
):
    exit_code = main(
        ["wave", str(tmp_path / "missing.json"), "cargo.provision", "--dry"]
    )
    assert exit_code == 1
    assert waves_driver.calls == []  # never executed
    err = capsys.readouterr().err
    assert "ERROR:" in err and "does not exist" in err


def test_invalid_inventory_reports_and_exits_one(
    write_inventory, waves_driver, capsys
):
    # Valid JSON, invalid schema: fails validation before any execution.
    path = write_inventory({"host": "ubuntu26"})
    exit_code = main(["wave", str(path), "cargo.provision", "--dry"])
    assert exit_code == 1
    assert waves_driver.calls == []
    assert "ERROR:" in capsys.readouterr().err


def test_execution_error_reports_and_exits_one(
    valid_inventory, monkeypatch, capsys
):
    stub = StubDriver(error=CommandError("ubuntu26", "apt-get update", 100, "E: lock"))
    monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(
        ["operation", str(valid_inventory), "cargo.Packages", "--yes"]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "ERROR:" in err and "command failed on ubuntu26" in err


@pytest.mark.parametrize("mode", ["run", "wave"])
@pytest.mark.parametrize(
    "error",
    [
        RoleRecursionError("host ubuntu26: role composition recursed"),
        ActionInDeployError("action called inside a deploy"),
        ConnectionTimeoutError([("ubuntu26", 30.0, None)]),
        PrivilegeUnavailableError("ubuntu26", ["sudo", "su"]),
        RoleVarsError("'listen_prot' is not a variable of role 'apache'"),
        ValueError("apache -v output was not a version banner"),
        TypeError("unexpected role argument"),
    ],
)
def test_driver_errors_report_and_exit_one(
    valid_inventory, monkeypatch, capsys, error, mode
):
    # Every typed error either driver can raise is printed as one ERROR line
    # on stderr with exit status 1 -- never a traceback. Plain ValueError and
    # TypeError from a role body are handled at the driver boundary.
    if mode == "wave":
        stub = StubWavesDriver(error=error)
        monkeypatch.setattr(main_module, "execute_waves", stub)
        argv = ["wave", str(valid_inventory), "cargo.provision", "--yes"]
    else:
        stub = StubDriver(error=error)
        monkeypatch.setattr(main_module, "execute", stub)
        argv = ["operation", str(valid_inventory), "cargo.Packages", "--yes"]
    exit_code = main(argv)
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "ERROR:" in err and str(error) in err


def test_privilege_unavailable_error_reports_and_exits_one(
    valid_inventory, monkeypatch, capsys
):
    # No escalation tool on a host is a typed reemote error: exit status 1
    # with the standard ERROR line, never a traceback.
    error = PrivilegeUnavailableError("ubuntu26", ["sudo", "su"])
    stub = StubWavesDriver(error=error)
    monkeypatch.setattr(main_module, "execute_waves", stub)
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.provision", "--dry"]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert (
        "no privilege escalation available on ubuntu26: "
        "none of sudo, su is installed"
    ) in err
    assert "Traceback" not in err


def test_empty_driver_error_uses_exception_type(
    valid_inventory, monkeypatch, capsys
):
    stub = StubDriver(error=ValueError())
    monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(
        ["operation", str(valid_inventory), "cargo.Packages", "--yes"]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "ERROR:" in err and "ValueError" in err


def test_cli_bug_type_error_still_shows_a_traceback(
    valid_inventory, monkeypatch
):
    # The ValueError/TypeError catch is scoped to the driver boundary, so a
    # bug of either type in the CLI's own formatting code is not hidden.
    class BrokenReport:
        def tree(
            self, *, show_outcomes: bool = True, show_commands: bool = False
        ):
            raise TypeError("bug in formatter")

    async def stub(inventory, deploy, dry=False, *, on_trace=None):
        return BrokenReport(), []

    monkeypatch.setattr(main_module, "execute_waves", stub)
    with pytest.raises(TypeError, match="bug in formatter"):
        main(
            [
                "wave",
                str(valid_inventory),
                "cargo.provision",
                "--yes",
            ]
        )


def test_keyboard_interrupt_exits_one(
    valid_inventory, monkeypatch, capsys
):
    stub = StubDriver(error=KeyboardInterrupt())
    monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(
        ["operation", str(valid_inventory), "cargo.Packages", "--yes"]
    )
    assert exit_code == 1
    assert "Interrupted" in capsys.readouterr().err


def test_inventory_banner_is_not_printed(
    valid_inventory, driver, capsys
):
    main(["operation", str(valid_inventory), "cargo.Packages", "--dry"])
    out = capsys.readouterr().out
    assert "Inventory loaded" not in out
    assert str(valid_inventory) not in out
    assert "ubuntu26" in out


def test_usage_error_propagates_as_system_exit(driver):
    # Missing arguments: argparse exits with status 2 before anything loads.
    with pytest.raises(SystemExit) as excinfo:
        main(["wave", "inventory.json"])
    assert excinfo.value.code == 2
    assert driver.calls == []


# ---------------------------------------------------------------------------
# wave action: one named reusable wave through run_waves
# ---------------------------------------------------------------------------


class CaptureVars(BaseModel):
    """Role-variable model for the synthetic capture wave."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    present: bool = True
    tags: tuple[str, ...] = ()


def test_wave_dry_runs_one_wave_preview(
    valid_inventory, waves_driver, driver, capsys
):
    exit_code = main(
        [
            "wave",
            str(valid_inventory),
            "cargo.provision",
            "-D",
            "present=True",
            "--dry",
        ]
    )
    assert exit_code == 0
    assert [call["dry"] for call in waves_driver.calls] == [True]
    assert driver.calls == []  # the two-phase driver is never called
    out = capsys.readouterr().out
    assert (
        "--> Preview (wave driver, --dry: best-effort full preview; facts "
        "resolved, barriers assumed or marked unknown):"
        in out
    )
    assert "unknown until run" in out
    assert "Run log" not in out


def test_wave_dry_passes_inventory_and_deploy(valid_inventory, waves_driver):
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.provision", "--dry"]
    )
    assert exit_code == 0
    call = waves_driver.calls[0]
    assert call["inventory"] == [VALID_ENTRY]
    assert callable(call["deploy"])


def test_runner_execute_waves_requests_full_preview_when_dry(monkeypatch):
    import asyncio

    from reemote_cli import runner

    calls = []

    async def fake_run_waves(
        inventory, deploy, *, dry=False, preview_barriers=False
    ):
        calls.append(
            {
                "dry": dry,
                "preview_barriers": preview_barriers,
            }
        )
        return "report", []

    monkeypatch.setattr(runner, "run_waves", fake_run_waves)

    def deploy(host):
        if False:
            yield None

    assert asyncio.run(
        runner.execute_waves([VALID_ENTRY], deploy, dry=True)
    ) == ("report", [])
    assert asyncio.run(runner.execute_waves([VALID_ENTRY], deploy)) == (
        "report",
        [],
    )
    assert calls == [
        {"dry": True, "preview_barriers": True},
        {"dry": False, "preview_barriers": False},
    ]


def test_wave_yes_runs_apply_without_prompt(
    valid_inventory, waves_driver, capsys, monkeypatch
):
    def no_prompt(prompt):
        raise AssertionError("prompted even though --yes was given")

    monkeypatch.setattr("builtins.input", no_prompt)
    exit_code = main(
        [
            "wave",
            str(valid_inventory),
            "cargo.provision",
            "-D",
            "present=False",
            "--yes",
        ]
    )
    assert exit_code == 0
    assert [call["dry"] for call in waves_driver.calls] == [False]
    out = capsys.readouterr().out
    assert "--> Skipping change detection" in out
    assert "--> Wave tree (apply phase):" in out
    assert "--> Results:" in out
    assert "Detected changes" not in out


def _noop_op(ctx):
    """Minimal async-generator operation for constructed preview records."""
    if False:
        yield None


def _real_preview_report() -> WaveReport:
    """A full-preview report with assumed, estimated and truncated records."""
    return WaveReport(
        records=[
            StageRecord(
                wave=0,
                scope=(),
                host="web1",
                planned=PlannedOperation(
                    request=OperationRequest(func=_noop_op, name="Put config"),
                    changed=True,
                    reason=(
                        "file /etc/example/app.conf missing or differs from "
                        "the local source"
                    ),
                    commands=(),
                ),
            ),
            StageRecord(
                wave=0,
                scope=(),
                host="web1",
                barrier=ActionRequest(
                    action_cls=Shell, name="Install example"
                ),
                outcome=Result(exit_status=0, stdout="", stderr=""),
                assumed=True,
            ),
            StageRecord(
                wave=1,
                scope=(),
                host="web1",
                planned=PlannedOperation(
                    request=OperationRequest(
                        func=_noop_op, name="Enable example"
                    ),
                    changed=True,
                    reason="service state",
                    commands=(),
                ),
                estimated=True,
            ),
            StageRecord(
                wave=1,
                scope=(),
                host="web1",
                barrier=CheckpointRequest(name="configure done"),
                outcome=ApplyReport(
                    log=[
                        LogEntry(
                            host="web1",
                            name="Enable example",
                            changed=True,
                            reason="service state",
                        )
                    ]
                ),
                assumed=True,
                estimated=True,
            ),
            StageRecord(
                wave=1,
                scope=(),
                host="web1",
                truncated=(
                    "AttributeError: 'NoneType' object has no attribute "
                    "'encode'"
                ),
            ),
        ],
        wave_ids=[0, 1],
        dry=True,
        preview_barriers=True,
    )


def _real_apply_report() -> WaveReport:
    """An applied report whose tree carries no preview markers."""
    return WaveReport(
        records=[
            StageRecord(
                wave=0,
                scope=(),
                host="ubuntu26",
                log=LogEntry(
                    host="ubuntu26",
                    name="Update apt repositories",
                    changed=True,
                    reason="no fact read",
                ),
            )
        ],
        wave_ids=[0],
    )


class _ReportWavesDriver:
    """``execute_waves`` stand-in returning prepared real ``WaveReport``s."""

    def __init__(self, *reports):
        self.reports = list(reports)
        self.calls = []

    async def __call__(
        self, inventory, deploy, dry=False, *, on_trace=None
    ):
        self.calls.append({"dry": dry})
        return self.reports.pop(0), []


def test_wave_dry_real_preview_marks_assumptions_at_verbosity_zero(
    valid_inventory, monkeypatch, capsys
):
    stub = _ReportWavesDriver(_real_preview_report())
    monkeypatch.setattr(main_module, "execute_waves", stub)
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.provision", "--dry"]
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert (
        "--> Preview (wave driver, --dry: best-effort full preview; facts "
        "resolved, barriers assumed or marked unknown):"
    ) in out
    assert "    barrier: Install example (assumed)" in out
    assert "assumed exit 0 (not run)" not in out
    assert "would notify" not in out
    assert "web1: Enable example" in out
    assert "[changed: service state] (estimated)" in out
    assert "    barrier: configure done (assumed) (estimated)" in out
    assert (
        "    preview stopped after assumed barrier: "
        "AttributeError: 'NoneType' object has no attribute 'encode'"
    ) in out


def test_wave_dry_real_preview_shows_assumed_outcomes_with_verbose(
    valid_inventory, monkeypatch, capsys
):
    stub = _ReportWavesDriver(_real_preview_report())
    monkeypatch.setattr(main_module, "execute_waves", stub)
    exit_code = main(
        ["wave", "-v", str(valid_inventory), "cargo.provision", "--dry"]
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "web1: Enable example" in out
    assert "[changed: service state] (estimated)" in out
    assert (
        "    barrier: Install example → assumed exit 0 (not run)" in out
    )
    assert (
        "    barrier: configure done → would notify 1 host (assumed) "
        "(estimated)"
    ) in out
    assert (
        "    preview stopped after assumed barrier: "
        "AttributeError: 'NoneType' object has no attribute 'encode'"
    ) in out


def test_wave_default_previews_labels_best_effort_and_runs_apply(
    valid_inventory, waves_driver, capsys, monkeypatch
):
    answers = iter(["y"])
    prompts = []

    def fake_input(prompt):
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr("builtins.input", fake_input)
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.provision"]
    )
    assert exit_code == 0
    assert [call["dry"] for call in waves_driver.calls] == [True, False]
    out = capsys.readouterr().out
    assert (
        "--> Detected changes (best-effort preview; lines after an assumed "
        "barrier are estimated):"
    ) in out
    assert (
        "Best-effort preview displayed above (assumed barriers are marked; the "
        "apply pass starts from wave 0 and may differ), skip this step with -y"
    ) in out
    assert any("Execute?" in prompt for prompt in prompts)
    assert "--> Wave tree (apply phase):" in out
    assert "--> Results:" in out


def test_wave_preview_real_report_then_apply_tree_is_unmarked(
    valid_inventory, monkeypatch, capsys
):
    prompts = []

    def accept(prompt):
        prompts.append(prompt)
        return "y"

    monkeypatch.setattr("builtins.input", accept)
    stub = _ReportWavesDriver(_real_preview_report(), _real_apply_report())
    monkeypatch.setattr(main_module, "execute_waves", stub)
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.provision"]
    )
    assert exit_code == 0
    assert [call["dry"] for call in stub.calls] == [True, False]
    out = capsys.readouterr().out
    assert (
        "--> Detected changes (best-effort preview; lines after an assumed "
        "barrier are estimated):"
    ) in out
    assert (
        "Best-effort preview displayed above (assumed barriers are marked; the "
        "apply pass starts from wave 0 and may differ), skip this step with -y"
    ) in out
    assert any("Execute?" in prompt for prompt in prompts)
    preview_part, apply_part = out.split(
        "--> Wave tree (apply phase):", 1
    )
    assert "    barrier: Install example (assumed)" in preview_part
    assert "(estimated)" in preview_part
    assert "preview stopped after assumed barrier" in preview_part
    assert "(assumed)" not in apply_part
    assert "(estimated)" not in apply_part
    assert "unknown until run" not in apply_part
    assert "preview stopped after assumed barrier" not in apply_part
    assert "ubuntu26: Update apt repositories" in apply_part
    assert "--> Results:" in apply_part


def test_wave_default_decline_executes_nothing(
    valid_inventory, waves_driver, capsys, monkeypatch
):
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.provision"]
    )
    assert exit_code == 0
    assert [call["dry"] for call in waves_driver.calls] == [True]
    out = capsys.readouterr().out
    assert (
        "--> Detected changes (best-effort preview; lines after an assumed "
        "barrier are estimated):"
    ) in out
    assert "Aborted: no changes were executed." in out
    assert "Wave tree (apply phase)" not in out


def test_wave_default_closed_stdin_declines(
    valid_inventory, waves_driver, capsys, monkeypatch
):
    def closed_stdin(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed_stdin)
    exit_code = main(["wave", str(valid_inventory), "cargo.provision"])
    assert exit_code == 0
    assert [call["dry"] for call in waves_driver.calls] == [True]
    assert "Aborted: no changes were executed." in capsys.readouterr().out


def test_wave_uses_inventory_roles_and_decoded_overrides(
    write_inventory, waves_driver, monkeypatch
):
    captured = {}

    def capture_wave(v: VarsSet[CaptureVars]):
        def deploy(host):
            if False:
                yield None

        captured["vars"] = v
        return deploy

    module = types.ModuleType("reemote.waves.capture")
    module.wave = capture_wave
    monkeypatch.setitem(sys.modules, "reemote.waves.capture", module)
    inventory_path = write_inventory(
        [
            {
                **VALID_ENTRY,
                "roles": {
                    "capture.wave": {
                        "present": False,
                        "tags": ["inv-a", "inv-b"],
                    }
                },
            }
        ]
    )
    exit_code = main(
        [
            "wave",
            str(inventory_path),
            "capture.wave",
            "-D",
            "tags=cli-a,cli-b",
            "--dry",
        ]
    )
    assert exit_code == 0
    assert callable(waves_driver.calls[0]["deploy"])
    seen = captured["vars"]
    assert seen.role == "capture.wave"
    assert seen["ubuntu26"].present is False
    assert seen["ubuntu26"].tags == ("cli-a", "cli-b")


def test_wave_unknown_wave_reports_error_before_execution(
    valid_inventory, waves_driver, capsys
):
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.NoSuchWave", "--dry"]
    )
    assert exit_code == 1
    assert waves_driver.calls == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ERROR:" in captured.err
    assert "no wave named 'NoSuchWave'" in captured.err


def test_wave_malformed_name_reports_error_before_execution(
    valid_inventory, waves_driver, capsys
):
    exit_code = main(["wave", str(valid_inventory), "cargo", "--dry"])
    assert exit_code == 1
    assert waves_driver.calls == []
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "invalid wave name" in err


def test_wave_invalid_role_variable_reports_one_line_before_execution(
    valid_inventory, waves_driver, capsys
):
    exit_code = main(
        [
            "wave",
            str(valid_inventory),
            "cargo.provision",
            "-D",
            "present=not-a-bool",
            "--dry",
        ]
    )
    assert exit_code == 1
    assert waves_driver.calls == []
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "ERROR:" in err
    assert "invalid variables for wave 'cargo.provision'" in err


def test_wave_factory_failure_reports_error_before_execution(
    valid_inventory, waves_driver, monkeypatch, capsys
):
    def broken_wave(v: VarsSet[CaptureVars]):
        raise ValueError("cannot build wave")

    module = types.ModuleType("reemote.waves.broken_wave")
    module.broken = broken_wave
    monkeypatch.setitem(sys.modules, "reemote.waves.broken_wave", module)
    exit_code = main(
        ["wave", str(valid_inventory), "broken_wave.broken", "--dry"]
    )
    assert exit_code == 1
    assert waves_driver.calls == []
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "failed to build its deploy" in err
    assert "cannot build wave" in err


def test_wave_execution_error_reports_and_exits_one(
    valid_inventory, monkeypatch, capsys
):
    stub = StubWavesDriver(
        error=CommandError(
            "ubuntu26", "rustup default stable", 1, "E: network"
        )
    )
    monkeypatch.setattr(main_module, "execute_waves", stub)
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.provision", "--yes"]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "command failed on ubuntu26" in err


def test_wave_driver_error_is_flattened(
    valid_inventory, monkeypatch, capsys
):
    stub = StubWavesDriver(error=ValueError("first line\nsecond line"))
    monkeypatch.setattr(main_module, "execute_waves", stub)
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.provision", "--yes"]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "ERROR:" in err and "first line second line" in err


# ---------------------------------------------------------------------------
# wave action: async role factories under the roles namespace
# ---------------------------------------------------------------------------


def test_wave_awaits_async_role_factory(valid_inventory, waves_driver, monkeypatch):
    captured = {}

    async def async_capture(v: VarsSet[CaptureVars]):
        def deploy(host):
            if False:
                yield None

        captured["vars"] = v
        return deploy

    module = types.ModuleType("reemote.roles.async_capture")
    module.async_capture = async_capture
    monkeypatch.setitem(sys.modules, "reemote.roles.async_capture", module)
    exit_code = main(
        ["wave", str(valid_inventory), "roles.async_capture", "--dry"]
    )
    assert exit_code == 0
    assert callable(waves_driver.calls[0]["deploy"])
    assert captured["vars"].role == "roles.async_capture"


def test_wave_async_role_factory_failure_reports_error_before_execution(
    valid_inventory, waves_driver, monkeypatch, capsys
):
    async def broken_async_role(v: VarsSet[CaptureVars]):
        raise ValueError("cannot build async role")

    module = types.ModuleType("reemote.roles.async_broken")
    module.async_broken = broken_async_role
    monkeypatch.setitem(sys.modules, "reemote.roles.async_broken", module)
    exit_code = main(
        ["wave", str(valid_inventory), "roles.async_broken", "--dry"]
    )
    assert exit_code == 1
    assert waves_driver.calls == []
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "ERROR:" in err
    assert "failed to build its deploy" in err
    assert "cannot build async role" in err


# ---------------------------------------------------------------------------
# -D/--define usage errors
# ---------------------------------------------------------------------------


def test_malformed_define_is_a_usage_error(waves_driver, capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["wave", "inventory.json", "cargo.provision", "-D", "listen_port"])
    assert excinfo.value.code == 2
    assert waves_driver.calls == []
    err = capsys.readouterr().err
    assert "invalid -D/--define value" in err
    assert "expected KEY=VALUE" in err
    assert "use KEY= for an empty value" in err


# ---------------------------------------------------------------------------
# fact action: gather one reemote fact on every host
# ---------------------------------------------------------------------------


def test_fact_gathers_on_all_hosts_and_prints_json(
    valid_inventory, fact_driver, capsys
):
    results = {"ubuntu26": [{"name": "ripgrep", "version": "14.1.0"}]}
    fact_driver.results = results
    exit_code = main(
        ["fact", str(valid_inventory), "cargo.CargoPackages"]
    )
    assert exit_code == 0
    call = fact_driver.calls[0]
    assert call["inventory"] == [VALID_ENTRY]
    assert call["fact_cls"].__name__ == "CargoPackages"
    assert call["kwargs"] == {}
    out = capsys.readouterr().out
    assert "Inventory loaded" not in out
    assert str(valid_inventory) not in out
    assert "--> Fact data for: cargo.CargoPackages\n" in out
    assert "== ubuntu26:" not in out
    assert json.dumps({"ubuntu26": results["ubuntu26"]}, indent=4) in out


def test_fact_parameters_are_forwarded_as_kwargs(
    valid_inventory, fact_driver, capsys
):
    fact_driver.results = {"ubuntu26": "14.1.0"}
    exit_code = main(
        [
            "fact",
            str(valid_inventory),
            "cargo.CargoAvailableVersion",
            "-D",
            "package=ripgrep",
        ]
    )
    assert exit_code == 0
    call = fact_driver.calls[0]
    assert call["fact_cls"].__name__ == "CargoAvailableVersion"
    assert call["kwargs"] == {"package": "ripgrep"}
    out = capsys.readouterr().out
    assert (
        "--> Fact data for: cargo.CargoAvailableVersion(ripgrep)\n" in out
    )
    assert json.dumps({"ubuntu26": "14.1.0"}, indent=4) in out


def test_fact_parameters_are_coerced_using_fact_signature(
    valid_inventory, fact_driver
):
    exit_code = main(
        [
            "fact",
            str(valid_inventory),
            "files.FindFiles",
            "-D",
            "path=/tmp",
            "-D",
            "quote_path=false",
        ]
    )
    assert exit_code == 0
    assert fact_driver.calls[0]["kwargs"] == {
        "path": "/tmp",
        "quote_path": False,
    }


def test_fact_list_parameter_accepts_comma_and_repeated_keys(
    valid_inventory, fact_driver, capsys
):
    fact_driver.results = {"ubuntu26": {"net.ipv4.ip_forward": "1"}}
    exit_code = main(
        [
            "fact",
            str(valid_inventory),
            "sysctl.Sysctl",
            "-D",
            "keys=net.ipv4.ip_forward,vm.swappiness",
            "-D",
            "keys=net.ipv4.ip_forward",
        ]
    )
    assert exit_code == 0
    assert fact_driver.calls[0]["kwargs"] == {
        "keys": ["net.ipv4.ip_forward", "vm.swappiness", "net.ipv4.ip_forward"]
    }
    out = capsys.readouterr().out
    assert "sysctl.Sysctl([" in out
    assert "net.ipv4.ip_forward" in out


def test_fact_list_parameter_empty_value_is_empty_list(
    valid_inventory, fact_driver
):
    exit_code = main(
        [
            "fact",
            str(valid_inventory),
            "sysctl.Sysctl",
            "-D",
            "keys=",
        ]
    )
    assert exit_code == 0
    assert fact_driver.calls[0]["kwargs"] == {"keys": []}


def test_fact_prints_hosts_in_inventory_order(
    write_inventory, fact_driver, capsys
):
    entries = [
        {**VALID_ENTRY, "host": "zeta"},
        {**VALID_ENTRY, "host": "alpha"},
    ]
    inventory = write_inventory(entries)
    fact_driver.results = {"zeta": 1, "alpha": 2}
    exit_code = main(["fact", str(inventory), "cargo.CargoPackages"])
    assert exit_code == 0
    out = capsys.readouterr().out
    heading = "--> Fact data for: cargo.CargoPackages\n"
    assert heading in out
    payload = json.loads(out.split(heading, 1)[1])
    assert payload == {"zeta": 1, "alpha": 2}
    assert list(payload) == ["zeta", "alpha"]


def test_fact_non_json_value_is_rendered_with_str(
    valid_inventory, fact_driver, capsys
):
    fact_driver.results = {
        "ubuntu26": datetime.datetime(2026, 12, 18, 12, 0, 0)
    }
    exit_code = main(
        ["fact", str(valid_inventory), "cargo.CargoPackages"]
    )
    assert exit_code == 0
    assert '"2026-12-18 12:00:00"' in capsys.readouterr().out


def test_fact_unknown_fact_reports_error_before_execution(
    valid_inventory, fact_driver, capsys
):
    exit_code = main(
        ["fact", str(valid_inventory), "cargo.NoSuchFact"]
    )
    assert exit_code == 1
    assert fact_driver.calls == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ERROR:" in captured.err
    assert "no fact named 'NoSuchFact'" in captured.err


def test_fact_missing_required_parameter_reports_error(
    valid_inventory, fact_driver, capsys
):
    exit_code = main(
        [
            "fact",
            str(valid_inventory),
            "cargo.CargoAvailableVersion",
        ]
    )
    assert exit_code == 1
    assert fact_driver.calls == []
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "invalid parameters for fact cargo.CargoAvailableVersion" in err
    assert "package" in err


def test_fact_unknown_parameter_reports_error_without_echoing_value(
    valid_inventory, fact_driver, capsys
):
    exit_code = main(
        [
            "fact",
            str(valid_inventory),
            "cargo.CargoAvailableVersion",
            "-D",
            "package=ripgrep",
            "-D",
            "bogus=supersecret",
        ]
    )
    assert exit_code == 1
    assert fact_driver.calls == []
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "unknown parameter 'bogus'" in err
    assert "supersecret" not in err


def test_fact_invalid_coerced_value_reports_error_without_echoing_value(
    valid_inventory, fact_driver, capsys
):
    exit_code = main(
        [
            "fact",
            str(valid_inventory),
            "files.FindFiles",
            "-D",
            "path=/tmp",
            "-D",
            "quote_path=supersecret",
        ]
    )
    assert exit_code == 1
    assert fact_driver.calls == []
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "invalid boolean value for parameter 'quote_path'" in err
    assert "supersecret" not in err


def test_fact_execution_error_reports_and_exits_one(
    valid_inventory, monkeypatch, capsys
):
    stub = StubFactDriver(
        error=CommandError("ubuntu26", "cargo search ripgrep", 100, "E: registry")
    )
    monkeypatch.setattr(main_module, "execute_fact", stub)
    exit_code = main(
        [
            "fact",
            str(valid_inventory),
            "cargo.CargoAvailableVersion",
            "-D",
            "package=ripgrep",
        ]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "command failed on ubuntu26" in err


def test_fact_driver_error_is_flattened(
    valid_inventory, monkeypatch, capsys
):
    stub = StubFactDriver(error=ValueError("first line\nsecond line"))
    monkeypatch.setattr(main_module, "execute_fact", stub)
    exit_code = main(
        ["fact", str(valid_inventory), "cargo.CargoPackages"]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "ERROR:" in err and "first line second line" in err


# ---------------------------------------------------------------------------
# operation action: run one reemote operation on every host
# ---------------------------------------------------------------------------


def test_operation_dry_runs_generated_deploy_through_run_driver(
    valid_inventory, driver, capsys
):
    from reemote import OperationRequest
    from reemote.modules.cargo import packages

    exit_code = main(
        [
            "operation",
            str(valid_inventory),
            "cargo.Packages",
            "-D",
            "packages=ripgrep",
            "-D",
            "present=true",
            "--dry",
        ]
    )
    assert exit_code == 0
    assert [call["dry"] for call in driver.calls] == [True]
    call = driver.calls[0]
    assert call["inventory"] == [VALID_ENTRY]
    requests = list(call["deploy"](object()))
    assert len(requests) == 1
    request = requests[0]
    assert isinstance(request, OperationRequest)
    assert request.func is packages
    assert request.kwargs == {"packages": "ripgrep", "present": True}
    out = capsys.readouterr().out
    assert "Inventory loaded" not in out
    assert "--> Detected changes:" in out
    assert "--> Starting operation:" not in out


def test_operation_yes_runs_apply_without_prompt(
    valid_inventory, driver, capsys, monkeypatch
):
    def no_prompt(prompt):
        raise AssertionError("prompted even though --yes was given")

    monkeypatch.setattr("builtins.input", no_prompt)
    exit_code = main(
        [
            "operation",
            str(valid_inventory),
            "cargo.Packages",
            "-D",
            "packages=ripgrep",
            "--yes",
        ]
    )
    assert exit_code == 0
    assert [call["dry"] for call in driver.calls] == [False]
    out = capsys.readouterr().out
    assert "--> Skipping change detection" in out
    assert "--> Starting operation: Update apt repositories" in out
    assert "--> Results:" in out
    assert "Detected changes" not in out


def test_operation_default_prompts_and_aborts_on_decline(
    valid_inventory, driver, capsys, monkeypatch
):
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    exit_code = main(
        [
            "operation",
            str(valid_inventory),
            "cargo.Packages",
            "-D",
            "packages=ripgrep",
        ]
    )
    assert exit_code == 0
    assert [call["dry"] for call in driver.calls] == [True]
    out = capsys.readouterr().out
    assert "Aborted: no changes were executed." in out
    assert "--> Starting operation:" not in out
    assert "--> Results:" not in out


def test_operation_default_confirm_runs_apply(
    valid_inventory, driver, capsys, monkeypatch
):
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    exit_code = main(
        ["operation", str(valid_inventory), "cargo.Packages"]
    )
    assert exit_code == 0
    assert [call["dry"] for call in driver.calls] == [True, False]
    out = capsys.readouterr().out
    assert "--> Detected changes:" in out
    assert "--> Starting operation: Update apt repositories" in out
    assert "--> Results:" in out


def test_operation_sequence_parameters_become_tuples(
    valid_inventory, driver
):
    exit_code = main(
        [
            "operation",
            str(valid_inventory),
            "cargo.Packages",
            "-D",
            "packages=ripgrep",
            "-D",
            "packages=fd-find",
            "-D",
            "features=foo,bar",
            "-D",
            "present=false",
            "--dry",
        ]
    )
    assert exit_code == 0
    request = next(iter(driver.calls[0]["deploy"](None)))
    assert request.kwargs == {
        "packages": ("ripgrep", "fd-find"),
        "features": ("foo", "bar"),
        "present": False,
    }


def test_operation_camel_case_name_resolves_snake_case_operation(
    valid_inventory, driver
):
    from reemote.modules.cargo import cache_clean

    exit_code = main(
        ["operation", str(valid_inventory), "cargo.CacheClean", "--dry"]
    )
    assert exit_code == 0
    request = next(iter(driver.calls[0]["deploy"](None)))
    assert request.func is cache_clean
    assert request.kwargs == {}


def test_operation_resolves_and_validates_before_execution(
    valid_inventory, driver, capsys
):
    exit_code = main(
        ["operation", str(valid_inventory), "cargo.NoSuchOperation", "--dry"]
    )
    assert exit_code == 1
    assert driver.calls == []
    captured = capsys.readouterr()
    assert "ERROR:" in captured.err
    assert "no operation named 'NoSuchOperation'" in captured.err


def test_operation_non_operation_attribute_is_rejected(
    valid_inventory, driver, capsys
):
    exit_code = main(
        ["operation", str(valid_inventory), "cargo.CargoPackages", "--dry"]
    )
    assert exit_code == 1
    assert driver.calls == []
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "is not a reemote operation" in err


def test_operation_missing_required_parameter_reports_error(
    valid_inventory, driver, capsys
):
    exit_code = main(
        ["operation", str(valid_inventory), "apt.build_dep", "--dry"]
    )
    assert exit_code == 1
    assert driver.calls == []
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "invalid parameters for operation apt.build_dep" in err
    assert "package" in err


def test_operation_invalid_coerced_value_reports_error_without_echoing_value(
    valid_inventory, driver, capsys
):
    exit_code = main(
        [
            "operation",
            str(valid_inventory),
            "cargo.Packages",
            "-D",
            "packages=ripgrep",
            "-D",
            "present=supersecret",
            "--dry",
        ]
    )
    assert exit_code == 1
    assert driver.calls == []
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "invalid boolean value for parameter 'present'" in err
    assert "supersecret" not in err


def test_operation_unknown_parameter_reports_error_without_echoing_value(
    valid_inventory, driver, capsys
):
    exit_code = main(
        [
            "operation",
            str(valid_inventory),
            "server.wait_service",
            "-D",
            "service=nginx",
            "-D",
            "bogus=supersecret",
            "--dry",
        ]
    )
    assert exit_code == 1
    assert driver.calls == []
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "unknown parameter 'bogus'" in err
    assert "supersecret" not in err


def test_operation_execution_error_reports_and_exits_one(
    valid_inventory, monkeypatch, capsys
):
    stub = StubDriver(error=CommandError("ubuntu26", "cargo install ripgrep", 101, "E: registry"))
    monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(
        [
            "operation",
            str(valid_inventory),
            "cargo.Packages",
            "-D",
            "packages=ripgrep",
            "--yes",
        ]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "ERROR:" in err
    assert "command failed on ubuntu26" in err


def test_operation_driver_error_is_flattened(
    valid_inventory, monkeypatch, capsys
):
    stub = StubDriver(error=ValueError("first line\nsecond line"))
    monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(
        ["operation", str(valid_inventory), "cargo.Packages", "--yes"]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "ERROR:" in err and "first line second line" in err


# ---------------------------------------------------------------------------
# -v / -vv / -vvv verbosity
# ---------------------------------------------------------------------------


def _emit_trace_events(on_trace):
    on_trace(FactTrace(host="ubuntu26", fact="cargo.CargoPackages"))
    on_trace(
        CommandTrace(
            host="ubuntu26",
            command="apt-get update",
            exit_status=0,
            stdout="Hit:1 http://example.test\n",
            stderr="",
        )
    )


def test_verbosity_off_passes_a_silent_trace_printer(
    valid_inventory, waves_driver, fact_driver
):
    main(["wave", str(valid_inventory), "cargo.provision", "--dry"])
    main(["fact", str(valid_inventory), "cargo.CargoPackages"])
    for trace in (
        waves_driver.calls[0]["on_trace"],
        fact_driver.calls[0]["on_trace"],
    ):
        assert isinstance(trace, main_module.TracePrinter)
        assert trace.verbosity == 0


@pytest.mark.parametrize(
    "flags,expected",
    [
        (["-v"], 1),
        (["-vv"], 2),
        (["-vvv"], 3),
    ],
)
def test_verbosity_passes_trace_printer_to_every_driver(
    valid_inventory,
    driver,
    waves_driver,
    fact_driver,
    flags,
    expected,
):
    main(
        [
            "operation",
            *flags,
            str(valid_inventory),
            "cargo.Packages",
            "--dry",
        ]
    )
    main(
        [
            "wave",
            *flags,
            str(valid_inventory),
            "cargo.provision",
            "--dry",
        ]
    )
    main(["fact", *flags, str(valid_inventory), "cargo.CargoPackages"])
    traces = [
        driver.calls[0]["on_trace"],
        waves_driver.calls[0]["on_trace"],
        fact_driver.calls[0]["on_trace"],
    ]
    for trace in traces:
        assert isinstance(trace, main_module.TracePrinter)
        assert trace.verbosity == expected


@pytest.mark.parametrize(
    "flags,fact_shown,command_shown,output_shown",
    [
        ([], False, False, False),
        (["-v"], True, False, False),
        (["-vv"], True, True, False),
        (["-vvv"], True, True, True),
    ],
)
def test_verbosity_trace_output_is_cumulative_for_every_action(
    valid_inventory,
    monkeypatch,
    capsys,
    flags,
    fact_shown,
    command_shown,
    output_shown,
):
    async def deploy_stub(inventory, deploy, dry=False, *, on_trace=None):
        if on_trace is not None:
            _emit_trace_events(on_trace)
        return {"ubuntu26": [PLANNED]}, None, []

    async def waves_stub(inventory, deploy, dry=False, *, on_trace=None):
        if on_trace is not None:
            _emit_trace_events(on_trace)
        return StubWaveReport(), []

    async def fact_stub(inventory, fact_cls, kwargs=None, *, on_trace=None):
        if on_trace is not None:
            _emit_trace_events(on_trace)
        return {entry["host"]: {"ok": True} for entry in inventory}

    monkeypatch.setattr(main_module, "execute", deploy_stub)
    monkeypatch.setattr(main_module, "execute_waves", waves_stub)
    monkeypatch.setattr(main_module, "execute_fact", fact_stub)

    invocations = [
        ["wave", str(valid_inventory), "cargo.provision", "--dry"],
        ["fact", str(valid_inventory), "cargo.CargoPackages"],
        ["operation", str(valid_inventory), "cargo.Packages", "--dry"],
    ]
    fact_line = "    [ubuntu26] Loaded fact cargo.CargoPackages"
    command_line = "    [ubuntu26] >>> apt-get update"
    output_line = "    [ubuntu26] Hit:1 http://example.test"
    for argv in invocations:
        assert main([*argv, *flags]) == 0
        captured = capsys.readouterr()
        out, err = captured.out, captured.err
        assert (fact_line in err) is fact_shown
        assert (command_line in err) is command_shown
        assert (output_line in err) is output_shown
        assert fact_line not in out
        assert command_line not in out
        assert output_line not in out


@pytest.mark.parametrize("flags", [[], ["-v"], ["-vv"], ["-vvv"]])
def test_failed_command_output_is_shown_on_stderr_at_every_verbosity(
    valid_inventory,
    monkeypatch,
    capsys,
    flags,
):
    async def deploy_stub(inventory, deploy, dry=False, *, on_trace=None):
        on_trace(
            CommandTrace(
                host="ubuntu26",
                command="apt-get install ripgrep",
                exit_status=100,
                stdout="Reading package lists...\n",
                stderr="E: Unable to locate package ripgrep\n",
            )
        )
        raise CommandError(
            "ubuntu26",
            "apt-get install ripgrep",
            100,
            "E: Unable to locate package ripgrep",
        )

    monkeypatch.setattr(main_module, "execute", deploy_stub)

    assert (
        main(
            [
                "operation",
                str(valid_inventory),
                "cargo.Packages",
                "--yes",
                *flags,
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    err = captured.err
    assert "    [ubuntu26] >>> apt-get install ripgrep" in err
    assert "    [ubuntu26] Reading package lists..." in err
    assert "    [ubuntu26] E: Unable to locate package ripgrep" in err
    assert "ERROR:" in err
    assert ">>> apt-get install ripgrep" not in captured.out


def test_wave_dry_hides_barrier_outcomes_without_verbose(
    valid_inventory, waves_driver, capsys
):
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.provision", "--dry"]
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "barrier: probe" not in out
    assert "unknown until run" in out
    assert waves_driver.reports[0].show_outcomes_calls == [False]


def test_wave_dry_shows_barrier_outcomes_with_verbose(
    valid_inventory, waves_driver, capsys
):
    exit_code = main(
        ["wave", "-v", str(valid_inventory), "cargo.provision", "--dry"]
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "barrier: probe → True" in out
    assert waves_driver.reports[0].show_outcomes_calls == [True]


def test_wave_preview_and_apply_follow_verbosity(
    valid_inventory, waves_driver, capsys, monkeypatch
):
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.provision"]
    )
    assert exit_code == 0
    assert [r.show_outcomes_calls for r in waves_driver.reports] == [
        [False],
        [False],
    ]
    assert "barrier: probe" not in capsys.readouterr().out

    waves_driver.reports.clear()
    exit_code = main(
        ["wave", "-v", str(valid_inventory), "cargo.provision"]
    )
    assert exit_code == 0
    assert [r.show_outcomes_calls for r in waves_driver.reports] == [
        [True],
        [True],
    ]
    assert "barrier: probe → True" in capsys.readouterr().out


@pytest.mark.parametrize("flags", [[], ["-v"], ["-vv"], ["-vvv"]])
def test_wave_tree_omits_generated_commands_at_every_verbosity(
    valid_inventory, waves_driver, capsys, monkeypatch, flags
):
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    exit_code = main(
        [
            "wave",
            *flags,
            str(valid_inventory),
            "cargo.provision",
        ]
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "$ sudo anything" not in out
    assert [r.show_commands_calls for r in waves_driver.reports] == [
        [False],
        [False],
    ]


# ---------------------------------------------------------------------------
# --format {text,json}
# ---------------------------------------------------------------------------


LOCAL_NOISY_SOURCE = """\
from collections.abc import Generator
from typing import Any

from reemote import Deploy, Host, Shell, StageItem, act, checkpoint

print("load noise")


def hello() -> Deploy:
    print("factory noise")

    def deploy(host: Host) -> Generator[StageItem, Any]:
        yield act(Shell, command="cat /tmp/before", name="Read before")
        print("body noise")
        yield checkpoint("after resume")

    return deploy
"""


def _json_noisy_report() -> WaveReport:
    """A full-preview report with an unknown barrier and a truncation."""
    return WaveReport(
        records=[
            StageRecord(
                wave=0,
                scope=("web",),
                host="web1",
                planned=PlannedOperation(
                    request=OperationRequest(
                        func=_noop_op, name="Put config", sudo=True
                    ),
                    changed=True,
                    reason="file changed",
                    commands=(),
                ),
            ),
            StageRecord(
                wave=1,
                scope=("web",),
                host="web1",
                barrier=ActionRequest(
                    action_cls=Shell, name="Bespoke"
                ),
                unknown=True,
            ),
            StageRecord(
                wave=2,
                scope=("web",),
                host="web2",
                truncated="RuntimeError: boom",
            ),
        ],
        wave_ids=[0, 1, 2],
        dry=True,
        preview_barriers=True,
    )


def test_wave_dry_format_json_prints_one_parseable_plan(
    valid_inventory, monkeypatch, capsys
):
    report = _json_noisy_report()
    stub = _ReportWavesDriver(report)
    monkeypatch.setattr(main_module, "execute_waves", stub)
    exit_code = main(
        [
            "wave",
            str(valid_inventory),
            "cargo.provision",
            "--dry",
            "--format",
            "json",
        ]
    )
    assert exit_code == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == execution_plan(report)
    assert captured.out == format_execution_plan(report) + "\n"
    assert "--> " not in captured.out
    assert captured.err == ""
    assert [call["dry"] for call in stub.calls] == [True]
    assert stub.calls and len(stub.calls) == 1
    plan = json.loads(captured.out)
    assert plan["schema"] == "reemote.plan/v1"
    assert plan["phase"] == "preview"
    assert plan["preview"] == {
        "barriers": "assumed",
        "complete": False,
        "assumption_free": False,
        "assumed_barriers": 0,
        "unknown_barriers": 1,
        "truncated_hosts": ["web2"],
    }
    assert [record["kind"] for record in plan["records"]] == [
        "step",
        "barrier",
        "truncated",
    ]


def test_wave_dry_format_text_matches_existing_output(
    valid_inventory, waves_driver, capsys
):
    exit_code = main(
        ["wave", str(valid_inventory), "cargo.provision", "--dry"]
    )
    assert exit_code == 0
    default_out = capsys.readouterr().out

    exit_code = main(
        [
            "wave",
            str(valid_inventory),
            "cargo.provision",
            "--dry",
            "--format",
            "text",
        ]
    )
    assert exit_code == 0
    text_out = capsys.readouterr().out
    assert text_out == default_out
    assert text_out.startswith(main_module.WAVES_DRY_HEADING)
    assert "unknown until run" in text_out


def test_wave_format_json_redirects_factory_and_body_prints(
    valid_inventory, monkeypatch, capsys
):
    report = _json_noisy_report()

    async def noisy_factory(wave_name, inventory, overrides):
        print("factory noise")

        def deploy(host):
            if False:
                yield None

        return deploy

    async def noisy_waves(inventory, deploy, dry=False, *, on_trace=None):
        print("body noise")
        return report, []

    monkeypatch.setattr(main_module, "make_wave_deploy", noisy_factory)
    monkeypatch.setattr(main_module, "execute_waves", noisy_waves)
    exit_code = main(
        [
            "wave",
            str(valid_inventory),
            "cargo.provision",
            "--dry",
            "--format",
            "json",
        ]
    )
    assert exit_code == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == execution_plan(report)
    assert "-->" not in captured.out
    for noise in ("factory noise", "body noise"):
        assert noise not in captured.out
        assert noise in captured.err


@pytest.mark.parametrize("yes_flag", [False, True])
def test_local_format_json_redirects_real_body_prints_after_assumed_barrier(
    tmp_path, valid_inventory, monkeypatch, capsys, yes_flag
):
    """A real generator resumed past an assumed barrier keeps its prints on stderr."""
    wave_path = tmp_path / "noisy.py"
    wave_path.write_text(LOCAL_NOISY_SOURCE, encoding="utf-8")

    real_run_waves = runner_module.run_waves
    seen_calls = []

    async def tracking_run_waves(inventory, deploy, **kwargs):
        seen_calls.append(kwargs)
        return await real_run_waves(inventory, deploy, **kwargs)

    async def fail_shell_process(*args, **kwargs):
        raise AssertionError("Shell.process ran during an assumed preview")

    def forbid_prompt(*args, **kwargs):
        raise AssertionError("JSON preview prompted for confirmation")

    monkeypatch.setattr(runner_module, "run_waves", tracking_run_waves)
    monkeypatch.setattr(Shell, "process", fail_shell_process)
    monkeypatch.setattr(main_module, "confirm", forbid_prompt)

    argv = [
        "local",
        str(valid_inventory),
        str(wave_path),
        "hello",
        "--dry",
        "--format",
        "json",
    ]
    if yes_flag:
        argv.append("--yes")
    exit_code = main(argv)

    assert exit_code == 0
    assert len(seen_calls) == 1
    assert seen_calls[0]["dry"] is True
    assert seen_calls[0]["preview_barriers"] is True
    captured = capsys.readouterr()
    plan = json.loads(captured.out)
    assert plan["schema"] == "reemote.plan/v1"
    assert plan["phase"] == "preview"
    assert plan["preview"]["barriers"] == "assumed"
    assert plan["hosts"]
    assert "-->" not in captured.out
    labels = [r.get("label") for r in plan["records"] if r["kind"] == "barrier"]
    # Reaching the post-print checkpoint proves the body resumed past the
    # assumed Shell barrier and executed print("body noise").
    assert "Read before" in labels
    assert "after resume" in labels
    assert labels.index("after resume") > labels.index("Read before")
    for noise in ("load noise", "factory noise", "body noise"):
        assert noise not in captured.out
        assert noise in captured.err


def test_format_json_keeps_trace_on_stderr(
    valid_inventory, monkeypatch, capsys
):
    report = _json_noisy_report()

    async def traced_waves(inventory, deploy, dry=False, *, on_trace=None):
        _emit_trace_events(on_trace)
        return report, []

    monkeypatch.setattr(main_module, "execute_waves", traced_waves)
    exit_code = main(
        [
            "wave",
            "-v",
            str(valid_inventory),
            "cargo.provision",
            "--dry",
            "--format",
            "json",
        ]
    )
    assert exit_code == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == execution_plan(report)
    assert "Loaded fact cargo.CargoPackages" in captured.err
    assert "Loaded fact" not in captured.out
