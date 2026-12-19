# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.facts``: fact resolution and parameter validation.

This module is exercised entirely offline: ``reemote.modules`` is imported to
find real fact classes, but no host is materialized and no fact is gathered.
Validation tests use small synthetic fact classes so every scalar annotation,
required/optional parameter and error path is covered.
"""

from collections.abc import Collection, Iterable, MutableSequence, Sequence
from typing import Any, Literal

import pytest

from reemote_cli.errors import FactValidationError
from reemote_cli.facts import resolve_fact, validate_fact_parameters


class SampleFact:
    """Synthetic fact covering the scalar parameter annotations."""

    @classmethod
    async def process(
        cls,
        host,
        package: str,
        count: int = 1,
        enabled: bool = False,
        ratio: float = 0.5,
        mode: Literal["system", "user"] = "system",
        maybe: int | None = None,
        anything: Any = None,
    ):
        raise AssertionError("process is never called during validation")


class UnannotatedFact:
    @classmethod
    async def process(cls, host, token):
        raise AssertionError("process is never called during validation")


class NoParametersFact:
    @classmethod
    async def process(cls):
        raise AssertionError("process is never called during validation")


class CollectionFact:
    """Synthetic fact covering list, tuple and sequence annotations."""

    @classmethod
    async def process(
        cls,
        host,
        tags: list[str],
        ports: list[int] | None = None,
        pair: tuple[str, int] | None = None,
        many: tuple[str, ...] | None = None,
        seq: Sequence[bool] | None = None,
        it: Iterable[int] | None = None,
        mutable: MutableSequence[int] | None = None,
        items: Collection[str] | None = None,
        mixed: str | list[str] | None = None,
        mixed_tuple: str | tuple[str, ...] | None = None,
        int_or_list: int | list[int] | None = None,
        scalar: str | None = None,
    ):
        raise AssertionError("process is never called during validation")


# ---------------------------------------------------------------------------
# resolve_fact
# ---------------------------------------------------------------------------


def test_resolve_real_cargo_fact():
    from reemote.modules.cargo import CargoPackages

    fact_cls = resolve_fact("cargo.CargoPackages")
    assert fact_cls is CargoPackages
    assert callable(fact_cls.process)


@pytest.mark.parametrize(
    "name",
    [
        "CargoPackages",
        ".CargoPackages",
        "cargo.",
        "cargo.CargoPackages.extra",
        "not valid.Fact",
        "cargo.not-valid",
    ],
)
def test_malformed_fact_name_is_rejected(name):
    with pytest.raises(FactValidationError) as excinfo:
        resolve_fact(name)
    message = str(excinfo.value)
    assert "invalid fact name" in message
    assert "expected MODULE.FACT" in message
    assert "cargo.CargoPackages" in message


def test_unknown_fact_module_is_rejected():
    with pytest.raises(FactValidationError) as excinfo:
        resolve_fact("no_such_reemote_module.SomeFact")
    message = str(excinfo.value)
    assert "unknown reemote fact module 'no_such_reemote_module'" in message


def test_unknown_fact_class_is_rejected():
    with pytest.raises(FactValidationError) as excinfo:
        resolve_fact("cargo.NoSuchFact")
    message = str(excinfo.value)
    assert "no fact named 'NoSuchFact'" in message
    assert "cargo" in message


@pytest.mark.parametrize("name", ["cargo.CargoPackageInfo", "cargo.cargo"])
def test_non_fact_attribute_is_rejected(name):
    with pytest.raises(FactValidationError) as excinfo:
        resolve_fact(name)
    assert "is not a reemote fact" in str(excinfo.value)
    assert "process(host, ...)" in str(excinfo.value)


# ---------------------------------------------------------------------------
# validate_fact_parameters: accepted and coerced values
# ---------------------------------------------------------------------------


def test_scalar_parameters_are_coerced_to_annotations():
    kwargs = validate_fact_parameters(
        SampleFact,
        "sample.SampleFact",
        {
            "package": "ripgrep",
            "count": "3",
            "enabled": "yes",
            "ratio": "2.5",
            "mode": "user",
            "maybe": "7",
            "anything": "raw",
        },
    )
    assert kwargs == {
        "package": "ripgrep",
        "count": 3,
        "enabled": True,
        "ratio": 2.5,
        "mode": "user",
        "maybe": 7,
        "anything": "raw",
    }
    assert type(kwargs["count"]) is int
    assert kwargs["enabled"] is True
    assert type(kwargs["ratio"]) is float
    assert type(kwargs["maybe"]) is int


@pytest.mark.parametrize("spelling", ["true", "TRUE", " t ", "yes", "on", "1"])
def test_true_boolean_spellings(spelling):
    kwargs = validate_fact_parameters(
        SampleFact, "sample.SampleFact", {"package": "x", "enabled": spelling}
    )
    assert kwargs["enabled"] is True


@pytest.mark.parametrize("spelling", ["false", "FALSE", " f ", "no", "off", "0"])
def test_false_boolean_spellings(spelling):
    kwargs = validate_fact_parameters(
        SampleFact, "sample.SampleFact", {"package": "x", "enabled": spelling}
    )
    assert kwargs["enabled"] is False


def test_optional_str_parameter_stays_raw():
    from reemote.modules.cargo import CargoPackages

    # cargo_home is annotated str | None; an override is forwarded as its
    # string value, not rejected as a union.
    kwargs = validate_fact_parameters(
        CargoPackages,
        "cargo.CargoPackages",
        {"cargo_home": "/opt/cargo"},
    )
    assert kwargs == {"cargo_home": "/opt/cargo"}


def test_unannotated_parameter_stays_raw():
    kwargs = validate_fact_parameters(
        UnannotatedFact, "sample.UnannotatedFact", {"token": "abc=123"}
    )
    assert kwargs == {"token": "abc=123"}


def test_parameter_order_follows_overrides():
    kwargs = validate_fact_parameters(
        SampleFact,
        "sample.SampleFact",
        {"package": "x", "count": "2", "enabled": "true"},
    )
    assert list(kwargs) == ["package", "count", "enabled"]


# ---------------------------------------------------------------------------
# validate_fact_parameters: rejected values
# ---------------------------------------------------------------------------


def test_fact_without_parameters_is_rejected():
    with pytest.raises(FactValidationError) as excinfo:
        validate_fact_parameters(NoParametersFact, "sample.NoParametersFact", {})
    assert "no host parameter" in str(excinfo.value)


def test_unknown_parameter_is_rejected_without_echoing_value():
    with pytest.raises(FactValidationError) as excinfo:
        validate_fact_parameters(
            SampleFact,
            "sample.SampleFact",
            {"package": "x", "bogus": "supersecret"},
        )
    message = str(excinfo.value)
    assert "unknown parameter 'bogus'" in message
    assert "accepted parameters:" in message
    assert "package" in message
    assert "supersecret" not in message


def test_missing_required_parameter_is_rejected():
    with pytest.raises(FactValidationError) as excinfo:
        validate_fact_parameters(SampleFact, "sample.SampleFact", {})
    message = str(excinfo.value)
    assert "invalid parameters for fact sample.SampleFact" in message
    assert "package" in message


def test_invalid_boolean_is_rejected_without_echoing_value():
    with pytest.raises(FactValidationError) as excinfo:
        validate_fact_parameters(
            SampleFact,
            "sample.SampleFact",
            {"package": "x", "enabled": "supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid boolean value for parameter 'enabled'" in message
    assert "supersecret" not in message


def test_invalid_integer_is_rejected_without_echoing_value():
    with pytest.raises(FactValidationError) as excinfo:
        validate_fact_parameters(
            SampleFact,
            "sample.SampleFact",
            {"package": "x", "count": "supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid integer value for parameter 'count'" in message
    assert "supersecret" not in message


def test_invalid_number_is_rejected_without_echoing_value():
    with pytest.raises(FactValidationError) as excinfo:
        validate_fact_parameters(
            SampleFact,
            "sample.SampleFact",
            {"package": "x", "ratio": "supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid number value for parameter 'ratio'" in message
    assert "supersecret" not in message


def test_invalid_literal_is_rejected_without_echoing_value():
    with pytest.raises(FactValidationError) as excinfo:
        validate_fact_parameters(
            SampleFact,
            "sample.SampleFact",
            {"package": "x", "mode": "supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid value for parameter 'mode'" in message
    assert "supersecret" not in message
    assert "'system'" in message and "'user'" in message


# ---------------------------------------------------------------------------
# list/tuple support
# ---------------------------------------------------------------------------


def test_list_parameter_from_comma_separated_value():
    kwargs = validate_fact_parameters(
        CollectionFact, "sample.CollectionFact", {"tags": "a,b,c"}
    )
    assert kwargs == {"tags": ["a", "b", "c"]}


def test_list_parameter_from_repeated_keys():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        [("tags", "a"), ("tags", "b")],
    )
    assert kwargs == {"tags": ["a", "b"]}


def test_list_parameter_combines_delimited_and_repeated_values():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        [("tags", "a,b"), ("tags", "c")],
    )
    assert kwargs == {"tags": ["a", "b", "c"]}


def test_list_parameter_supports_escaped_comma_and_backslash():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        {"tags": r"a\,b,c\\d"},
    )
    assert kwargs == {"tags": ["a,b", "c\\d"]}


def test_empty_list_and_tuple_parameters():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        {"tags": "", "many": ""},
    )
    assert kwargs == {"tags": [], "many": ()}


def test_list_parameter_supports_json_array_literal():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        {"tags": '["a,b", "c"]', "ports": "[80, 443]"},
    )
    assert kwargs == {"tags": ["a,b", "c"], "ports": [80, 443]}


def test_invalid_json_like_value_falls_back_to_delimited_elements():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        {"tags": "[a]"},
    )
    assert kwargs == {"tags": ["[a]"]}


def test_list_elements_are_coerced_to_element_annotation():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        {
            "tags": "a",
            "ports": "80,443",
            "seq": "true,false",
            "it": "1,2,3",
        },
    )
    assert kwargs == {
        "tags": ["a"],
        "ports": [80, 443],
        "seq": [True, False],
        "it": [1, 2, 3],
    }
    assert type(kwargs["ports"][0]) is int
    assert kwargs["seq"] == [True, False]


def test_invalid_list_element_reports_error_without_echoing_value():
    with pytest.raises(FactValidationError) as excinfo:
        validate_fact_parameters(
            CollectionFact,
            "sample.CollectionFact",
            {"tags": "a", "ports": "80,supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid integer value for parameter 'ports'" in message
    assert "supersecret" not in message


def test_tuple_parameter_from_comma_and_repeated_values():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        [("tags", "a"), ("many", "x,y"), ("many", "z")],
    )
    assert kwargs == {"tags": ["a"], "many": ("x", "y", "z")}


def test_fixed_tuple_coerces_each_position():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        {"tags": "a", "pair": "label,7"},
    )
    assert kwargs == {"tags": ["a"], "pair": ("label", 7)}
    assert type(kwargs["pair"][1]) is int


def test_fixed_tuple_wrong_length_reports_error_without_echoing_value():
    with pytest.raises(FactValidationError) as excinfo:
        validate_fact_parameters(
            CollectionFact,
            "sample.CollectionFact",
            {"tags": "a", "pair": "label,7,supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid number of values for parameter 'pair'" in message
    assert "expected 2" in message
    assert "supersecret" not in message


def test_union_with_str_keeps_single_value_as_str():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        {"tags": "a", "mixed": "nginx", "mixed_tuple": "web"},
    )
    assert kwargs == {"tags": ["a"], "mixed": "nginx", "mixed_tuple": "web"}


def test_union_with_str_builds_sequence_for_comma_or_repeat():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        [
            ("tags", "a"),
            ("mixed", "nginx,apache"),
            ("mixed_tuple", "one"),
            ("mixed_tuple", "two"),
        ],
    )
    assert kwargs["mixed"] == ["nginx", "apache"]
    assert kwargs["mixed_tuple"] == ("one", "two")


def test_repeated_scalar_stays_last_wins():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        [("tags", "a"), ("scalar", "first"), ("scalar", "second")],
    )
    assert kwargs == {"tags": ["a"], "scalar": "second"}


def test_mutable_sequence_and_collection_annotations_build_lists():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        {"tags": "a", "mutable": "1,2", "items": "x,y"},
    )
    assert kwargs == {"tags": ["a"], "mutable": [1, 2], "items": ["x", "y"]}
    assert type(kwargs["mutable"][0]) is int


def test_json_array_literal_coerces_tuple_and_fixed_tuple_elements():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        {
            "tags": "a",
            "pair": '["label", 7]',
            "many": '["x", "y"]',
        },
    )
    assert kwargs == {
        "tags": ["a"],
        "pair": ("label", 7),
        "many": ("x", "y"),
    }


def test_union_with_non_str_scalar_keeps_comma_free_value_scalar():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        {"tags": "a", "int_or_list": "3"},
    )
    assert kwargs == {"tags": ["a"], "int_or_list": 3}
    assert type(kwargs["int_or_list"]) is int


def test_union_with_non_str_scalar_uses_sequence_for_commas_or_repeats():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        [("tags", "a"), ("int_or_list", "3,4")],
    )
    assert kwargs["int_or_list"] == [3, 4]
    repeated = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        [("tags", "a"), ("int_or_list", "3"), ("int_or_list", "4")],
    )
    assert repeated["int_or_list"] == [3, 4]


def test_empty_value_for_union_with_str_stays_empty_string():
    kwargs = validate_fact_parameters(
        CollectionFact,
        "sample.CollectionFact",
        {"tags": "a", "mixed": "", "mixed_tuple": ""},
    )
    assert kwargs == {"tags": ["a"], "mixed": "", "mixed_tuple": ""}


def test_unresolvable_annotation_does_not_discard_other_sequence_hints():
    namespace = {"__name__": "sample_hints"}
    exec(
        "from __future__ import annotations\n"
        "class MixedHintFact:\n"
        "    @classmethod\n"
        "    async def process(cls, host, missing: MissingType = None, "
        "tags: list[str] | None = None):\n"
        "        pass\n",
        namespace,
    )
    fact_cls = namespace["MixedHintFact"]
    kwargs = validate_fact_parameters(
        fact_cls, "sample.MixedHintFact", {"tags": "a,b"}
    )
    assert kwargs == {"tags": ["a", "b"]}
