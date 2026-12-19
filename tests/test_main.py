# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""End-to-end tests for ``reemote_cli.main``.

``reemote_cli.runner.execute``, ``reemote_cli.runner.execute_waves`` and
``reemote_cli.runner.execute_fact`` -- the only seams that would touch the
network -- are stubbed with in-memory drivers, so the ``--dry``, ``--yes``,
``waves``, ``wave``, ``fact``, ``operation``, prompt and error paths
of the CLI run offline. Everything else (argument parsing, inventory loading,
deploy loading, wave/fact/operation resolution and ``-D`` validation) is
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
    CommandError,
    CommandTrace,
    ConnectionTimeoutError,
    FactTrace,
    RoleRecursionError,
    RoleVarsError,
    VarsSet,
)

from reemote_cli import main as main_module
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


class StubWaveReport:
    """Minimal WaveReport stand-in exposing ``tree()`` and ``merged()``."""

    def tree(self) -> str:
        return WAVE_TREE

    def merged(self):
        return REPORT


class StubWavesDriver:
    """In-memory replacement for ``reemote_cli.runner.execute_waves``."""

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
        return StubWaveReport(), []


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


# ---------------------------------------------------------------------------
# --dry
# ---------------------------------------------------------------------------


def test_dry_runs_prepare_only(valid_inventory, example_deploy_path, driver, capsys):
    exit_code = main(
        ["deploy", str(valid_inventory), str(example_deploy_path), "deploy", "--dry"]
    )
    assert exit_code == 0
    assert [call["dry"] for call in driver.calls] == [True]
    out = capsys.readouterr().out
    assert "--> Detected changes:" in out
    assert "ubuntu26" in out
    assert "--> Starting operation:" not in out


def test_dry_passes_the_inventory_and_deploy(
    valid_inventory, example_deploy_path, driver
):
    main(["deploy", str(valid_inventory), str(example_deploy_path), "deploy", "--dry"])
    call = driver.calls[0]
    assert call["inventory"] == [VALID_ENTRY]
    assert callable(call["deploy"])


# ---------------------------------------------------------------------------
# --yes
# ---------------------------------------------------------------------------


def test_yes_runs_apply_without_prompt(
    valid_inventory, example_deploy_path, driver, capsys, monkeypatch
):
    def no_prompt(prompt):
        raise AssertionError("prompted even though --yes was given")

    monkeypatch.setattr("builtins.input", no_prompt)
    exit_code = main(
        ["deploy", str(valid_inventory), str(example_deploy_path), "deploy", "--yes"]
    )
    assert exit_code == 0
    assert [call["dry"] for call in driver.calls] == [False]
    out = capsys.readouterr().out
    assert "--> Skipping change detection" in out
    assert "--> Starting operation: Update apt repositories" in out
    assert "--> Results:" in out
    assert "Detected changes" not in out


# ---------------------------------------------------------------------------
# default: detected changes, prompt, then apply
# ---------------------------------------------------------------------------


def test_default_confirm_runs_apply(
    valid_inventory, example_deploy_path, driver, capsys, monkeypatch
):
    answers = iter(["y"])
    prompts = []

    def fake_input(prompt):
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr("builtins.input", fake_input)
    exit_code = main(["deploy", str(valid_inventory), str(example_deploy_path), "deploy"])
    assert exit_code == 0
    # Prepare first (dry), then apply.
    assert [call["dry"] for call in driver.calls] == [True, False]
    out = capsys.readouterr().out
    assert "--> Detected changes:" in out
    # pyinfra's wording is printed above the Execute? prompt.
    assert "Detected changes displayed above, skip this step with -y" in out
    assert any("Execute?" in prompt for prompt in prompts)
    assert "--> Starting operation: Update apt repositories" in out
    assert "--> Results:" in out


def test_default_decline_executes_nothing(
    valid_inventory, example_deploy_path, driver, capsys, monkeypatch
):
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    exit_code = main(["deploy", str(valid_inventory), str(example_deploy_path), "deploy"])
    assert exit_code == 0
    assert [call["dry"] for call in driver.calls] == [True]
    out = capsys.readouterr().out
    assert "Aborted: no changes were executed." in out
    assert "--> Starting operation:" not in out
    assert "--> Results:" not in out


def test_default_closed_stdin_declines(
    valid_inventory, example_deploy_path, driver, monkeypatch
):
    def closed_stdin(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed_stdin)
    exit_code = main(["deploy", str(valid_inventory), str(example_deploy_path), "deploy"])
    assert exit_code == 0
    assert [call["dry"] for call in driver.calls] == [True]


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
    tmp_path, example_deploy_path, driver, capsys
):
    exit_code = main(
        ["deploy", str(tmp_path / "missing.json"), str(example_deploy_path), "deploy", "--dry"]
    )
    assert exit_code == 1
    assert driver.calls == []  # never executed
    err = capsys.readouterr().err
    assert "ERROR:" in err and "does not exist" in err


def test_bad_deploy_function_reports_and_exits_one(
    valid_inventory, example_deploy_path, driver, capsys
):
    exit_code = main(
        ["deploy", str(valid_inventory), str(example_deploy_path), "not_a_deploy", "--dry"]
    )
    assert exit_code == 1
    assert driver.calls == []
    err = capsys.readouterr().err
    assert "ERROR:" in err and "no callable named" in err


def test_invalid_inventory_reports_and_exits_one(
    write_inventory, example_deploy_path, driver, capsys
):
    # Valid JSON, invalid schema: fails validation before any execution.
    path = write_inventory({"host": "ubuntu26"})
    exit_code = main(["deploy", str(path), str(example_deploy_path), "deploy", "--dry"])
    assert exit_code == 1
    assert driver.calls == []
    assert "ERROR:" in capsys.readouterr().err


def test_execution_error_reports_and_exits_one(
    valid_inventory, example_deploy_path, monkeypatch, capsys
):
    stub = StubDriver(error=CommandError("ubuntu26", "apt-get update", 100, "E: lock"))
    monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(
        ["deploy", str(valid_inventory), str(example_deploy_path), "deploy", "--yes"]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "ERROR:" in err and "command failed on ubuntu26" in err


@pytest.mark.parametrize("mode", ["run", "waves"])
@pytest.mark.parametrize(
    "error",
    [
        RoleRecursionError("host ubuntu26: role composition recursed"),
        ActionInDeployError("action called inside a deploy"),
        ConnectionTimeoutError([("ubuntu26", 30.0, None)]),
        RoleVarsError("'listen_prot' is not a variable of role 'apache'"),
        ValueError("apache -v output was not a version banner"),
        TypeError("unexpected role argument"),
    ],
)
def test_driver_errors_report_and_exit_one(
    valid_inventory, example_deploy_path, monkeypatch, capsys, error, mode
):
    # Every typed error either driver can raise is printed as one ERROR line
    # on stderr with exit status 1 -- never a traceback. Plain ValueError and
    # TypeError from a role body are handled at the driver boundary.
    argv = ["deploy", str(valid_inventory), str(example_deploy_path), "deploy", "--yes"]
    if mode == "waves":
        stub = StubWavesDriver(error=error)
        monkeypatch.setattr(main_module, "execute_waves", stub)
        argv[0] = "waves"
    else:
        stub = StubDriver(error=error)
        monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(argv)
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "ERROR:" in err and str(error) in err


def test_multiline_driver_error_is_flattened(
    valid_inventory, example_deploy_path, monkeypatch, capsys
):
    stub = StubDriver(error=ValueError("first line\nsecond line"))
    monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(
        ["deploy", str(valid_inventory), str(example_deploy_path), "deploy", "--yes"]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "ERROR:" in err and "first line second line" in err


def test_empty_driver_error_uses_exception_type(
    valid_inventory, example_deploy_path, monkeypatch, capsys
):
    stub = StubDriver(error=ValueError())
    monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(
        ["deploy", str(valid_inventory), str(example_deploy_path), "deploy", "--yes"]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "ERROR:" in err and "ValueError" in err


def test_cli_bug_type_error_still_shows_a_traceback(
    valid_inventory, example_deploy_path, monkeypatch
):
    # The ValueError/TypeError catch is scoped to the driver boundary, so a
    # bug of either type in the CLI's own formatting code is not hidden.
    class BrokenReport:
        def tree(self):
            raise TypeError("bug in formatter")

    async def stub(inventory, deploy, dry=False, *, on_trace=None):
        return BrokenReport(), []

    monkeypatch.setattr(main_module, "execute_waves", stub)
    with pytest.raises(TypeError, match="bug in formatter"):
        main(
            [
                "waves",
                str(valid_inventory),
                str(example_deploy_path),
                "deploy",
                "--yes",
            ]
        )


def test_keyboard_interrupt_exits_one(
    valid_inventory, example_deploy_path, monkeypatch, capsys
):
    stub = StubDriver(error=KeyboardInterrupt())
    monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(
        ["deploy", str(valid_inventory), str(example_deploy_path), "deploy", "--yes"]
    )
    assert exit_code == 1
    assert "Interrupted" in capsys.readouterr().err


def test_inventory_banner_is_not_printed(
    valid_inventory, example_deploy_path, driver, capsys
):
    main(["deploy", str(valid_inventory), str(example_deploy_path), "deploy", "--dry"])
    out = capsys.readouterr().out
    assert "Inventory loaded" not in out
    assert str(valid_inventory) not in out
    assert "ubuntu26" in out


def test_usage_error_propagates_as_system_exit(driver):
    # Missing arguments: argparse exits with status 2 before anything loads.
    with pytest.raises(SystemExit) as excinfo:
        main(["deploy", "inventory.json"])
    assert excinfo.value.code == 2
    assert driver.calls == []


# ---------------------------------------------------------------------------
# waves action: barrier-aware role deploys through run_waves
# ---------------------------------------------------------------------------


def test_waves_dry_runs_one_wave_preview(
    valid_inventory, example_deploy_path, driver, waves_driver, capsys
):
    exit_code = main(
        ["waves", str(valid_inventory), str(example_deploy_path), "deploy", "--dry"]
    )
    assert exit_code == 0
    assert [call["dry"] for call in waves_driver.calls] == [True]
    assert driver.calls == []  # the two-phase driver is never called
    out = capsys.readouterr().out
    assert (
        "--> Preview (wave driver, --dry: resolves fact barriers; stops at the "
        "first barrier it cannot resolve):"
        in out
    )
    assert "unknown until run" in out
    assert "Run log" not in out


def test_waves_dry_passes_inventory_and_deploy(
    valid_inventory, example_deploy_path, waves_driver
):
    main(
        ["waves", str(valid_inventory), str(example_deploy_path), "deploy", "--dry"]
    )
    call = waves_driver.calls[0]
    assert call["inventory"] == [VALID_ENTRY]
    assert callable(call["deploy"])


def test_waves_yes_runs_apply_without_prompt(
    valid_inventory, example_deploy_path, waves_driver, capsys, monkeypatch
):
    def no_prompt(prompt):
        raise AssertionError("prompted even though --yes was given")

    monkeypatch.setattr("builtins.input", no_prompt)
    exit_code = main(
        ["waves", str(valid_inventory), str(example_deploy_path), "deploy", "--yes"]
    )
    assert exit_code == 0
    assert [call["dry"] for call in waves_driver.calls] == [False]
    out = capsys.readouterr().out
    assert "--> Skipping change detection" in out
    assert "--> Wave tree (apply phase):" in out
    assert "--> Results:" in out
    assert "Detected changes" not in out


def test_waves_default_previews_labels_partial_and_runs_apply(
    valid_inventory, example_deploy_path, waves_driver, capsys, monkeypatch
):
    answers = iter(["y"])
    prompts = []

    def fake_input(prompt):
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr("builtins.input", fake_input)
    exit_code = main(["waves", str(valid_inventory), str(example_deploy_path), "deploy"])
    assert exit_code == 0
    assert [call["dry"] for call in waves_driver.calls] == [True, False]
    out = capsys.readouterr().out
    assert (
        "partial preview: resolves fact barriers; stops at the first barrier "
        "it cannot resolve"
    ) in out
    assert "skip this step with -y" in out
    assert "first barrier it cannot resolve" in out
    assert any("Execute?" in prompt for prompt in prompts)
    assert "--> Wave tree (apply phase):" in out
    assert "--> Results:" in out


def test_waves_default_decline_executes_nothing(
    valid_inventory, example_deploy_path, waves_driver, capsys, monkeypatch
):
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    exit_code = main(["waves", str(valid_inventory), str(example_deploy_path), "deploy"])
    assert exit_code == 0
    assert [call["dry"] for call in waves_driver.calls] == [True]
    out = capsys.readouterr().out
    assert "Aborted: no changes were executed." in out
    assert "Wave tree (apply phase)" not in out


def test_waves_default_closed_stdin_declines(
    valid_inventory, example_deploy_path, waves_driver, capsys, monkeypatch
):
    def closed_stdin(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed_stdin)
    exit_code = main(["waves", str(valid_inventory), str(example_deploy_path), "deploy"])
    assert exit_code == 0
    assert [call["dry"] for call in waves_driver.calls] == [True]
    assert "Aborted: no changes were executed." in capsys.readouterr().out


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
        "--> Preview (wave driver, --dry: resolves fact barriers; stops at the "
        "first barrier it cannot resolve):"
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


def test_runner_execute_waves_previews_fact_barriers_when_dry(monkeypatch):
    import asyncio

    from reemote_cli import runner

    calls = []

    async def fake_run_waves(
        inventory, deploy, *, dry=False, preview_fact_barriers=False
    ):
        calls.append(
            {
                "dry": dry,
                "preview_fact_barriers": preview_fact_barriers,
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
        {"dry": True, "preview_fact_barriers": True},
        {"dry": False, "preview_fact_barriers": False},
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


def test_wave_default_previews_labels_partial_and_runs_apply(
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
        "partial preview: resolves fact barriers; stops at the first barrier "
        "it cannot resolve"
    ) in out
    assert "skip this step with -y" in out
    assert "first barrier it cannot resolve" in out
    assert any("Execute?" in prompt for prompt in prompts)
    assert "--> Wave tree (apply phase):" in out
    assert "--> Results:" in out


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
    assert "Aborted: no changes were executed." in out
    assert "Wave tree (apply phase)" not in out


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
# configure(inventory) module hook
# ---------------------------------------------------------------------------


def test_configure_hook_receives_loaded_inventory(
    valid_inventory, tmp_path, driver
):
    deploy_file = tmp_path / "hooked_deploy.py"
    deploy_file.write_text(
        "SEEN = []\n\n\n"
        "def configure(inventory):\n"
        "    SEEN.append(inventory)\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    exit_code = main(["deploy", str(valid_inventory), str(deploy_file), "deploy", "--dry"])
    assert exit_code == 0
    deploy = driver.calls[0]["deploy"]
    assert deploy.__globals__["SEEN"] == [[VALID_ENTRY]]


def test_configure_hook_error_is_reported(
    valid_inventory, tmp_path, driver, capsys
):
    deploy_file = tmp_path / "raising_hook.py"
    deploy_file.write_text(
        "def configure(inventory):\n"
        "    raise ValueError('bad role variable')\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    exit_code = main(["deploy", str(valid_inventory), str(deploy_file), "deploy", "--dry"])
    assert exit_code == 1
    assert driver.calls == []  # never executed
    err = capsys.readouterr().err
    assert "ERROR:" in err and "bad role variable" in err
    assert "configure()" in err and str(deploy_file) in err


def test_waves_deploy_with_configure_hook_and_role_signature(
    valid_inventory, tmp_path, waves_driver
):
    deploy_file = tmp_path / "hooked_role.py"
    deploy_file.write_text(
        "from collections.abc import Generator\n"
        "from reemote import Host, StageItem\n\n"
        "VARS = []\n"
        "OVERRIDES = None\n\n\n"
        "def configure(inventory, overrides):\n"
        "    global OVERRIDES\n"
        "    VARS.append(inventory)\n"
        "    OVERRIDES = overrides\n\n\n"
        "def deploy(host: Host) -> Generator[StageItem]:\n"
        "    yield None\n",
        encoding="utf-8",
    )
    exit_code = main(
        [
            "waves",
            str(valid_inventory),
            str(deploy_file),
            "deploy",
            "--dry",
            "-D",
            "listen_port=8080",
        ]
    )
    assert exit_code == 0
    call = waves_driver.calls[0]
    assert call["inventory"] == [VALID_ENTRY]
    globals_ = call["deploy"].__globals__
    assert globals_["VARS"] == [[VALID_ENTRY]]
    assert globals_["OVERRIDES"] == {"listen_port": "8080"}


def test_define_overrides_reach_resolve_vars_with_last_wins(
    valid_inventory, tmp_path, driver
):
    deploy_file = tmp_path / "override_role.py"
    deploy_file.write_text(
        "from reemote import resolve_vars\n"
        "from reemote.roles import ApacheVars\n\n"
        "VARS = None\n\n\n"
        "def configure(inventory, overrides):\n"
        "    global VARS\n"
        "    VARS = resolve_vars(\n"
        "        ApacheVars, 'apache', inventory, overrides=overrides\n"
        "    )\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    exit_code = main(
        [
            "deploy",
            str(valid_inventory),
            str(deploy_file),
            "deploy",
            "--dry",
            "-D",
            "listen_port=8080",
            "-D",
            "state=restarted",
            "--define",
            "listen_port=9090",
        ]
    )
    assert exit_code == 0
    vars_set = driver.calls[0]["deploy"].__globals__["VARS"]
    # Raw string values are coerced by the role model's pydantic schema, and a
    # repeated -D key is last-wins.
    assert vars_set["ubuntu26"].listen_port == 9090
    assert vars_set["ubuntu26"].state == "restarted"


def test_define_sequence_overrides_reach_configure_hook(
    valid_inventory, tmp_path, waves_driver
):
    deploy_file = tmp_path / "sequence_hook.py"
    deploy_file.write_text(
        "OVERRIDES = None\n\n\n"
        "def configure(inventory, overrides):\n"
        "    global OVERRIDES\n"
        "    OVERRIDES = overrides\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    exit_code = main(
        [
            "waves",
            str(valid_inventory),
            str(deploy_file),
            "deploy",
            "--dry",
            "-D",
            "mods_enabled=rewrite,ssl",
            "-D",
            'ignoreip=("127.0.0.1/8", "::1")',
        ]
    )
    assert exit_code == 0
    overrides = waves_driver.calls[0]["deploy"].__globals__["OVERRIDES"]
    assert overrides == {
        "mods_enabled": ["rewrite", "ssl"],
        "ignoreip": ("127.0.0.1/8", "::1"),
    }


def test_define_sequence_overrides_reach_resolve_vars(
    valid_inventory, tmp_path, driver
):
    deploy_file = tmp_path / "sequence_role.py"
    deploy_file.write_text(
        "from reemote import resolve_vars\n"
        "from reemote.roles import ApacheVars\n\n"
        "VARS = None\n\n\n"
        "def configure(inventory, overrides):\n"
        "    global VARS\n"
        "    VARS = resolve_vars(\n"
        "        ApacheVars, 'apache', inventory, overrides=overrides\n"
        "    )\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    exit_code = main(
        [
            "deploy",
            str(valid_inventory),
            str(deploy_file),
            "deploy",
            "--dry",
            "-D",
            "mods_enabled=rewrite,ssl",
            "-D",
            'mods_disabled=("autoindex", "status")',
            "-D",
            'conf_disabled=["/etc/a.conf", "/etc/b.conf"]',
            "-D",
            "conf_enabled=[]",
        ]
    )
    assert exit_code == 0
    vars_set = driver.calls[0]["deploy"].__globals__["VARS"]
    apache = vars_set["ubuntu26"]
    assert apache.mods_enabled == ("rewrite", "ssl")
    assert apache.mods_disabled == ("autoindex", "status")
    assert apache.conf_disabled == ("/etc/a.conf", "/etc/b.conf")
    assert apache.conf_enabled == ()


def test_define_without_configure_hook_reports_and_exits_one(
    valid_inventory, example_deploy_path, driver, capsys
):
    exit_code = main(
        [
            "deploy",
            str(valid_inventory),
            str(example_deploy_path),
            "deploy",
            "--dry",
            "-D",
            "listen_port=8080",
        ]
    )
    assert exit_code == 1
    assert driver.calls == []  # never executed
    err = capsys.readouterr().err
    assert "ERROR:" in err and "configure(inventory, overrides)" in err


def test_define_with_one_parameter_hook_reports_and_exits_one(
    valid_inventory, tmp_path, driver, capsys
):
    deploy_file = tmp_path / "one_arg_hook.py"
    deploy_file.write_text(
        "def configure(inventory):\n"
        "    pass\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    exit_code = main(
        [
            "deploy",
            str(valid_inventory),
            str(deploy_file),
            "deploy",
            "--dry",
            "-D",
            "listen_port=8080",
        ]
    )
    assert exit_code == 1
    assert driver.calls == []  # never executed
    err = capsys.readouterr().err
    assert "ERROR:" in err and "overrides cannot be passed" in err


def test_malformed_define_is_a_usage_error(driver, capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["deploy", "inventory.json", "deploy.py", "deploy", "-D", "listen_port"])
    assert excinfo.value.code == 2
    assert driver.calls == []
    err = capsys.readouterr().err
    assert "invalid -D/--define value" in err
    assert "expected KEY=VALUE" in err
    assert "use KEY= for an empty value" in err


def test_bad_define_validation_error_is_one_line(
    valid_inventory, tmp_path, driver, capsys
):
    deploy_file = tmp_path / "bad_override_role.py"
    deploy_file.write_text(
        "from reemote.roles import ApacheVars\n\n\n"
        "def configure(inventory, overrides):\n"
        "    ApacheVars.model_validate({'listen_port': overrides['listen_port']})\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    exit_code = main(
        [
            "deploy",
            str(valid_inventory),
            str(deploy_file),
            "deploy",
            "--dry",
            "-D",
            "listen_port=not-a-number",
        ]
    )
    assert exit_code == 1
    assert driver.calls == []  # never executed
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "ERROR:" in err and "error in configure()" in err
    assert "valid integer" in err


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
    valid_inventory, example_deploy_path, driver, waves_driver, fact_driver
):
    main(
        ["deploy", str(valid_inventory), str(example_deploy_path), "deploy", "--dry"]
    )
    main(
        ["waves", str(valid_inventory), str(example_deploy_path), "deploy", "--dry"]
    )
    main(["fact", str(valid_inventory), "cargo.CargoPackages"])
    for trace in (
        driver.calls[0]["on_trace"],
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
    example_deploy_path,
    driver,
    waves_driver,
    fact_driver,
    flags,
    expected,
):
    main(
        [
            "deploy",
            *flags,
            str(valid_inventory),
            str(example_deploy_path),
            "deploy",
            "--dry",
        ]
    )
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
            "waves",
            *flags,
            str(valid_inventory),
            str(example_deploy_path),
            "deploy",
            "--dry",
        ]
    )
    main(["fact", *flags, str(valid_inventory), "cargo.CargoPackages"])
    traces = [
        driver.calls[0]["on_trace"],
        driver.calls[1]["on_trace"],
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
    example_deploy_path,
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
        [
            "deploy",
            str(valid_inventory),
            str(example_deploy_path),
            "deploy",
            "--dry",
        ],
        [
            "waves",
            str(valid_inventory),
            str(example_deploy_path),
            "deploy",
            "--dry",
        ],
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
    example_deploy_path,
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
                "deploy",
                str(valid_inventory),
                str(example_deploy_path),
                "deploy",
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
