# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.output``: plain-text pyinfra-style renderers.

The renderers are exercised against reemote's real request/report dataclasses
(``OperationRequest``, ``PlannedOperation``, ``LogEntry``, ``ApplyReport``)
and a tiny command descriptor, entirely offline.
"""

import pytest

from reemote import (
    ApplyReport,
    CommandTrace,
    FactTrace,
    LogEntry,
    OperationRequest,
    PlannedOperation,
    format_results,
    format_table,
)

from reemote_cli.output import (
    format_apply_log,
    format_detected_changes,
    format_trace,
)


class _Command:
    """Minimal descriptor satisfying ``command_shell``'s ``.shell()`` seam."""

    def __init__(self, text: str):
        self.text = text

    def shell(self) -> str:
        return self.text


async def sample_operation(ctx, packages=None):
    if False:
        yield None


def _request(**kwargs) -> OperationRequest:
    return OperationRequest(
        func=sample_operation, kwargs=kwargs, name="cargo.packages"
    )


def _assert_plain(text: str) -> None:
    assert "\x1b" not in text
    for line in text.splitlines():
        assert line == line.rstrip()


# ---------------------------------------------------------------------------
# format_table
# ---------------------------------------------------------------------------


def test_format_table_aligns_columns_in_plain_text():
    table = format_table(["A", "B"], [["x", "y"], ["long", "cell"]])
    assert table == (
        "    A       B\n"
        "    x       y\n"
        "    long    cell"
    )
    _assert_plain(table)


def test_format_table_strips_trailing_padding():
    table = format_table(["Operation", "Change"], [["short", "-"]])
    assert table == (
        "    Operation    Change\n"
        "    short        -"
    )
    _assert_plain(table)


# ---------------------------------------------------------------------------
# format_detected_changes
# ---------------------------------------------------------------------------


def test_format_detected_changes_groups_hosts_by_request():
    request = _request(packages="ripgrep")
    plans = {
        "beta": [
            PlannedOperation(
                request=request,
                changed=False,
                reason="already installed",
                commands=(),
            )
        ],
        "alpha": [
            PlannedOperation(
                request=request,
                changed=True,
                reason="1 package(s) to install",
                commands=(),
            )
        ],
        "gamma": [
            PlannedOperation(
                request=request,
                changed=False,
                reason="guard failed",
                commands=(),
                skipped=True,
            )
        ],
    }
    out = format_detected_changes(plans)
    lines = out.splitlines()
    assert lines[0].split() == [
        "Operation",
        "Change",
        "No",
        "Change",
        "Skipped",
    ]
    assert len(lines) == 2
    assert lines[1].startswith("    cargo.packages")
    assert "1 (alpha)" in lines[1]
    assert "1 (beta)" in lines[1]
    assert "1 (gamma)" in lines[1]
    assert "ripgrep" not in out  # -D parameter values are never echoed
    _assert_plain(out)


def test_format_detected_changes_lists_separate_operation_rows():
    first = _request(packages="ripgrep")
    second = OperationRequest(
        func=sample_operation, kwargs={}, name="apt.update"
    )
    plans = {
        "alpha": [
            PlannedOperation(
                request=first, changed=True, reason="x", commands=()
            ),
            PlannedOperation(
                request=second, changed=False, reason="y", commands=()
            ),
        ]
    }
    out = format_detected_changes(plans)
    lines = out.splitlines()
    assert len(lines) == 3
    assert lines[1].split() == ["cargo.packages", "1", "(alpha)", "-", "-"]
    assert lines[2].split() == ["apt.update", "-", "1", "(alpha)", "-"]
    _assert_plain(out)


def test_format_detected_changes_truncates_long_host_lists():
    request = _request()
    plans = {
        f"host-number-{index:02d}": [
            PlannedOperation(
                request=request, changed=True, reason="x", commands=()
            )
        ]
        for index in range(6)
    }
    out = format_detected_changes(plans)
    cell = "6 (host-number-00, host-number-01, ...)"
    assert len(cell) <= 48
    assert cell in out
    assert "host-number..." not in out
    _assert_plain(out)


def test_format_detected_changes_keeps_whole_host_names_only():
    request = _request()
    hosts = [f"host-name-{index:02d}" for index in range(5)]
    plans = {
        host: [
            PlannedOperation(
                request=request, changed=True, reason="x", commands=()
            )
        ]
        for host in hosts
    }
    out = format_detected_changes(plans)
    line = out.splitlines()[1]
    index = line.index("5 (")
    cell = line[index : line.index(")", index) + 1]
    assert len(cell) <= 48
    assert cell.endswith(", ...)")
    listed = cell[3:-6].split(", ")
    assert listed == hosts[: len(listed)]
    assert len(listed) < len(hosts)
    assert all(host in hosts for host in listed)


def test_format_detected_changes_drops_host_name_larger_than_cell():
    request = _request()
    plans = {
        "x" * 50: [
            PlannedOperation(
                request=request, changed=True, reason="x", commands=()
            )
        ]
    }
    out = format_detected_changes(plans)
    assert "1 (...)" in out
    assert "x" not in out


def test_format_detected_changes_handles_unhashable_request():
    request = {"not": "hashable"}
    plans = {
        "alpha": [
            PlannedOperation(
                request=request, changed=True, reason="x", commands=()
            )
        ]
    }
    out = format_detected_changes(plans)
    assert "1 (alpha)" in out
    _assert_plain(out)


# ---------------------------------------------------------------------------
# format_apply_log
# ---------------------------------------------------------------------------


def test_format_apply_log_groups_hosts_and_hides_commands_by_default():
    report = ApplyReport(
        log=[
            LogEntry(
                host="web1",
                name="Install packages",
                changed=True,
                reason="not installed",
                commands=(_Command("apt-get install -y ripgrep"),),
                sudo=True,
            ),
            LogEntry(
                host="dbserver1",
                name="Install packages",
                changed=False,
                reason="already installed",
            ),
            LogEntry(
                host="web1",
                name="Enable service",
                changed=False,
                reason="already enabled",
            ),
        ]
    )
    out = format_apply_log(report)
    assert out == (
        "--> Starting operation: Install packages\n"
        "    [web1]      Success (not installed)\n"
        "    [dbserver1] No changes (already installed)\n"
        "\n"
        "--> Starting operation: Enable service\n"
        "    [web1] No changes (already enabled)"
    )
    assert "$" not in out
    _assert_plain(out)

    with_commands = format_apply_log(report, show_commands=True)
    assert with_commands == (
        "--> Starting operation: Install packages\n"
        "    [web1]      Success (not installed)\n"
        "        $ sudo apt-get install -y ripgrep\n"
        "    [dbserver1] No changes (already installed)\n"
        "\n"
        "--> Starting operation: Enable service\n"
        "    [web1] No changes (already enabled)"
    )


def test_format_apply_log_skipped_entry_has_no_commands():
    report = ApplyReport(
        log=[
            LogEntry(
                host="web1",
                name="Install packages",
                changed=False,
                reason="guard failed",
                commands=(_Command("apt-get install -y ripgrep"),),
                skipped=True,
            )
        ]
    )
    out = format_apply_log(report, show_commands=True)
    assert out == (
        "--> Starting operation: Install packages\n"
        "    [web1] Skipped (guard failed)"
    )
    assert "$" not in out
    _assert_plain(out)


# ---------------------------------------------------------------------------
# format_results
# ---------------------------------------------------------------------------


def test_format_results_summary_with_skipped_column():
    report = ApplyReport(
        log=[
            LogEntry(host="a", name="cargo.packages", changed=True, reason=""),
            LogEntry(host="b", name="cargo.packages", changed=False, reason=""),
            LogEntry(host="a", name="apt.update", changed=False, reason=""),
            LogEntry(
                host="b",
                name="apt.update",
                changed=False,
                reason="guard",
                skipped=True,
            ),
        ]
    )
    out = format_results(report)
    lines = out.splitlines()
    assert lines[0].split() == [
        "Operation",
        "Hosts",
        "Success",
        "No",
        "Change",
        "Skipped",
    ]
    assert lines[1].split() == ["cargo.packages", "2", "1", "1", "-"]
    assert lines[2].split() == ["apt.update", "2", "-", "1", "1"]
    assert lines[3].split() == ["Grand", "total", "4", "1", "2", "1"]
    assert "Error" not in out
    _assert_plain(out)


def test_format_results_omits_skipped_column_when_none_skipped():
    report = ApplyReport(
        log=[
            LogEntry(host="a", name="cargo.packages", changed=True, reason=""),
            LogEntry(host="b", name="cargo.packages", changed=False, reason=""),
        ]
    )
    out = format_results(report)
    lines = out.splitlines()
    assert lines[0].split() == [
        "Operation",
        "Hosts",
        "Success",
        "No",
        "Change",
    ]
    assert lines[1].split() == ["cargo.packages", "2", "1", "1"]
    assert lines[2].split() == ["Grand", "total", "2", "1", "1"]
    assert "Skipped" not in out
    _assert_plain(out)


def test_format_results_returns_empty_string_for_empty_report():
    assert format_results(ApplyReport()) == ""


# ---------------------------------------------------------------------------
# format_trace
# ---------------------------------------------------------------------------


FACT_EVENT = FactTrace(host="web1", fact="cargo.CargoPackages")
COMMAND_EVENT = CommandTrace(
    host="web1",
    command="apt-get update",
    exit_status=0,
    stdout="Hit:1 http://example.test\n",
    stderr="",
)


def test_format_trace_prints_nothing_below_command_verbosity():
    assert format_trace(FACT_EVENT, 0) == []
    assert format_trace(COMMAND_EVENT, 0) == []
    assert format_trace(COMMAND_EVENT, 1) == []


def test_format_trace_shows_fact_load_at_v_and_above():
    expected = ["    [web1] Loaded fact cargo.CargoPackages"]
    assert format_trace(FACT_EVENT, 1) == expected
    assert format_trace(FACT_EVENT, 2) == expected
    assert format_trace(FACT_EVENT, 3) == expected


def test_format_trace_shows_command_input_at_vv():
    assert format_trace(COMMAND_EVENT, 2) == [
        "    [web1] >>> apt-get update"
    ]


def test_format_trace_shows_stdout_then_stderr_at_vvv():
    event = CommandTrace(
        host="web1",
        command="apt-get update",
        exit_status=100,
        stdout="line1\nline2\n",
        stderr="E: lock\n",
    )
    assert format_trace(event, 3) == [
        "    [web1] >>> apt-get update",
        "    [web1] line1",
        "    [web1] line2",
        "    [web1] E: lock",
    ]


def test_format_trace_omits_output_when_streams_are_empty():
    event = CommandTrace(
        host="web1",
        command="true",
        exit_status=0,
        stdout="",
        stderr="",
    )
    assert format_trace(event, 3) == ["    [web1] >>> true"]


def test_format_trace_is_plain_text_without_ansi():
    out = "\n".join(format_trace(COMMAND_EVENT, 3))
    _assert_plain(out)


@pytest.mark.parametrize("verbosity", [0, 1, 2, 3])
def test_format_trace_always_shows_failed_command_and_output(verbosity):
    event = CommandTrace(
        host="web1",
        command="apt-get install ripgrep",
        exit_status=100,
        stdout="Reading package lists...\n",
        stderr="E: Unable to locate package ripgrep\n",
    )
    assert format_trace(event, verbosity) == [
        "    [web1] >>> apt-get install ripgrep",
        "    [web1] Reading package lists...",
        "    [web1] E: Unable to locate package ripgrep",
    ]


def test_format_trace_treats_missing_exit_status_with_stderr_as_failure():
    event = CommandTrace(
        host="web1",
        command="scp /tmp/a web1:/tmp/a",
        exit_status=None,
        stdout="",
        stderr="Permission denied\n",
    )
    assert format_trace(event, 0) == [
        "    [web1] >>> scp /tmp/a web1:/tmp/a",
        "    [web1] Permission denied",
    ]


def test_format_trace_does_not_treat_missing_exit_status_without_stderr_as_failure():
    event = CommandTrace(
        host="web1", command="true", exit_status=None, stdout="", stderr=""
    )
    assert format_trace(event, 0) == []
    assert format_trace(event, 2) == ["    [web1] >>> true"]


def test_format_trace_strips_ansi_and_trims_blank_lines():
    event = CommandTrace(
        host="web1",
        command="systemctl status demo",
        exit_status=3,
        stdout="\x1b[32mactive\x1b[0m   \n\n   \n",
        stderr="\x1b[31mfailed\x1b[0m\t\n",
    )
    lines = format_trace(event, 3)
    assert lines == [
        "    [web1] >>> systemctl status demo",
        "    [web1] active",
        "    [web1]",
        "    [web1]",
        "    [web1] failed",
    ]
    _assert_plain("\n".join(lines))
