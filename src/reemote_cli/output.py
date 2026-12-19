# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Plain-text pyinfra-style renderers for the ``reemote`` CLI.

The renderers take the reemote driver values the CLI already receives --
``plans`` (``dict[str, list[PlannedOperation]]``), an ``ApplyReport`` (or a
wave report's ``merged()`` ``ApplyReport``) -- and render them as plain text
tables and log lines in the style of the pyinfra CLI, with no colour or ANSI
escapes:

- detected changes: one row per operation with ``Change``, ``No Change`` and
  ``Skipped`` host counts;
- apply run log: ``--> Starting operation: <name>`` followed by aligned
  ``[host]`` outcome lines (and the ``$ command`` lines for changed hosts);
- results summary: ``Operation | Hosts | Success | Error | No Change`` with a
  ``Grand total`` row, plus a ``Skipped`` column only when something was
  skipped;
- verbosity trace lines: ``[host] Loaded fact MODULE.FACT`` at ``-v``,
  ``[host] >>> command`` at ``-vv`` and the command's output lines at
  ``-vvv`` (cumulative, like pyinfra; a failed command always renders its
  command line and output at any verbosity, and output lines are stripped of
  ANSI escapes and trailing whitespace).

Objects are read duck-typed (``request``/``changed``/``reason``/``skipped``
for planned operations; ``host``/``name``/``changed``/``reason``/``skipped``
for log entries) so the offline test stubs and the real reemote dataclasses
both render.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from reemote import command_shell

INDENT = "    "
EMPTY = "-"
_HOST_LIST_LIMIT = 48
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def format_table(
    headers: Sequence[str],
    rows: Iterable[Sequence[str]],
    *,
    indent: str = INDENT,
) -> str:
    """Render ``rows`` as a plain fixed-width table under ``headers``.

    Every column is padded to its widest cell plus four trailing spaces (the
    pyinfra table spacing), and the last column's padding is stripped so lines
    have no trailing whitespace. No colour or ANSI escapes are emitted.
    """
    all_rows = [list(headers)] + [list(row) for row in rows]
    widths = [0] * len(headers)
    for row in all_rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    widths = [width + 4 for width in widths]
    lines = []
    for row in all_rows:
        line = "".join(
            cell.ljust(widths[index]) for index, cell in enumerate(row)
        )
        lines.append(f"{indent}{line.rstrip()}")
    return "\n".join(lines)


def format_detected_changes(plans: Mapping[str, list[Any]]) -> str:
    """Render the prepare-phase ``plans`` as a detected-changes table.

    Operations are grouped across hosts in first-appearance order using the
    request object (equal requests across hosts share a row). Each cell is
    ``-`` when empty, otherwise ``N (host1, host2, ...)``. When the full host
    list would push the cell past 48 characters, whole host names are kept
    from the sorted list and the remainder is represented by ``...`` so the
    cell still fits within 48 characters.
    """
    groups: dict[object, dict[str, Any]] = {}
    for host_name, plan in plans.items():
        for planned in plan:
            request = planned.request
            key = _request_key(request)
            group = groups.get(key)
            if group is None:
                group = {
                    "label": _operation_label(request),
                    "change": [],
                    "no_change": [],
                    "skipped": [],
                }
                groups[key] = group
            if planned.skipped:
                _append_unique(group["skipped"], host_name)
            elif planned.changed:
                _append_unique(group["change"], host_name)
            else:
                _append_unique(group["no_change"], host_name)

    rows = [
        [
            group["label"],
            _host_cell(group["change"]),
            _host_cell(group["no_change"]),
            _host_cell(group["skipped"]),
        ]
        for group in groups.values()
    ]
    return format_table(
        ("Operation", "Change", "No Change", "Skipped"), rows
    )


def format_apply_log(report: Any) -> str:
    """Render an ``ApplyReport`` as pyinfra-style operation/host log lines.

    Consecutive log entries with the same operation name are grouped under
    ``--> Starting operation: <name>``; each host line is padded so outcomes
    align. Changed entries show ``Success (reason)`` followed by their
    ``$ command`` lines, unchanged entries ``No changes (reason)``, and
    guard-skipped entries ``Skipped (reason)``.
    """
    blocks: list[tuple[str, list[Any]]] = []
    for entry in report.log:
        if not blocks or blocks[-1][0] != entry.name:
            blocks.append((entry.name, [entry]))
        else:
            blocks[-1][1].append(entry)

    lines: list[str] = []
    for name, entries in blocks:
        if lines:
            lines.append("")
        lines.append(f"--> Starting operation: {name}")
        width = max(len(entry.host) for entry in entries) + 1
        for entry in entries:
            outcome = _outcome_label(entry)
            padding = " " * (width - len(entry.host))
            lines.append(f"{INDENT}[{entry.host}]{padding}{outcome}")
            if entry.changed and not entry.skipped:
                for command in entry.commands:
                    shell = command_shell(
                        command,
                        entry.sudo,
                        sudo_user=entry.sudo_user,
                        su=entry.su,
                        su_user=entry.su_user,
                        doas=entry.doas,
                        doas_user=entry.doas_user,
                        env=entry.env,
                    )
                    lines.append(f"{INDENT * 2}$ {shell}")
    return "\n".join(lines)


def format_results(report: Any) -> str:
    """Render an ``ApplyReport`` as the pyinfra-style results summary table.

    One row per operation name in first-appearance order with ``Hosts``,
    ``Success``, ``Error`` and ``No Change`` counts, a ``Skipped`` column when
    any entry was guard-skipped, and a ``Grand total`` row. Zero counts render
    as ``-`` to match pyinfra.
    """
    groups: dict[str, dict[str, int]] = {}
    for entry in report.log:
        counts = groups.get(entry.name)
        if counts is None:
            counts = {
                "hosts": 0,
                "success": 0,
                "error": 0,
                "no_change": 0,
                "skipped": 0,
            }
            groups[entry.name] = counts
        counts["hosts"] += 1
        if entry.skipped:
            counts["skipped"] += 1
        elif entry.changed:
            counts["success"] += 1
        else:
            counts["no_change"] += 1

    include_skipped = any(counts["skipped"] for counts in groups.values())
    headers = ["Operation", "Hosts", "Success", "Error", "No Change"]
    if include_skipped:
        headers.append("Skipped")

    totals = {
        key: sum(counts[key] for counts in groups.values())
        for key in ("hosts", "success", "error", "no_change", "skipped")
    }

    rows: list[list[str]] = []
    for name, counts in groups.items():
        row = [
            name,
            _count_cell(counts["hosts"]),
            _count_cell(counts["success"]),
            _count_cell(counts["error"]),
            _count_cell(counts["no_change"]),
        ]
        if include_skipped:
            row.append(_count_cell(counts["skipped"]))
        rows.append(row)

    total_row = [
        "Grand total",
        _count_cell(totals["hosts"]),
        _count_cell(totals["success"]),
        _count_cell(totals["error"]),
        _count_cell(totals["no_change"]),
    ]
    if include_skipped:
        total_row.append(_count_cell(totals["skipped"]))
    rows.append(total_row)

    return format_table(headers, rows)


def format_trace(event: Any, verbosity: int) -> list[str]:
    """Render one reemote trace event for the given verbosity level.

    - ``-v`` (``verbosity >= 1``): one ``[host] Loaded fact MODULE.FACT`` line
      per fact load;
    - ``-vv`` (``verbosity >= 2``): one ``[host] >>> command`` line per command
      executed;
    - ``-vvv`` (``verbosity >= 3``): the command's stdout and stderr lines,
      each prefixed with ``[host]``.

    Levels are cumulative, like pyinfra's ``-v``/``-vv``/``-vvv``. A failed
    command (a non-zero exit status, or no reported exit status with captured
    stderr such as an scp failure) always renders its command line and output,
    matching pyinfra's always-shown failure output. Lines are plain text with
    no colour or ANSI escapes -- remote ANSI escapes are stripped from output
    lines and lines are right-stripped -- and ``event.command`` is already the
    credential-free rendering of an elevated command.
    """
    host = getattr(event, "host", "")
    fact = getattr(event, "fact", None)
    if fact is not None:
        if verbosity < 1:
            return []
        return [f"{INDENT}[{host}] Loaded fact {fact}"]
    command = getattr(event, "command", None)
    if command is None:
        return []
    exit_status = getattr(event, "exit_status", None)
    stderr = getattr(event, "stderr", "") or ""
    failed = (exit_status is not None and exit_status != 0) or (
        exit_status is None and bool(stderr)
    )
    lines: list[str] = []
    if verbosity >= 2 or failed:
        lines.append(f"{INDENT}[{host}] >>> {command}")
    if verbosity >= 3 or failed:
        for stream in (getattr(event, "stdout", "") or "", stderr):
            for line in stream.splitlines():
                text = _ANSI_ESCAPE.sub("", line).rstrip()
                if text:
                    lines.append(f"{INDENT}[{host}] {text}")
                else:
                    lines.append(f"{INDENT}[{host}]")
    return lines


def _request_key(request: Any) -> object:
    """A hashable grouping key for a request, falling back to identity."""
    try:
        hash(request)
    except TypeError:
        return ("__id__", id(request))
    return request


def _operation_label(request: Any) -> str:
    """The display name of a request: its ``name``, else its function name."""
    name = getattr(request, "name", "")
    if name:
        return str(name)
    func = getattr(request, "func", None)
    return getattr(func, "__name__", "operation")


def _append_unique(values: list[str], host: str) -> None:
    if host not in values:
        values.append(host)


def _host_cell(hosts: list[str]) -> str:
    if not hosts:
        return EMPTY
    total = len(hosts)
    ordered = sorted(hosts)
    full = f"{total} ({', '.join(ordered)})"
    if len(full) <= _HOST_LIST_LIMIT:
        return full
    shown: list[str] = []
    for host in ordered:
        candidate = ", ".join([*shown, host])
        if len(f"{total} ({candidate}, ...)") > _HOST_LIST_LIMIT:
            break
        shown.append(host)
    if shown:
        return f"{total} ({', '.join(shown)}, ...)"
    return f"{total} (...)"


def _count_cell(value: int) -> str:
    return str(value) if value else EMPTY


def _outcome_label(entry: Any) -> str:
    reason = getattr(entry, "reason", "")
    if entry.skipped:
        label = "Skipped"
    elif entry.changed:
        label = "Success"
    else:
        label = "No changes"
    return f"{label} ({reason})" if reason else label
