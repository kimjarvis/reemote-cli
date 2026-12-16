# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""End-to-end tests for ``reemote_cli.main``.

``reemote_cli.runner.execute`` -- the only seam that would touch the network
-- is stubbed with an in-memory driver, so the ``--dry``, ``--yes``, prompt
and error paths of the CLI run offline. Everything else (argument parsing,
inventory loading, deploy loading) is the real implementation.
"""

from types import SimpleNamespace

import pytest

from reemote import CommandError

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

    async def __call__(self, inventory, deploy, dry=False):
        self.calls.append({"inventory": inventory, "deploy": deploy, "dry": dry})
        if self.error is not None:
            raise self.error
        plans = {"ubuntu26": [PLANNED]}
        report = None if dry else REPORT
        return plans, report, []


@pytest.fixture
def driver(monkeypatch):
    """Install a fresh StubDriver as the CLI's execute seam."""
    stub = StubDriver()
    monkeypatch.setattr(main_module, "execute", stub)
    return stub


# ---------------------------------------------------------------------------
# --dry
# ---------------------------------------------------------------------------


def test_dry_runs_prepare_only(valid_inventory, example_deploy_path, driver, capsys):
    exit_code = main(
        [str(valid_inventory), str(example_deploy_path), "deploy", "--dry"]
    )
    assert exit_code == 0
    assert [call["dry"] for call in driver.calls] == [True]
    out = capsys.readouterr().out
    assert "== Plan (prepare phase, --dry) ==" in out
    assert "ubuntu26" in out
    assert "Run log" not in out


def test_dry_passes_the_inventory_and_deploy(
    valid_inventory, example_deploy_path, driver
):
    main([str(valid_inventory), str(example_deploy_path), "deploy", "--dry"])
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
        [str(valid_inventory), str(example_deploy_path), "deploy", "--yes"]
    )
    assert exit_code == 0
    assert [call["dry"] for call in driver.calls] == [False]
    out = capsys.readouterr().out
    assert "== Run log (apply phase) ==" in out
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
    exit_code = main([str(valid_inventory), str(example_deploy_path), "deploy"])
    assert exit_code == 0
    # Prepare first (dry), then apply.
    assert [call["dry"] for call in driver.calls] == [True, False]
    out = capsys.readouterr().out
    assert "== Detected changes: ==" in out
    # pyinfra's wording, on the prompt line.
    assert any("skip this step with -y" in prompt for prompt in prompts)
    assert "== Run log (apply phase) ==" in out


def test_default_decline_executes_nothing(
    valid_inventory, example_deploy_path, driver, capsys, monkeypatch
):
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    exit_code = main([str(valid_inventory), str(example_deploy_path), "deploy"])
    assert exit_code == 0
    assert [call["dry"] for call in driver.calls] == [True]
    out = capsys.readouterr().out
    assert "Aborted: no changes were executed." in out
    assert "Run log" not in out


def test_default_closed_stdin_declines(
    valid_inventory, example_deploy_path, driver, monkeypatch
):
    def closed_stdin(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed_stdin)
    exit_code = main([str(valid_inventory), str(example_deploy_path), "deploy"])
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
        [str(tmp_path / "missing.json"), str(example_deploy_path), "deploy", "--dry"]
    )
    assert exit_code == 1
    assert driver.calls == []  # never executed
    err = capsys.readouterr().err
    assert "ERROR:" in err and "does not exist" in err


def test_bad_deploy_function_reports_and_exits_one(
    valid_inventory, example_deploy_path, driver, capsys
):
    exit_code = main(
        [str(valid_inventory), str(example_deploy_path), "not_a_deploy", "--dry"]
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
    exit_code = main([str(path), str(example_deploy_path), "deploy", "--dry"])
    assert exit_code == 1
    assert driver.calls == []
    assert "ERROR:" in capsys.readouterr().err


def test_execution_error_reports_and_exits_one(
    valid_inventory, example_deploy_path, monkeypatch, capsys
):
    stub = StubDriver(error=CommandError("ubuntu26", "apt-get update", 100, "E: lock"))
    monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(
        [str(valid_inventory), str(example_deploy_path), "deploy", "--yes"]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "ERROR:" in err and "command failed on ubuntu26" in err


def test_keyboard_interrupt_exits_one(
    valid_inventory, example_deploy_path, monkeypatch, capsys
):
    stub = StubDriver(error=KeyboardInterrupt())
    monkeypatch.setattr(main_module, "execute", stub)
    exit_code = main(
        [str(valid_inventory), str(example_deploy_path), "deploy", "--yes"]
    )
    assert exit_code == 1
    assert "Interrupted" in capsys.readouterr().err


def test_verbosity_is_parsed_but_unused(
    valid_inventory, example_deploy_path, driver
):
    # -v parsing only: the level is carried on the arguments and the run
    # behaves exactly as without it.
    exit_code = main(
        [str(valid_inventory), str(example_deploy_path), "deploy", "-vvv", "--dry"]
    )
    assert exit_code == 0
    assert len(driver.calls) == 1


def test_inventory_hosts_are_listed(
    valid_inventory, example_deploy_path, driver, capsys
):
    main([str(valid_inventory), str(example_deploy_path), "deploy", "--dry"])
    out = capsys.readouterr().out
    assert f"== Inventory loaded from {valid_inventory} ==" in out
    assert "ubuntu26" in out


def test_usage_error_propagates_as_system_exit(driver):
    # Missing arguments: argparse exits with status 2 before anything loads.
    with pytest.raises(SystemExit) as excinfo:
        main(["inventory.json"])
    assert excinfo.value.code == 2
    assert driver.calls == []
