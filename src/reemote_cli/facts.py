# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Reemote fact resolution and parameter validation for the ``fact`` action.

``reemote fact INVENTORY MODULE.FACT [-D KEY=VALUE ...]`` gathers one fact on
every inventory host through ``reemote.gather_fact``. The fact is named by its
reemote module and class -- ``cargo.CargoPackages`` resolves
``reemote.modules.cargo.CargoPackages`` -- and the ``-D`` overrides become that
fact's keyword arguments to ``process(host, ...)``.

Resolution and parameter validation happen before any host is materialized or
connected: a malformed name, unknown module or class, non-fact class, unknown
parameter, missing required parameter or unconvertible value raises
:class:`FactValidationError`.

``-D`` values arrive from :mod:`reemote_cli.cli` as raw strings (with every
occurrence of a repeated key preserved). Since facts have Python signatures
rather than a pydantic role model, annotations are honoured by the shared
coercion in :mod:`reemote_cli.parameters`: ``bool`` accepts true/false-style
spellings, ``int`` and ``float`` are parsed, and ``Literal`` values are
checked; ``str`` (and any unannotated or union-including-``str`` scalar
parameter) passes through unchanged.

List and tuple parameters (including ``Sequence``/``Iterable``/
``MutableSequence``/``Collection`` annotations and optionals of them) accept
comma-separated values -- with ``\\,`` and ``\\\\`` escapes -- repeated
``-D KEY=VALUE`` occurrences, or a JSON array literal; repeated occurrences
append left-to-right. A single comma-free value for a union with a scalar
member (for example ``str | list[str]`` or ``int | list[int]``) stays that
scalar, while a pure list/tuple parameter always becomes a list/tuple.
``KEY=`` yields an empty collection for pure list/tuple parameters. Element
values are coerced against the element annotation (``list[int]``,
``tuple[str, ...]``, fixed tuples, ...). Error messages name the parameter but
never echo its value, which may be a secret.
"""

import importlib
import inspect
from collections.abc import Iterable, Mapping
from typing import Any

from reemote_cli.errors import FactValidationError
from reemote_cli.parameters import resolve_type_hints, validate_parameters


def resolve_fact(name: str) -> type:
    """Resolve ``MODULE.FACT`` (for example ``cargo.CargoPackages``) to a class.

    The module is looked up under ``reemote.modules``. The attribute must be a
    class exposing a callable ``process`` method; anything else raises
    :class:`FactValidationError`.
    """
    module_name, separator, class_name = name.partition(".")
    if (
        not separator
        or not module_name
        or not class_name
        or "." in class_name
        or not module_name.isidentifier()
        or not class_name.isidentifier()
    ):
        raise FactValidationError(
            f"invalid fact name {name!r}: expected MODULE.FACT, for example "
            "cargo.CargoPackages"
        )
    try:
        module = importlib.import_module(f"reemote.modules.{module_name}")
    except ModuleNotFoundError as exc:
        raise FactValidationError(
            f"unknown reemote fact module {module_name!r} in {name!r}"
        ) from exc
    fact_cls = getattr(module, class_name, None)
    if fact_cls is None:
        raise FactValidationError(
            f"no fact named {class_name!r} in reemote module {module_name!r}"
        )
    if not inspect.isclass(fact_cls) or not callable(
        getattr(fact_cls, "process", None)
    ):
        raise FactValidationError(
            f"{name!r} is not a reemote fact: expected a class with an async "
            "process(host, ...) method"
        )
    return fact_cls


def validate_fact_parameters(
    fact_cls: type,
    name: str,
    overrides: Mapping[str, str] | Iterable[tuple[str, str]],
) -> dict[str, Any]:
    """Validate ``overrides`` against the fact's ``process`` signature.

    ``overrides`` may be a mapping (one value per key) or an iterable of
    ``(key, raw_value)`` pairs preserving repeated ``-D`` occurrences. Returns a
    new kwargs dictionary in first-key order, with scalar values coerced to the
    parameter's annotated type and list/tuple values built from repeated
    occurrences and/or comma-separated or JSON-array elements. Validation
    fails before any host is contacted.
    """
    try:
        signature = inspect.signature(fact_cls.process)
    except (TypeError, ValueError) as exc:
        raise FactValidationError(
            f"cannot inspect the signature of {name!r}: {exc}"
        ) from exc
    hints = resolve_type_hints(
        fact_cls.process, signature, {fact_cls.__name__: fact_cls}
    )
    return validate_parameters(
        signature,
        hints,
        overrides,
        error_cls=FactValidationError,
        subject="fact",
        display_name=name,
        first_parameter="host",
        first_context="process()",
        tuple_sequences=False,
    )
