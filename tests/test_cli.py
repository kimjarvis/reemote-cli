# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.cli``: argument parsing and validation.

Covers the three required values (both INVENTORY spellings, DEPLOY_FILE,
DEPLOY_FUNCTION), the pyinfra-identical repeatable ``-v`` flag, ``--yes``,
``--dry``, and the standard ``--help`` / ``--version`` plumbing.
"""

import pytest

from reemote_cli import __version__
from reemote_cli.cli import build_parser, parse_args


def test_all_positional_arguments():
    args = parse_args(["inventory.json", "deploy.py", "deploy"])
    assert args.inventory == "inventory.json"
    assert args.inventory_flag is None
    assert args.deploy_file == "deploy.py"
    assert args.deploy_function == "deploy"


def test_defaults_are_off():
    args = parse_args(["inventory.json", "deploy.py", "deploy"])
    assert args.verbosity == 0
    assert args.yes is False
    assert args.dry is False


def test_inventory_flag_spelling():
    # With --inventory naming the inventory, the positionals are DEPLOY_FILE
    # and DEPLOY_FUNCTION.
    args = parse_args(["--inventory", "inventory.json", "deploy.py", "deploy"])
    assert args.inventory == "inventory.json"
    assert args.deploy_file == "deploy.py"
    assert args.deploy_function == "deploy"


def test_short_inventory_flag_spelling():
    args = parse_args(["-i", "inventory.json", "deploy.py", "deploy"])
    assert args.inventory == "inventory.json"
    assert args.deploy_file == "deploy.py"
    assert args.deploy_function == "deploy"


def test_inventory_given_twice_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["inventory.json", "--inventory", "other.json", "d.py", "deploy"])
    assert excinfo.value.code == 2
    assert "twice" in capsys.readouterr().err


def test_missing_deploy_function_with_flag_is_a_usage_error(capsys):
    # One positional with --inventory: it is DEPLOY_FILE, and DEPLOY_FUNCTION
    # is missing.
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["--inventory", "inventory.json", "deploy.py"])
    assert excinfo.value.code == 2
    assert "DEPLOY_FUNCTION" in capsys.readouterr().err


def test_missing_arguments_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["inventory.json"])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "DEPLOY_FILE" in err and "DEPLOY_FUNCTION" in err


def test_no_arguments_at_all_is_a_usage_error():
    with pytest.raises(SystemExit) as excinfo:
        parse_args([])
    assert excinfo.value.code == 2


@pytest.mark.parametrize("argv, level", [
    (["inventory.json", "deploy.py", "deploy", "-v"], 1),
    (["inventory.json", "deploy.py", "deploy", "-vv"], 2),
    (["inventory.json", "deploy.py", "deploy", "-vvv"], 3),
    (["inventory.json", "deploy.py", "deploy", "-vvvvvv"], 6),
    (["inventory.json", "deploy.py", "deploy", "-v", "-v", "-v"], 3),
    (["inventory.json", "-v", "deploy.py", "deploy"], 1),  # interleaved
])
def test_verbosity_counts_occurrences(argv, level):
    args = parse_args(argv)
    assert args.verbosity == level


def test_yes_long_flag():
    args = parse_args(["--yes", "inventory.json", "deploy.py", "deploy"])
    assert args.yes is True


def test_yes_short_flag():
    args = parse_args(["-y", "inventory.json", "deploy.py", "deploy"])
    assert args.yes is True


def test_dry_flag():
    args = parse_args(["--dry", "inventory.json", "deploy.py", "deploy"])
    assert args.dry is True


def test_dry_and_yes_can_combine():
    args = parse_args(["--dry", "--yes", "inventory.json", "deploy.py", "deploy"])
    assert args.dry is True and args.yes is True


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["--version"])
    assert excinfo.value.code == 0
    assert f"reemote: v{__version__}" in capsys.readouterr().out


def test_help_flag_shows_usage(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "INVENTORY" in out
    assert "DEPLOY_FILE" in out
    assert "DEPLOY_FUNCTION" in out
    assert "--dry" in out and "--yes" in out


def test_unknown_option_is_a_usage_error():
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["--not-a-flag", "inventory.json", "deploy.py", "deploy"])
    assert excinfo.value.code == 2


def test_build_parser_names_the_program_reemote():
    assert build_parser().prog == "reemote"
