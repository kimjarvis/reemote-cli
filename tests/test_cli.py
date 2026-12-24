# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.cli``: argument parsing and validation.

Covers the ``reemote wave INVENTORY MODULE.WAVE`` form for the ``wave``
action, the ``reemote local INVENTORY LOCAL_FILE LOCAL_WAVE`` form for the
``local`` action, the ``reemote fact INVENTORY MODULE.FACT`` form for the
``fact`` action, the ``reemote operation INVENTORY MODULE.OPERATION`` form
for the ``operation`` action, ``--yes``, ``--dry``, the ``-D``/``--define``
overrides and fact/operation parameters, rejection of the removed ``waves``
action and of the dropped ``--inventory`` and ``--waves`` spellings, and the
standard ``--help`` / ``--version`` plumbing.
"""

import pytest

from reemote_cli import __version__
from reemote_cli.cli import build_parser, parse_args


def test_waves_action_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["waves", "inventory.json", "deploy.py", "deploy"])
    assert excinfo.value.code == 2
    assert "invalid choice: 'waves'" in capsys.readouterr().err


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
def test_fact_rejects_dry_and_yes_flags(capsys, flag):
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
def test_operation_accepts_dry_and_yes_flags(flag):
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


def test_wave_define_sequence_spellings_decode_sequences():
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
def test_wave_accepts_dry_and_yes_flags(flag):
    args = parse_args(["wave", "inventory.json", "cargo.provision", flag])
    if flag == "--dry":
        assert args.dry is True and args.yes is False
    else:
        assert args.yes is True and args.dry is False


def test_local_action_takes_file_and_wave_name():
    args = parse_args(
        ["local", "inventory.json", "develop/hello.py", "hello"]
    )
    assert args.action == "local"
    assert args.inventory == "inventory.json"
    assert args.deploy_file == "develop/hello.py"
    assert args.deploy_function == "hello"
    assert args.fact_name is None
    assert args.operation_name is None
    assert args.wave_name is None
    assert args.overrides == {}
    assert args.override_items == []
    assert args.dry is False and args.yes is False


def test_local_define_decodes_sequences_and_keeps_scalars():
    args = parse_args(
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
            "-D",
            "present=True",
            "-D",
            "tags=cli-a,cli-b",
        ]
    )
    assert args.overrides == {
        "present": "True",
        "tags": ["cli-a", "cli-b"],
    }
    assert args.override_items == [
        ("present", "True"),
        ("tags", "cli-a,cli-b"),
    ]


def test_local_define_between_positionals_is_last_wins():
    args = parse_args(
        [
            "local",
            "-D",
            "present=False",
            "inventory.json",
            "develop/hello.py",
            "hello",
            "--define",
            "present=True",
        ]
    )
    assert args.deploy_file == "develop/hello.py"
    assert args.deploy_function == "hello"
    assert args.overrides == {"present": "True"}
    assert args.override_items == [("present", "False"), ("present", "True")]


def test_local_missing_wave_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["local", "inventory.json", "develop/hello.py"])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    error_line = [line for line in err.splitlines() if "error:" in line][-1]
    assert "LOCAL_WAVE" in error_line
    assert "DEPLOY_FUNCTION" not in error_line


def test_local_missing_file_and_wave_are_usage_errors(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["local", "inventory.json"])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    error_line = [line for line in err.splitlines() if "error:" in line][-1]
    assert "LOCAL_FILE" in error_line
    assert "LOCAL_WAVE" in error_line
    assert "DEPLOY_FILE" not in error_line
    assert "DEPLOY_FUNCTION" not in error_line


def test_local_extra_positional_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(
            ["local", "inventory.json", "develop/hello.py", "hello", "extra"]
        )
    assert excinfo.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["--dry", "--yes", "-y"])
def test_local_accepts_dry_and_yes_flags(flag):
    args = parse_args(
        ["local", "inventory.json", "develop/hello.py", "hello", flag]
    )
    if flag == "--dry":
        assert args.dry is True and args.yes is False
    else:
        assert args.yes is True and args.dry is False


def test_defaults_are_off():
    args = parse_args(["local", "inventory.json", "develop/hello.py", "hello"])
    assert args.yes is False
    assert args.dry is False
    assert args.verbosity == 0
    assert args.overrides == {}
    assert args.override_items == []


def test_unknown_action_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["run", "inventory.json", "develop/hello.py", "hello"])
    assert excinfo.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_legacy_argument_order_is_a_usage_error(capsys):
    # The old form without an ACTION keyword is refused: the first positional
    # is now the action keyword.
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["inventory.json", "develop/hello.py", "hello"])
    assert excinfo.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_legacy_inventory_flag_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["local", "--inventory", "inventory.json", "develop/hello.py", "hello"])
    assert excinfo.value.code == 2


def test_legacy_short_inventory_flag_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["local", "-i", "inventory.json", "develop/hello.py", "hello"])
    assert excinfo.value.code == 2


def test_legacy_waves_flag_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["local", "inventory.json", "develop/hello.py", "hello", "--waves"])
    assert excinfo.value.code == 2


def test_no_arguments_at_all_is_a_usage_error():
    with pytest.raises(SystemExit) as excinfo:
        parse_args([])
    assert excinfo.value.code == 2


def test_yes_long_flag():
    args = parse_args(["local", "--yes", "inventory.json", "develop/hello.py", "hello"])
    assert args.yes is True


def test_yes_short_flag():
    args = parse_args(["local", "-y", "inventory.json", "develop/hello.py", "hello"])
    assert args.yes is True


def test_dry_flag():
    args = parse_args(["local", "--dry", "inventory.json", "develop/hello.py", "hello"])
    assert args.dry is True


def test_dry_and_yes_can_combine():
    args = parse_args(
        ["local", "--dry", "--yes", "inventory.json", "develop/hello.py", "hello"]
    )
    assert args.dry is True and args.yes is True


def test_local_action_combines_with_dry():
    args = parse_args(["local", "--dry", "inventory.json", "develop/hello.py", "hello"])
    assert args.action == "local" and args.dry is True
    assert args.yes is False


def test_local_action_combines_with_yes():
    args = parse_args(["local", "inventory.json", "develop/hello.py", "hello", "--yes"])
    assert args.action == "local" and args.yes is True


def test_define_short_flag():
    args = parse_args(
        ["local", "inventory.json", "develop/hello.py", "hello", "-D", "listen_port=8080"]
    )
    assert args.overrides == {"listen_port": "8080"}


def test_define_long_flag():
    args = parse_args(
        [
            "--define",
            "api_key=secretkey",
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
        ]
    )
    assert args.overrides == {"api_key": "secretkey"}


def test_define_attached_short_flag():
    args = parse_args(
        ["local", "inventory.json", "develop/hello.py", "hello", "-Dlisten_port=8080"]
    )
    assert args.overrides == {"listen_port": "8080"}


def test_define_is_repeatable_and_last_wins():
    args = parse_args(
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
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
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
            "-D",
            "url=https://example.test/?a=b=c",
        ]
    )
    assert args.overrides == {"url": "https://example.test/?a=b=c"}


def test_define_empty_value_is_the_empty_string():
    args = parse_args(
        ["local", "inventory.json", "develop/hello.py", "hello", "-D", "api_key="]
    )
    assert args.overrides == {"api_key": ""}


def test_define_without_equals_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(
            ["local", "inventory.json", "develop/hello.py", "hello", "-D", "secretvalue"]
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
            ["local", "inventory.json", "develop/hello.py", "hello", "-D", "=secret"]
        )
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "KEY must not be empty" in err
    assert "secret" not in err


@pytest.mark.parametrize(
    "argv",
    [
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
            "--",
            "-D",
            "api_key=secret",
        ],
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
            "--",
            "-Dapi_key=secret",
        ],
        ["local", "inventory.json", "develop/hello.py", "hello", "-d", "api_key=secret"],
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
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
            ["local", "inventory.json", "develop/hello.py", "hello", "--unknown=secret"]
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
        parse_args(["local", "inventory.json", "develop/hello.py", "hello", flag])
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
        parse_args(["local", "inventory.json", "develop/hello.py", "hello", flag])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "ambiguous option" in err
    assert "--d=<redacted>" in err
    assert "secret" not in err


def test_ambiguous_option_redacts_value_containing_match_delimiter(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(
            [
                "local",
                "inventory.json",
                "develop/hello.py",
                "hello",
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
                "local",
                "inventory.json",
                "develop/hello.py",
                "hello",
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


def test_define_works_with_local_action():
    args = parse_args(
        [
            "local",
            "inventory.json",
            "-D",
            "listen_port=8080",
            "develop/hello.py",
            "hello",
        ]
    )
    assert args.action == "local"
    assert args.inventory == "inventory.json"
    assert args.deploy_file == "develop/hello.py"
    assert args.deploy_function == "hello"
    assert args.overrides == {"listen_port": "8080"}


def test_define_between_positionals():
    args = parse_args(
        ["local", "inventory.json", "-D", "listen_port=8080", "develop/hello.py", "hello"]
    )
    assert args.action == "local"
    assert args.inventory == "inventory.json"
    assert args.deploy_file == "develop/hello.py"
    assert args.deploy_function == "hello"
    assert args.overrides == {"listen_port": "8080"}


def test_define_comma_value_is_a_list_for_local():
    args = parse_args(
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
            "-D",
            "mods_enabled=rewrite,ssl",
        ]
    )
    assert args.overrides == {"mods_enabled": ["rewrite", "ssl"]}


def test_define_comma_list_honors_escaped_comma_and_backslash():
    args = parse_args(
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
            "-D",
            "keys=a\\,b,c\\\\d",
        ]
    )
    assert args.overrides == {"keys": ["a,b", "c\\d"]}


def test_define_json_array_is_a_list_with_native_elements():
    args = parse_args(
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
            "-D",
            "ports=[80, 443]",
        ]
    )
    assert args.overrides == {"ports": [80, 443]}


def test_define_parenthesized_tuple_is_a_tuple():
    args = parse_args(
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
            "-D",
            'ignoreip=("127.0.0.1/8", "::1")',
        ]
    )
    assert args.overrides == {"ignoreip": ("127.0.0.1/8", "::1")}


def test_define_bare_parenthesized_tuple_is_a_tuple():
    args = parse_args(
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
            "-D",
            "mods_disabled=(autoindex,status)",
        ]
    )
    assert args.overrides == {"mods_disabled": ("autoindex", "status")}


def test_define_single_element_and_empty_sequence_literals():
    args = parse_args(
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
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
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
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
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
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
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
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
    assert "LOCAL_FILE" in out
    assert "LOCAL_WAVE" in out
    assert "DEPLOY_FILE" not in out
    assert "DEPLOY_FUNCTION" not in out
    assert (
        "wave" in out
        and "local" in out
        and "fact" in out
        and "operation" in out
    )
    assert "'waves'" not in out
    assert "WAVE_NAME" in out
    assert "MODULE.WAVE" in out
    assert "roles.apache" in out
    assert "ROLE_NAME" not in out
    assert "FACT_NAME" in out
    assert "OPERATION_NAME" in out
    assert "--dry" in out and "--yes" in out
    assert "--format" in out
    assert "-v" in out and "--verbose" in out
    assert "-D" in out and "--define" in out
    # The dropped spellings are not offered.
    assert "--inventory" not in out
    assert "--waves" not in out


def test_unknown_option_is_a_usage_error():
    with pytest.raises(SystemExit) as excinfo:
        parse_args(
            ["local", "--not-a-flag", "inventory.json", "develop/hello.py", "hello"]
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
        ["local", *flags, "inventory.json", "develop/hello.py", "hello"]
    )
    assert args.verbosity == expected


@pytest.mark.parametrize(
    "argv,expected",
    [
        (["wave", "-vvv", "inventory.json", "cargo.provision"], 3),
        (["local", "-v", "inventory.json", "develop/hello.py", "hello"], 1),
        (["fact", "-vv", "inventory.json", "cargo.CargoPackages"], 2),
        (["operation", "-v", "inventory.json", "cargo.Packages"], 1),
    ],
)
def test_verbosity_is_accepted_by_every_action(argv, expected):
    assert parse_args(argv).verbosity == expected


# ---------------------------------------------------------------------------
# --format {text,json}
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ["wave", "inventory.json", "cargo.provision"],
        ["wave", "inventory.json", "cargo.provision", "--dry"],
        ["local", "inventory.json", "develop/hello.py", "hello", "--dry"],
        ["fact", "inventory.json", "cargo.CargoPackages"],
        ["operation", "inventory.json", "cargo.Packages", "--dry"],
    ],
)
def test_format_defaults_to_text(argv):
    assert parse_args(argv).format == "text"


def test_format_text_is_accepted_for_dry_wave_and_local():
    wave_args = parse_args(
        [
            "wave",
            "inventory.json",
            "cargo.provision",
            "--dry",
            "--format",
            "text",
        ]
    )
    assert wave_args.format == "text"
    assert wave_args.dry is True

    local_args = parse_args(
        [
            "local",
            "--dry",
            "--format",
            "text",
            "inventory.json",
            "develop/hello.py",
            "hello",
        ]
    )
    assert local_args.format == "text"
    assert local_args.dry is True


def test_format_json_is_accepted_for_dry_wave_and_local():
    wave_args = parse_args(
        [
            "wave",
            "inventory.json",
            "cargo.provision",
            "--dry",
            "--format",
            "json",
        ]
    )
    assert wave_args.format == "json"
    assert wave_args.dry is True

    attached_args = parse_args(
        [
            "wave",
            "--dry",
            "--format=json",
            "inventory.json",
            "cargo.provision",
        ]
    )
    assert attached_args.format == "json"

    local_args = parse_args(
        [
            "local",
            "inventory.json",
            "develop/hello.py",
            "hello",
            "--dry",
            "--format",
            "json",
        ]
    )
    assert local_args.format == "json"
    assert local_args.dry is True


def test_format_json_is_accepted_with_dry_and_yes():
    for action_argv in (
        ["wave", "inventory.json", "cargo.provision"],
        ["local", "inventory.json", "develop/hello.py", "hello"],
    ):
        args = parse_args(action_argv + ["--dry", "--yes", "--format", "json"])
        assert args.format == "json"
        assert args.dry is True
        assert args.yes is True


@pytest.mark.parametrize(
    "argv,message",
    [
        (
            [
                "fact",
                "inventory.json",
                "cargo.CargoPackages",
                "--format",
                "json",
            ],
            "only supported by the 'wave' and 'local' actions",
        ),
        (
            [
                "operation",
                "inventory.json",
                "cargo.Packages",
                "--dry",
                "--format",
                "json",
            ],
            "only supported by the 'wave' and 'local' actions",
        ),
        (
            [
                "wave",
                "inventory.json",
                "cargo.provision",
                "--format",
                "json",
            ],
            "--format json requires --dry",
        ),
        (
            [
                "local",
                "inventory.json",
                "develop/hello.py",
                "hello",
                "--format",
                "json",
            ],
            "--format json requires --dry",
        ),
        (
            [
                "wave",
                "inventory.json",
                "cargo.provision",
                "--yes",
                "--format",
                "json",
            ],
            "--format json is not supported with --yes without --dry",
        ),
        (
            [
                "local",
                "inventory.json",
                "develop/hello.py",
                "hello",
                "--yes",
                "--format",
                "json",
            ],
            "--format json is not supported with --yes without --dry",
        ),
    ],
)
def test_format_json_rejected_combinations_are_usage_errors(
    capsys, argv, message
):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(argv)
    assert excinfo.value.code == 2
    assert message in capsys.readouterr().err


def test_format_unknown_choice_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        parse_args(
            [
                "wave",
                "inventory.json",
                "cargo.provision",
                "--dry",
                "--format",
                "yaml",
            ]
        )
    assert excinfo.value.code == 2
    assert "invalid choice: 'yaml'" in capsys.readouterr().err
