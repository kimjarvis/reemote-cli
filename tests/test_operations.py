# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.operations``: resolution and parameter validation.

This module is exercised entirely offline: ``reemote.modules`` is imported to
find real operation functions, but no host is materialized and no operation
runs on a target. Validation tests use small synthetic async generator
functions so every scalar annotation, tuple/sequence annotation, required and
optional parameter and error path is covered.
"""

from collections.abc import Collection, Iterable, MutableSequence, Sequence
from typing import Any, Literal

import pytest

from reemote import OperationRequest
from reemote_cli.errors import OperationValidationError
from reemote_cli.operations import (
    make_operation_deploy,
    operation_display_name,
    resolve_operation,
    validate_operation_parameters,
)


async def sample_operation(
    ctx,
    package: str,
    count: int = 1,
    enabled: bool = False,
    ratio: float = 0.5,
    mode: Literal["system", "user"] = "system",
    maybe: int | None = None,
    anything: Any = None,
):
    if False:
        yield None


async def no_parameters_operation():
    if False:
        yield None


async def collection_operation(
    ctx,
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
    if False:
        yield None


async def meta_named_operation(ctx, name: str = "", env: str = ""):
    if False:
        yield None


async def cargo_packages_shape_operation(
    ctx,
    packages: str | list[str] | tuple[str, ...] | None = None,
    present: bool = True,
    features: Sequence[str] | None = None,
):
    if False:
        yield None


# ---------------------------------------------------------------------------
# resolve_operation
# ---------------------------------------------------------------------------


def test_resolve_real_cargo_operation():
    from reemote.modules.cargo import packages

    assert resolve_operation("cargo.packages") is packages


def test_resolve_camel_case_operation_falls_back_to_snake_case():
    from reemote.modules.cargo import cache_clean, packages

    assert resolve_operation("cargo.Packages") is packages
    assert resolve_operation("cargo.CacheClean") is cache_clean


@pytest.mark.parametrize(
    "name",
    [
        "Packages",
        ".Packages",
        "cargo.",
        "cargo.packages.extra",
        "not valid.Op",
        "cargo.not-valid",
    ],
)
def test_malformed_operation_name_is_rejected(name):
    with pytest.raises(OperationValidationError) as excinfo:
        resolve_operation(name)
    message = str(excinfo.value)
    assert "invalid operation name" in message
    assert "expected MODULE.OPERATION" in message
    assert "cargo.Packages" in message


def test_unknown_operation_module_is_rejected():
    with pytest.raises(OperationValidationError) as excinfo:
        resolve_operation("no_such_reemote_module.SomeOperation")
    message = str(excinfo.value)
    assert "unknown reemote operation module 'no_such_reemote_module'" in message


def test_unknown_operation_is_rejected():
    with pytest.raises(OperationValidationError) as excinfo:
        resolve_operation("cargo.NoSuchOperation")
    message = str(excinfo.value)
    assert "no operation named 'NoSuchOperation'" in message
    assert "cargo" in message


@pytest.mark.parametrize(
    "name", ["cargo.CargoPackages", "cargo.CargoInstallCommand", "cargo.cargo"]
)
def test_non_operation_attribute_is_rejected(name):
    with pytest.raises(OperationValidationError) as excinfo:
        resolve_operation(name)
    message = str(excinfo.value)
    assert "is not a reemote operation" in message
    assert "async generator" in message
    assert "OpContext" in message


# ---------------------------------------------------------------------------
# validate_operation_parameters: accepted and coerced values
# ---------------------------------------------------------------------------


def test_scalar_parameters_are_coerced_to_annotations():
    kwargs = validate_operation_parameters(
        sample_operation,
        "sample.sample_operation",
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
    kwargs = validate_operation_parameters(
        sample_operation,
        "sample.sample_operation",
        {"package": "x", "enabled": spelling},
    )
    assert kwargs["enabled"] is True


@pytest.mark.parametrize("spelling", ["false", "FALSE", " f ", "no", "off", "0"])
def test_false_boolean_spellings(spelling):
    kwargs = validate_operation_parameters(
        sample_operation,
        "sample.sample_operation",
        {"package": "x", "enabled": spelling},
    )
    assert kwargs["enabled"] is False


def test_parameter_order_follows_overrides():
    kwargs = validate_operation_parameters(
        sample_operation,
        "sample.sample_operation",
        {"package": "x", "count": "2", "enabled": "true"},
    )
    assert list(kwargs) == ["package", "count", "enabled"]


def test_cargo_packages_parameters_coerce_and_keep_scalar_package():
    kwargs = validate_operation_parameters(
        cargo_packages_shape_operation,
        "cargo.Packages",
        {"packages": "ripgrep", "present": "true", "features": "foo"},
    )
    assert kwargs == {
        "packages": "ripgrep",
        "present": True,
        "features": ("foo",),
    }


def test_cargo_packages_comma_and_repeated_packages_become_tuples():
    comma = validate_operation_parameters(
        cargo_packages_shape_operation,
        "cargo.Packages",
        {"packages": "ripgrep,fd-find", "features": "foo,bar"},
    )
    assert comma == {
        "packages": ("ripgrep", "fd-find"),
        "features": ("foo", "bar"),
    }
    repeated = validate_operation_parameters(
        cargo_packages_shape_operation,
        "cargo.Packages",
        [("packages", "ripgrep"), ("packages", "fd-find")],
    )
    assert repeated == {"packages": ("ripgrep", "fd-find")}


def test_meta_named_parameters_are_validated_as_operation_parameters():
    kwargs = validate_operation_parameters(
        meta_named_operation,
        "sample.meta_named_operation",
        {"name": "label", "env": "production"},
    )
    assert kwargs == {"name": "label", "env": "production"}


# ---------------------------------------------------------------------------
# validate_operation_parameters: rejected values
# ---------------------------------------------------------------------------


def test_operation_without_parameters_is_rejected():
    with pytest.raises(OperationValidationError) as excinfo:
        validate_operation_parameters(
            no_parameters_operation, "sample.no_parameters_operation", {}
        )
    message = str(excinfo.value)
    assert "no ctx parameter" in message
    assert "async signature" in message


def test_unknown_parameter_is_rejected_without_echoing_value():
    with pytest.raises(OperationValidationError) as excinfo:
        validate_operation_parameters(
            sample_operation,
            "sample.sample_operation",
            {"package": "x", "bogus": "supersecret"},
        )
    message = str(excinfo.value)
    assert "unknown parameter 'bogus'" in message
    assert "accepted parameters:" in message
    assert "package" in message
    assert "supersecret" not in message


def test_missing_required_parameter_is_rejected():
    with pytest.raises(OperationValidationError) as excinfo:
        validate_operation_parameters(sample_operation, "sample.sample_operation", {})
    message = str(excinfo.value)
    assert "invalid parameters for operation sample.sample_operation" in message
    assert "package" in message


def test_invalid_boolean_is_rejected_without_echoing_value():
    with pytest.raises(OperationValidationError) as excinfo:
        validate_operation_parameters(
            sample_operation,
            "sample.sample_operation",
            {"package": "x", "enabled": "supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid boolean value for parameter 'enabled'" in message
    assert "supersecret" not in message


def test_invalid_integer_is_rejected_without_echoing_value():
    with pytest.raises(OperationValidationError) as excinfo:
        validate_operation_parameters(
            sample_operation,
            "sample.sample_operation",
            {"package": "x", "count": "supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid integer value for parameter 'count'" in message
    assert "supersecret" not in message


def test_invalid_number_is_rejected_without_echoing_value():
    with pytest.raises(OperationValidationError) as excinfo:
        validate_operation_parameters(
            sample_operation,
            "sample.sample_operation",
            {"package": "x", "ratio": "supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid number value for parameter 'ratio'" in message
    assert "supersecret" not in message


def test_invalid_literal_is_rejected_without_echoing_value():
    with pytest.raises(OperationValidationError) as excinfo:
        validate_operation_parameters(
            sample_operation,
            "sample.sample_operation",
            {"package": "x", "mode": "supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid value for parameter 'mode'" in message
    assert "supersecret" not in message
    assert "'system'" in message and "'user'" in message


# ---------------------------------------------------------------------------
# tuple/sequence parameters
# ---------------------------------------------------------------------------


def test_list_parameter_from_comma_separated_value_is_tuple():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {"tags": "a,b,c"},
    )
    assert kwargs == {"tags": ("a", "b", "c")}
    assert type(kwargs["tags"]) is tuple


def test_list_parameter_from_repeated_keys_is_tuple():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        [("tags", "a"), ("tags", "b")],
    )
    assert kwargs == {"tags": ("a", "b")}


def test_list_parameter_combines_delimited_and_repeated_values():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        [("tags", "a,b"), ("tags", "c")],
    )
    assert kwargs == {"tags": ("a", "b", "c")}


def test_list_parameter_supports_escaped_comma_and_backslash():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {"tags": r"a\,b,c\\d"},
    )
    assert kwargs == {"tags": ("a,b", "c\\d")}


def test_empty_list_and_tuple_parameters_become_empty_tuples():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {"tags": "", "many": ""},
    )
    assert kwargs == {"tags": (), "many": ()}


def test_list_parameter_supports_json_array_literal():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {"tags": '["a,b", "c"]', "ports": "[80, 443]"},
    )
    assert kwargs == {"tags": ("a,b", "c"), "ports": (80, 443)}


def test_invalid_json_like_value_falls_back_to_delimited_elements():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {"tags": "[a]"},
    )
    assert kwargs == {"tags": ("[a]",)}


def test_list_elements_are_coerced_to_element_annotation():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {
            "tags": "a",
            "ports": "80,443",
            "seq": "true,false",
            "it": "1,2,3",
        },
    )
    assert kwargs == {
        "tags": ("a",),
        "ports": (80, 443),
        "seq": (True, False),
        "it": (1, 2, 3),
    }
    assert type(kwargs["ports"][0]) is int


def test_invalid_list_element_reports_error_without_echoing_value():
    with pytest.raises(OperationValidationError) as excinfo:
        validate_operation_parameters(
            collection_operation,
            "sample.collection_operation",
            {"tags": "a", "ports": "80,supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid integer value for parameter 'ports'" in message
    assert "supersecret" not in message


def test_tuple_parameter_from_comma_and_repeated_values():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        [("tags", "a"), ("many", "x,y"), ("many", "z")],
    )
    assert kwargs == {"tags": ("a",), "many": ("x", "y", "z")}


def test_fixed_tuple_coerces_each_position():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {"tags": "a", "pair": "label,7"},
    )
    assert kwargs == {"tags": ("a",), "pair": ("label", 7)}
    assert type(kwargs["pair"][1]) is int


def test_fixed_tuple_wrong_length_reports_error_without_echoing_value():
    with pytest.raises(OperationValidationError) as excinfo:
        validate_operation_parameters(
            collection_operation,
            "sample.collection_operation",
            {"tags": "a", "pair": "label,7,supersecret"},
        )
    message = str(excinfo.value)
    assert "invalid number of values for parameter 'pair'" in message
    assert "expected 2" in message
    assert "supersecret" not in message


def test_union_with_str_keeps_single_value_as_str():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {"tags": "a", "mixed": "nginx", "mixed_tuple": "web"},
    )
    assert kwargs == {"tags": ("a",), "mixed": "nginx", "mixed_tuple": "web"}


def test_union_with_str_builds_tuple_for_comma_or_repeat():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        [
            ("tags", "a"),
            ("mixed", "nginx,apache"),
            ("mixed_tuple", "one"),
            ("mixed_tuple", "two"),
        ],
    )
    assert kwargs["mixed"] == ("nginx", "apache")
    assert kwargs["mixed_tuple"] == ("one", "two")


def test_repeated_scalar_stays_last_wins():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        [("tags", "a"), ("scalar", "first"), ("scalar", "second")],
    )
    assert kwargs == {"tags": ("a",), "scalar": "second"}


def test_mutable_sequence_and_collection_annotations_become_tuples():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {"tags": "a", "mutable": "1,2", "items": "x,y"},
    )
    assert kwargs == {"tags": ("a",), "mutable": (1, 2), "items": ("x", "y")}
    assert type(kwargs["mutable"][0]) is int


def test_json_array_literal_coerces_tuple_and_fixed_tuple_elements():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {
            "tags": "a",
            "pair": '["label", 7]',
            "many": '["x", "y"]',
        },
    )
    assert kwargs == {
        "tags": ("a",),
        "pair": ("label", 7),
        "many": ("x", "y"),
    }


def test_union_with_non_str_scalar_keeps_comma_free_value_scalar():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {"tags": "a", "int_or_list": "3"},
    )
    assert kwargs == {"tags": ("a",), "int_or_list": 3}
    assert type(kwargs["int_or_list"]) is int


def test_union_with_non_str_scalar_uses_tuple_for_commas_or_repeats():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        [("tags", "a"), ("int_or_list", "3,4")],
    )
    assert kwargs["int_or_list"] == (3, 4)
    repeated = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        [("tags", "a"), ("int_or_list", "3"), ("int_or_list", "4")],
    )
    assert repeated["int_or_list"] == (3, 4)


def test_empty_value_for_union_with_str_stays_empty_string():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {"tags": "a", "mixed": "", "mixed_tuple": ""},
    )
    assert kwargs == {"tags": ("a",), "mixed": "", "mixed_tuple": ""}


def test_unresolvable_annotation_does_not_discard_other_sequence_hints():
    namespace = {"__name__": "sample_op_hints"}
    exec(
        "from __future__ import annotations\n"
        "async def mixed_hint_operation(ctx, missing: MissingType = None, "
        "tags: list[str] | None = None):\n"
        "    if False:\n"
        "        yield None\n",
        namespace,
    )
    operation = namespace["mixed_hint_operation"]
    kwargs = validate_operation_parameters(
        operation, "sample.mixed_hint_operation", {"tags": "a,b"}
    )
    assert kwargs == {"tags": ("a", "b")}


def test_validated_kwargs_are_hashable_for_operation_request():
    kwargs = validate_operation_parameters(
        collection_operation,
        "sample.collection_operation",
        {"tags": "a,b", "ports": "80,443", "pair": "x,1"},
    )
    assert hash(tuple(sorted(kwargs.items())))


# ---------------------------------------------------------------------------
# make_operation_deploy
# ---------------------------------------------------------------------------


def test_make_operation_deploy_yields_one_equal_request_per_host():
    from reemote.modules.cargo import packages

    kwargs = {"packages": "ripgrep", "present": True}
    deploy = make_operation_deploy(packages, kwargs)
    first = list(deploy(object()))
    second = list(deploy(object()))
    assert len(first) == 1
    request = first[0]
    assert isinstance(request, OperationRequest)
    assert request.func is packages
    assert request.kwargs == kwargs
    assert first == second


def test_make_operation_deploy_forwards_meta_named_kwargs_verbatim():
    kwargs = {"name": "label", "env": "production"}
    request = next(iter(make_operation_deploy(meta_named_operation, kwargs)(None)))
    assert request.func is meta_named_operation
    assert request.kwargs == kwargs
    # The operation parameters were not swallowed as request meta-parameters.
    assert request.name == ""
    assert request.env == ()


def test_make_operation_deploy_uses_display_name_without_echoing_kwargs():
    from reemote.modules.cargo import packages

    deploy = make_operation_deploy(
        packages,
        {"packages": "supersecret", "present": True},
        "cargo.packages",
    )
    request = next(iter(deploy(None)))
    assert request.name == "cargo.packages"
    assert "supersecret" not in request.name
    assert list(deploy(object())) == [request]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("cargo.Packages", "cargo.packages"),
        ("cargo.CacheClean", "cargo.cache_clean"),
        ("apt.update", "apt.update"),
        ("Packages", "Packages"),
    ],
)
def test_operation_display_name_normalizes_operation_part(name, expected):
    assert operation_display_name(name) == expected
