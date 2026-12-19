# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.cli``: argument parsing and validation.

Covers the ``reemote ACTION INVENTORY DEPLOY_FILE DEPLOY_FUNCTION`` form for
the ``deploy`` and ``waves`` action keywords, the ``reemote wave INVENTORY
MODULE.WAVE`` form for the ``wave`` action, the ``reemote fact INVENTORY
MODULE.FACT`` form for the ``fact`` action, the ``reemote operation INVENTORY
MODULE.OPERATION`` form for the ``operation`` action, ``--yes``, ``--dry``, the
``-D``/``--define`` overrides and fact/operation parameters, rejection of the
dropped ``--inventory`` and ``--waves`` spellings, and the standard ``--help``
/ ``--version`` plumbing.
"""

import pytest

from reemote_cli import __version__
from reemote_cli.cli import build_parser, parse_args


def test_all_positional_arguments():
    args = parse_args(["deploy", "inventory.json", "deploy.py", "deploy"])
    assert args.action == "deploy"
    assert args.inventory == "inventory.json"
    assert args.deploy_file == "deploy.py"
    assert args.deploy_function == "deploy"


def test_waves_action():
    args = parse_args(["waves", "inventory.json", "deploy.py", "deploy"])
    assert args.action == "waves"
    assert args.inventory == "inventory.json"
    assert args.deploy_file == "deploy.py"
    assert args.deploy_function == "deploy"


def test_fact_action_takes_third_positional_as_fact_name():
    args = parse_args(["fact", "inventory.json", "cargo.CargoPackages"])
    assert args.action == "fact"
    assert args.inventory == "inventory.json"
    assert args.fact_name == "cargo.CargoPackages"
    assert args.deploy_file is None
    assert args.deploy_function is None
    assert args.overrides == {}
    assert args.dry is False and args.yes is False


def test_fact_action_with_define():
    args = parse_args(
        [
            "fact",
            "inventory.json",
            "cargo.CargoAvailableVersion",
            "-D",
            "package=ripgrep",
        ]
    )
    assert args.fact_name == "cargo.CargoAvailableVersion"
    assert args.overrides == {"package": "ripgrep"}


def test_fact_define_is_repeatable_between_positionals():
    args = parse_args(
        [
            "fact",
            "-D",
            "package=ripgrep",
            "inventory.json",
            "cargo.CargoAvailableVersion",
            "--define",
            "package=fd-find",
        ]
    )
    assert args.inventory == "inventory.json"
    assert args.fact_name == "cargo.CargoAvailableVersion"
    assert args.overrides == {"package": "fd-find"}
    assert args.override_items == [
        ("package", "ripgrep"),
        ("package", "fd-find"),
    ]


def test_fact_preserves_repeated_override_items_for_list_parameters():
    args = parse_args(
        [
            "fact",
            "inventory.json",
            "sysctl.Sysctl",
            "-D",
            "keys=a,b",
            "-D",
            "keys=c",
        ]
    )
    assert args.overrides == {"keys": "c"}
    assert args.override_items == [("keys", "a,b"), ("keys", "c")]


def test_fact_missing_name_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["fact", "inventory.json"])
    assert excinfo.value.code == 2
    assert "FACT_NAME" in capsys.readouterr().err


def test_fact_extra_positional_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["fact", "inventory.json", "cargo.CargoPackages", "extra"])
    assert excinfo.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["--dry", "--yes", "-y"])
def test_fact_rejects_deploy_only_flags(capsys, flag):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["fact", "inventory.json", "cargo.CargoPackages", flag])
    assert excinfo.value.code == 2
    assert "not supported by the 'fact' action" in capsys.readouterr().err


def test_operation_action_takes_third_positional_as_operation_name():
    args = parse_args(["operation", "inventory.json", "cargo.Packages"])
    assert args.action == "operation"
    assert args.inventory == "inventory.json"
    assert args.operation_name == "cargo.Packages"
    assert args.fact_name is None
    assert args.deploy_file is None
    assert args.deploy_function is None
    assert args.overrides == {}
    assert args.override_items == []
    assert args.dry is False and args.yes is False


def test_operation_action_with_define_keeps_raw_values():
    args = parse_args(
        [
            "operation",
            "inventory.json",
            "cargo.Packages",
            "-D",
            "packages=ripgrep",
            "-D",
            "present=true",
        ]
    )
    assert args.operation_name == "cargo.Packages"
    assert args.overrides == {"packages": "ripgrep", "present": "true"}
    assert args.override_items == [
        ("packages", "ripgrep"),
        ("present", "true"),
    ]


def test_operation_preserves_repeated_override_items_for_sequence_parameters():
    args = parse_args(
        [
            "operation",
            "inventory.json",
            "cargo.Packages",
            "-D",
            "packages=ripgrep,fd-find",
            "-D",
            "packages=bat",
        ]
    )
    assert args.overrides == {"packages": "bat"}
    assert args.override_items == [
        ("packages", "ripgrep,fd-find"),
        ("packages", "bat"),
    ]


def test_operation_define_sequence_spelling_stays_raw_for_validation():
    args = parse_args(
        [
            "operation",
            "inventory.json",
            "cargo.Packages",
            "-D",
            'packages=["ripgrep", "fd-find"]',
        ]
    )
    assert args.overrides == {"packages": '["ripgrep", "fd-find"]'}
    assert args.override_items == [
        ("packages", '["ripgrep", "fd-find"]')
    ]


def test_operation_missing_name_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["operation", "inventory.json"])
    assert excinfo.value.code == 2
    assert "OPERATION_NAME" in capsys.readouterr().err


def test_operation_extra_positional_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["operation", "inventory.json", "cargo.Packages", "extra"])
    assert excinfo.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["--dry", "--yes", "-y"])
def test_operation_accepts_deploy_flags(flag):
    args = parse_args(["operation", "inventory.json", "cargo.Packages", flag])
    if flag == "--dry":
        assert args.dry is True and args.yes is False
    else:
        assert args.yes is True and args.dry is False


def test_operation_define_between_positionals():
    args = parse_args(
        [
            "operation",
            "-D",
            "packages=ripgrep",
            "inventory.json",
            "cargo.Packages",
            "--define",
            "present=true",
        ]
    )
    assert args.operation_name == "cargo.Packages"
    assert args.overrides == {"packages": "ripgrep", "present": "true"}


def test_wave_action_takes_third_positional_as_wave_name():
    args = parse_args(["wave", "inventory.json", "cargo.provision"])
    assert args.action == "wave"
    assert args.inventory == "inventory.json"
    assert args.wave_name == "cargo.provision"
    assert args.fact_name is None
    assert args.operation_name is None
    assert args.deploy_file is None
    assert args.deploy_function is None
    assert args.overrides == {}
    assert args.override_items == []
    assert args.dry is False and args.yes is False


def test_wave_action_with_define_keeps_raw_scalar_values():
    args = parse_args(
        [
            "wave",
            "inventory.json",
            "cargo.provision",
            "-D",
            "present=True",
        ]
    )
    assert args.wave_name == "cargo.provision"
    assert args.overrides == {"present": "True"}
    assert args.override_items == [("present", "True")]


def test_wave_define_sequence_spellings_decode_like_deploy_and_waves():
    args = parse_args(
        [
            "wave",
            "inventory.json",
            "cargo.provision",
            "-D",
            "tags=rewrite,ssl",
            "-D",
            'ignoreip=("127.0.0.1/8", "::1")',
        ]
    )
    assert args.overrides == {
        "tags": ["rewrite", "ssl"],
        "ignoreip": ("127.0.0.1/8", "::1"),
    }


def test_wave_define_between_positionals_is_last_wins():
    args = parse_args(
        [
            "wave",
            "-D",
            "present=False",
            "inventory.json",
            "cargo.provision",
            "--define",
            "present=True",
        ]
    )
    assert args.wave_name == "cargo.provision"
    assert args.overrides == {"present": "True"}
    assert args.override_items == [("present", "False"), ("present", "True")]


def test_wave_missing_name_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["wave", "inventory.json"])
    assert excinfo.value.code == 2
    assert "WAVE_NAME" in capsys.readouterr().err


def test_wave_extra_positional_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["wave", "inventory.json", "cargo.provision", "extra"])
    assert excinfo.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["--dry", "--yes", "-y"])
def test_wave_accepts_deploy_flags(flag):
    args = parse_args(["wave", "inventory.json", "cargo.provision", flag])
    if flag == "--dry":
        assert args.dry is True and args.yes is False
    else:
        assert args.yes is True and args.dry is False


def test_defaults_are_off():
    args = parse_args(["deploy", "inventory.json", "deploy.py", "deploy"])
    assert args.yes is False
    assert args.dry is False
    assert args.verbosity == 0
    assert args.overrides == {}
    assert args.override_items == []


def test_unknown_action_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["run", "inventory.json", "deploy.py", "deploy"])
    assert excinfo.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_legacy_argument_order_is_a_usage_error(capsys):
    # The old form without an ACTION keyword is refused: the first positional
    # is now the action keyword.
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["inventory.json", "deploy.py", "deploy"])
    assert excinfo.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_legacy_inventory_flag_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["deploy", "--inventory", "inventory.json", "deploy.py", "deploy"])
    assert excinfo.value.code == 2


def test_legacy_short_inventory_flag_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["deploy", "-i", "inventory.json", "deploy.py", "deploy"])
    assert excinfo.value.code == 2


def test_legacy_waves_flag_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["deploy", "inventory.json", "deploy.py", "deploy", "--waves"])
    assert excinfo.value.code == 2


def test_missing_deploy_function_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["deploy", "inventory.json", "deploy.py"])
    assert excinfo.value.code == 2
    assert "DEPLOY_FUNCTION" in capsys.readouterr().err


def test_missing_arguments_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["deploy", "inventory.json"])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "DEPLOY_FILE" in err and "DEPLOY_FUNCTION" in err


def test_no_arguments_at_all_is_a_usage_error():
    with pytest.raises(SystemExit) as excinfo:
        parse_args([])
    assert excinfo.value.code == 2


def test_yes_long_flag():
    args = parse_args(["deploy", "--yes", "inventory.json", "deploy.py", "deploy"])
    assert args.yes is True


def test_yes_short_flag():
    args = parse_args(["deploy", "-y", "inventory.json", "deploy.py", "deploy"])
    assert args.yes is True


def test_dry_flag():
    args = parse_args(["deploy", "--dry", "inventory.json", "deploy.py", "deploy"])
    assert args.dry is True


def test_dry_and_yes_can_combine():
    args = parse_args(
        ["deploy", "--dry", "--yes", "inventory.json", "deploy.py", "deploy"]
    )
    assert args.dry is True and args.yes is True


def test_waves_action_combines_with_dry():
    args = parse_args(["waves", "--dry", "inventory.json", "deploy.py", "deploy"])
    assert args.action == "waves" and args.dry is True
    assert args.yes is False


def test_waves_action_combines_with_yes():
    args = parse_args(["waves", "inventory.json", "deploy.py", "deploy", "--yes"])
    assert args.action == "waves" and args.yes is True


def test_define_short_flag():
    args = parse_args(
        ["deploy", "inventory.json", "deploy.py", "deploy", "-D", "listen_port=8080"]
    )
    assert args.overrides == {"listen_port": "8080"}


def test_define_long_flag():
    args = parse_args(
        [
            "--define",
            "api_key=secretkey",
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
        ]
    )
    assert args.overrides == {"api_key": "secretkey"}


def test_define_attached_short_flag():
    args = parse_args(
        ["deploy", "inventory.json", "deploy.py", "deploy", "-Dlisten_port=8080"]
    )
    assert args.overrides == {"listen_port": "8080"}


def test_define_is_repeatable_and_last_wins():
    args = parse_args(
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "-D",
            "listen_port=8080",
            "-D",
            "api_key=one",
            "--define",
            "listen_port=9090",
        ]
    )
    assert args.overrides == {"listen_port": "9090", "api_key": "one"}
    assert list(args.overrides) == ["listen_port", "api_key"]


def test_define_splits_on_first_equals_only():
    args = parse_args(
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "-D",
            "url=https://example.test/?a=b=c",
        ]
    )
    assert args.overrides == {"url": "https://example.test/?a=b=c"}


def test_define_empty_value_is_the_empty_string():
    args = parse_args(
        ["deploy", "inventory.json", "deploy.py", "deploy", "-D", "api_key="]
    )
    assert args.overrides == {"api_key": ""}


def test_define_without_equals_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(
            ["deploy", "inventory.json", "deploy.py", "deploy", "-D", "secretvalue"]
        )
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "invalid -D/--define value" in err
    assert "expected KEY=VALUE" in err
    assert "use KEY= for an empty value" in err
    # The malformed value may be a secret; it must not be echoed.
    assert "secretvalue" not in err


def test_define_with_empty_key_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(
            ["deploy", "inventory.json", "deploy.py", "deploy", "-D", "=secret"]
        )
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "KEY must not be empty" in err
    assert "secret" not in err


@pytest.mark.parametrize(
    "argv",
    [
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "--",
            "-D",
            "api_key=secret",
        ],
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "--",
            "-Dapi_key=secret",
        ],
        ["deploy", "inventory.json", "deploy.py", "deploy", "-d", "api_key=secret"],
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "--",
            "-D",
            "api_key=my secret",
        ],
    ],
)
def test_unrecognized_argument_errors_redact_define_values(capsys, argv):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(argv)
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "<redacted>" in err
    assert "secret" not in err


def test_unrecognized_argument_redacts_value_but_keeps_flag_name(capsys):
    with pytest.raises(SystemExit):
        parse_args(
            ["deploy", "inventory.json", "deploy.py", "deploy", "--unknown=secret"]
        )
    err = capsys.readouterr().err
    assert "--unknown=<redacted>" in err
    assert "secret" not in err


@pytest.mark.parametrize(
    "flag",
    [
        "--dry=api_key=secret",
        "--yes=api_key=secret",
        "--version=api_key=secret",
        "--dry=api_key=my secret",
        "--dry=mysecret",
        "--dry=ambiguous option: mysecret could match bar",
    ],
)
def test_ignored_explicit_argument_redacts_value(capsys, flag):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["deploy", "inventory.json", "deploy.py", "deploy", flag])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "ignored explicit argument" in err
    assert "<redacted>" in err
    assert "secret" not in err
    assert "ambiguous option" not in err


@pytest.mark.parametrize(
    "flag",
    [
        "--d=api_key=secret",
        "--d=api_key=my secret",
    ],
)
def test_ambiguous_option_redacts_assignment_value(capsys, flag):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["deploy", "inventory.json", "deploy.py", "deploy", flag])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "ambiguous option" in err
    assert "--d=<redacted>" in err
    assert "secret" not in err


def test_ambiguous_option_redacts_value_containing_match_delimiter(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(
            [
                "deploy",
                "inventory.json",
                "deploy.py",
                "deploy",
                "--d=foo could match bar",
            ]
        )
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "ambiguous option" in err
    assert "--d=<redacted>" in err
    assert "bar" not in err
    assert err.count("could match") == 1
    assert "could match --dry, --define" in err


def test_ambiguous_option_redacts_value_containing_ignored_marker(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(
            [
                "deploy",
                "inventory.json",
                "deploy.py",
                "deploy",
                "--d=secret ignored explicit argument =leak",
            ]
        )
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "ambiguous option" in err
    assert "--d=<redacted>" in err
    assert "secret" not in err
    assert "leak" not in err
    assert err.count("could match") == 1
    assert "could match --dry, --define" in err


def test_define_works_with_waves_action():
    args = parse_args(
        [
            "waves",
            "inventory.json",
            "-D",
            "listen_port=8080",
            "deploy.py",
            "deploy",
        ]
    )
    assert args.action == "waves"
    assert args.inventory == "inventory.json"
    assert args.deploy_file == "deploy.py"
    assert args.deploy_function == "deploy"
    assert args.overrides == {"listen_port": "8080"}


def test_define_between_positionals():
    args = parse_args(
        ["deploy", "inventory.json", "-D", "listen_port=8080", "deploy.py", "deploy"]
    )
    assert args.action == "deploy"
    assert args.inventory == "inventory.json"
    assert args.deploy_file == "deploy.py"
    assert args.deploy_function == "deploy"
    assert args.overrides == {"listen_port": "8080"}


def test_define_comma_value_is_a_list_for_deploy_and_waves():
    for action in ("deploy", "waves"):
        args = parse_args(
            [
                action,
                "inventory.json",
                "deploy.py",
                "deploy",
                "-D",
                "mods_enabled=rewrite,ssl",
            ]
        )
        assert args.overrides == {"mods_enabled": ["rewrite", "ssl"]}


def test_define_comma_list_honors_escaped_comma_and_backslash():
    args = parse_args(
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "-D",
            "keys=a\\,b,c\\\\d",
        ]
    )
    assert args.overrides == {"keys": ["a,b", "c\\d"]}


def test_define_json_array_is_a_list_with_native_elements():
    args = parse_args(
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "-D",
            "ports=[80, 443]",
        ]
    )
    assert args.overrides == {"ports": [80, 443]}


def test_define_parenthesized_tuple_is_a_tuple():
    args = parse_args(
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "-D",
            'ignoreip=("127.0.0.1/8", "::1")',
        ]
    )
    assert args.overrides == {"ignoreip": ("127.0.0.1/8", "::1")}


def test_define_bare_parenthesized_tuple_is_a_tuple():
    args = parse_args(
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "-D",
            "mods_disabled=(autoindex,status)",
        ]
    )
    assert args.overrides == {"mods_disabled": ("autoindex", "status")}


def test_define_single_element_and_empty_sequence_literals():
    args = parse_args(
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "-D",
            "one=(ssl,)",
            "-D",
            "empty_list=[]",
            "-D",
            "empty_tuple=()",
        ]
    )
    assert args.overrides == {
        "one": ("ssl",),
        "empty_list": [],
        "empty_tuple": (),
    }


def test_define_parenthesized_scalar_and_invalid_json_stay_strings():
    args = parse_args(
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "-D",
            "first=(unchanged)",
            "-D",
            "second=[not json]",
        ]
    )
    assert args.overrides == {
        "first": "(unchanged)",
        "second": "[not json]",
    }


def test_define_parenthesized_non_tuple_literals_with_commas_stay_raw():
    args = parse_args(
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "-D",
            'pattern=("a,b")',
            "-D",
            "values=([1,2])",
            "-D",
            r"escaped=(a\,)",
        ]
    )
    assert args.overrides == {
        "pattern": '("a,b")',
        "values": "([1,2])",
        "escaped": r"(a\,)",
    }


def test_define_bare_tuple_trailing_comma_whitespace_and_escaped_backslash():
    args = parse_args(
        [
            "deploy",
            "inventory.json",
            "deploy.py",
            "deploy",
            "-D",
            "one=(ssl, )",
            "-D",
            "two=(a, b, )",
            "-D",
            r"slash=(a\\,)",
        ]
    )
    assert args.overrides == {
        "one": ("ssl",),
        "two": ("a", " b"),
        "slash": ("a\\",),
    }


def test_fact_define_overrides_stay_raw_strings():
    args = parse_args(
        [
            "fact",
            "inventory.json",
            "sysctl.Sysctl",
            "-D",
            "keys=a,b",
        ]
    )
    assert args.overrides == {"keys": "a,b"}
    assert args.override_items == [("keys", "a,b")]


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
    assert "ACTION" in out
    assert "INVENTORY" in out
    assert "DEPLOY_FILE" in out
    assert "DEPLOY_FUNCTION" in out
    assert (
        "deploy" in out
        and "waves" in out
        and "wave" in out
        and "fact" in out
        and "operation" in out
    )
    assert "WAVE_NAME" in out
    assert "MODULE.WAVE" in out
    assert "roles.apache" in out
    assert "ROLE_NAME" not in out
    assert "FACT_NAME" in out
    assert "OPERATION_NAME" in out
    assert "--dry" in out and "--yes" in out
    assert "-v" in out and "--verbose" in out
    assert "-D" in out and "--define" in out
    # The dropped spellings are not offered.
    assert "--inventory" not in out
    assert "--waves" not in out


def test_unknown_option_is_a_usage_error():
    with pytest.raises(SystemExit) as excinfo:
        parse_args(
            ["deploy", "--not-a-flag", "inventory.json", "deploy.py", "deploy"]
        )
    assert excinfo.value.code == 2


def test_build_parser_names_the_program_reemote():
    assert build_parser().prog == "reemote"


@pytest.mark.parametrize(
    "flags,expected",
    [
        (["-v"], 1),
        (["-vv"], 2),
        (["-vvv"], 3),
        (["--verbose"], 1),
        (["--verbose", "--verbose"], 2),
        (["-v", "-v"], 2),
        (["-v", "-vv"], 3),
        (["-vvv", "-v"], 4),
    ],
)
def test_verbosity_count_is_repeatable_and_cumulative(flags, expected):
    args = parse_args(
        ["deploy", *flags, "inventory.json", "deploy.py", "deploy"]
    )
    assert args.verbosity == expected


@pytest.mark.parametrize(
    "argv,expected",
    [
        (["deploy", "-v", "inventory.json", "deploy.py", "deploy"], 1),
        (["waves", "-vv", "inventory.json", "deploy.py", "deploy"], 2),
        (["wave", "-vvv", "inventory.json", "cargo.provision"], 3),
        (["fact", "-vv", "inventory.json", "cargo.CargoPackages"], 2),
        (["operation", "-v", "inventory.json", "cargo.Packages"], 1),
    ],
)
def test_verbosity_is_accepted_by_every_action(argv, expected):
    assert parse_args(argv).verbosity == expected
