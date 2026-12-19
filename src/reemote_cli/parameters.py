# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Shared ``-D`` parameter validation and coercion for facts and operations.

Both ``reemote fact`` (against a fact class's ``process(host, ...)``) and
``reemote operation`` (against an operation function's ``(ctx, ...)``) turn
raw ``-D KEY=VALUE`` strings into keyword arguments of a Python callable. The
callable has a driver-supplied first parameter (``host`` or ``ctx``); every
other parameter is inferable from its signature and annotations, so the shared
rules live here:

- scalar annotations: ``bool`` accepts true/false-style spellings, ``int``
  and ``float`` are parsed, ``Literal`` values are checked, ``str`` /
  unannotated / ``Any`` / mapping / ambiguous unions stay raw;
- list/tuple/sequence annotations (including ``Sequence``/``Iterable``/
  ``MutableSequence``/``Collection`` and optionals of them) accept
  comma-separated values with ``\\,`` and ``\\\\`` escapes, repeated ``-D``
  occurrences, or a JSON array literal; elements are coerced against the
  element annotation (or each position of a fixed tuple);
- a union with a scalar alternative keeps a single comma-free value as that
  scalar and uses the sequence otherwise;
- ``tuple_sequences=True`` (used by operations, whose ``OperationRequest``
  kwargs must be hashable) builds tuples even for list/sequence annotations;
- error messages name the parameter but never echo its value, which may be a
  secret.
"""

import inspect
import json
import types
import typing
from collections.abc import (
    Collection,
    Iterable,
    Mapping,
    MutableSequence,
    Sequence,
)
from typing import Any, Literal

from reemote_cli.overrides import split_elements

_TRUE_STRINGS = frozenset({"true", "t", "yes", "y", "on", "1"})
_FALSE_STRINGS = frozenset({"false", "f", "no", "n", "off", "0"})
_LIST_ORIGINS = (list, Sequence, MutableSequence, Iterable, Collection)


def override_items(
    overrides: Mapping[str, str] | Iterable[tuple[str, str]],
) -> list[tuple[str, str]]:
    """Normalize a mapping or repeated ``(key, raw)`` pairs to an item list."""
    if isinstance(overrides, Mapping):
        return list(overrides.items())
    return list(overrides)


def resolve_type_hints(
    target: object,
    signature: inspect.Signature,
    localns: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve ``target`` annotations, keeping the hints that do resolve.

    ``typing.get_type_hints`` fails the whole call when one annotation is
    unresolvable (for example a ``TYPE_CHECKING``-only name under PEP 563).
    Fall back to resolving each parameter annotation on its own so one bad
    annotation does not discard list/tuple hints for the other parameters.
    """
    try:
        return typing.get_type_hints(target)
    except Exception:
        pass
    func = getattr(target, "__func__", target)
    globalns = getattr(func, "__globals__", {})
    hints: dict[str, Any] = {}
    for name, parameter in signature.parameters.items():
        if parameter.annotation is inspect.Parameter.empty:
            continue
        holder = types.SimpleNamespace(
            __annotations__={name: parameter.annotation},
            __globals__=globalns,
        )
        try:
            hints.update(typing.get_type_hints(holder, localns=localns or {}))
        except Exception:
            continue
    return hints


def validate_parameters(
    signature: inspect.Signature,
    hints: Mapping[str, Any],
    overrides: Mapping[str, str] | Iterable[tuple[str, str]],
    *,
    error_cls: type[Exception],
    subject: str,
    display_name: str,
    first_parameter: str,
    first_context: str,
    tuple_sequences: bool = False,
) -> dict[str, Any]:
    """Validate and coerce ``overrides`` as kwargs of a callable signature.

    The first parameter of ``signature`` is supplied by the driver (the fact's
    host or the operation's ``ctx``) and cannot be overridden with ``-D``.
    Returns a new kwargs dictionary in first-key order; a repeated scalar key
    is last-wins, while list/tuple keys accumulate every ``-D`` occurrence in
    CLI order. Raises ``error_cls`` for an unknown or missing parameter, a
    value that cannot be coerced, or an unbound required parameter.
    """
    parameters = list(signature.parameters.values())
    if not parameters:
        raise error_cls(
            f"{subject} {display_name!r} has no {first_parameter} parameter "
            f"in its {first_context} signature"
        )
    accepted = {parameter.name: parameter for parameter in parameters[1:]}
    accepts_extra = any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters[1:]
    )

    grouped: dict[str, list[str]] = {}
    for key, raw in override_items(overrides):
        grouped.setdefault(key, []).append(raw)

    kwargs: dict[str, Any] = {}
    for key, raws in grouped.items():
        parameter = accepted.get(key)
        if parameter is None and not accepts_extra:
            names = ", ".join(accepted) or "(none)"
            raise error_cls(
                f"unknown parameter {key!r} for {subject} {display_name}; "
                f"accepted parameters: {names}"
            )
        if parameter is not None:
            annotation = hints.get(key, parameter.annotation)
            kwargs[key] = coerce_values(
                key,
                raws,
                annotation,
                error_cls=error_cls,
                tuple_sequences=tuple_sequences,
            )
        else:
            kwargs[key] = raws[-1]

    try:
        # Binding proves required parameters are present and no keyword-only
        # parameter was missed; the driver-supplied first argument is a
        # stand-in and is never evaluated.
        signature.bind(_DriverStandIn(), **kwargs)
    except TypeError as exc:
        raise error_cls(
            f"invalid parameters for {subject} {display_name} "
            f"(signature {signature}): {exc}"
        ) from exc
    return kwargs


def coerce_values(
    key: str,
    raws: list[str],
    annotation: object,
    *,
    error_cls: type[Exception],
    tuple_sequences: bool = False,
) -> Any:
    """Coerce all raw occurrences of one key according to ``annotation``.

    Scalar/unannotated/``Any`` parameters keep last-wins semantics. Sequence
    annotations accumulate every occurrence; a single occurrence may be
    comma-separated (with escapes) or a JSON array literal. With
    ``tuple_sequences`` true every sequence result is a tuple.
    """
    spec = _sequence_spec(annotation)
    if spec is None:
        return _coerce(key, raws[-1], annotation, error_cls=error_cls)
    kind, element_args, scalars = spec
    if scalars and len(raws) == 1:
        elements, explicit_sequence = _decode_occurrence(raws[0])
        if not explicit_sequence:
            # A comma-free value for str | list[str] is the string spelling,
            # and int | list[int] keeps its scalar alternative too.
            return _coerce_scalar_alternative(
                key, raws[0], scalars, error_cls=error_cls
            )
        return _build_sequence(
            key,
            elements,
            kind,
            element_args,
            error_cls=error_cls,
            tuple_sequences=tuple_sequences,
        )
    elements: list[str] = []
    for raw in raws:
        decoded, _ = _decode_occurrence(raw)
        elements.extend(decoded)
    return _build_sequence(
        key,
        elements,
        kind,
        element_args,
        error_cls=error_cls,
        tuple_sequences=tuple_sequences,
    )


def _coerce_scalar_alternative(
    key: str,
    raw: str,
    scalars: tuple[Any, ...],
    *,
    error_cls: type[Exception],
) -> Any:
    """Coerce ``raw`` against the scalar members of a sequence union."""
    if len(scalars) == 1:
        return _coerce(key, raw, scalars[0], error_cls=error_cls)
    if any(annotation is str for annotation in scalars):
        return raw
    last_error: Exception | None = None
    for annotation in scalars:
        try:
            return _coerce(key, raw, annotation, error_cls=error_cls)
        except error_cls as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    return raw


def _single_sequence_spec(
    annotation: object,
) -> tuple[str, tuple[Any, ...]] | None:
    """Return ``("list"|"tuple", element_args)`` for a sequence annotation."""
    origin = typing.get_origin(annotation)
    if origin is tuple:
        return "tuple", typing.get_args(annotation)
    if any(origin is candidate for candidate in _LIST_ORIGINS):
        return "list", typing.get_args(annotation)
    if annotation is tuple:
        return "tuple", ()
    if any(annotation is candidate for candidate in _LIST_ORIGINS):
        return "list", ()
    return None


def _sequence_spec(
    annotation: object,
) -> tuple[str, tuple[Any, ...], tuple[Any, ...]] | None:
    """Return ``(kind, element_args, scalars)`` for a sequence annotation.

    Optionals and unions are unwrapped: if a union contains a sequence member,
    the sequence kind is selected and ``scalars`` lists the non-sequence
    non-None members so a single comma-free value can stay that scalar
    (``str``, ``int``, ...). A pure sequence annotation has no scalar members.
    """
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin in (typing.Union, types.UnionType):
        non_none = [arg for arg in args if arg is not type(None)]
        specs: list[tuple[str, tuple[Any, ...]]] = []
        scalars: list[Any] = []
        for member in non_none:
            spec = _single_sequence_spec(member)
            if spec is None:
                scalars.append(member)
            else:
                specs.append(spec)
        if not specs:
            return None
        chosen = next(
            (spec for spec in specs if spec[0] == "list"), specs[0]
        )
        return chosen[0], chosen[1], tuple(scalars)
    spec = _single_sequence_spec(annotation)
    if spec is None:
        return None
    return spec[0], spec[1], ()


def _decode_occurrence(raw: str) -> tuple[list[str], bool]:
    """Decode one ``-D`` value into element strings and an explicit-list flag.

    A valid JSON array literal is decoded element-wise; otherwise the value is
    split on unescaped commas (``\\,`` and ``\\\\`` are unescaped). The
    flag is true when the spelling explicitly denotes a sequence (JSON array or
    at least one comma), which lets unions containing ``str`` distinguish a
    scalar string from a list.
    """
    stripped = raw.strip()
    if stripped.startswith("[") and stripped.endswith("]"):
        try:
            decoded = json.loads(stripped)
        except json.JSONDecodeError:
            pass
        else:
            if isinstance(decoded, list):
                return [_json_element_text(item) for item in decoded], True
    elements = split_elements(raw)
    return elements, len(elements) > 1


def _json_element_text(item: object) -> str:
    """Render one JSON list element as the raw string _coerce expects."""
    if isinstance(item, str):
        return item
    return json.dumps(item)


def _build_sequence(
    key: str,
    elements: list[str],
    kind: str,
    args: tuple[Any, ...],
    *,
    error_cls: type[Exception],
    tuple_sequences: bool = False,
) -> Any:
    """Coerce element strings and build a list or tuple for ``kind``."""
    if kind == "tuple":
        if not args:
            coerced = list(elements)
        elif len(args) == 2 and args[1] is Ellipsis:
            coerced = [
                _coerce(key, element, args[0], error_cls=error_cls)
                for element in elements
            ]
        else:
            if len(elements) != len(args):
                raise error_cls(
                    f"invalid number of values for parameter {key!r}: expected "
                    f"{len(args)}"
                )
            coerced = [
                _coerce(key, element, annotation, error_cls=error_cls)
                for element, annotation in zip(elements, args)
            ]
        return tuple(coerced)
    if not args:
        coerced = list(elements)
    else:
        item_annotation = args[0] if len(args) == 1 else Any
        coerced = [
            _coerce(key, element, item_annotation, error_cls=error_cls)
            for element in elements
        ]
    return tuple(coerced) if tuple_sequences else coerced


def _coerce(
    key: str,
    raw: str,
    annotation: object,
    *,
    error_cls: type[Exception],
) -> Any:
    """Coerce one raw scalar string to ``annotation``, or refuse it.

    Unannotated, ``Any``, ``str`` and ambiguous union parameters stay raw;
    ``bool``/``int``/``float`` accept their natural string spellings and
    ``Literal`` is checked against its allowed values. Error messages never
    include ``raw``, which may be a secret.
    """
    if annotation in (inspect.Parameter.empty, Any, str):
        return raw
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)

    if origin in (typing.Union, types.UnionType):
        non_none = [arg for arg in args if arg is not type(None)]
        if len(non_none) == 1:
            return _coerce(key, raw, non_none[0], error_cls=error_cls)
        # A union that admits str accepts the raw spelling as-is (for example
        # int | str ports); other unions keep the raw string too.
        return raw

    if annotation is bool:
        lowered = raw.strip().lower()
        if lowered in _TRUE_STRINGS:
            return True
        if lowered in _FALSE_STRINGS:
            return False
        raise error_cls(
            f"invalid boolean value for parameter {key!r}: use true or false"
        )
    if annotation is int:
        try:
            return int(raw)
        except ValueError as exc:
            raise error_cls(
                f"invalid integer value for parameter {key!r}"
            ) from exc
    if annotation is float:
        try:
            return float(raw)
        except ValueError as exc:
            raise error_cls(
                f"invalid number value for parameter {key!r}"
            ) from exc
    if origin is Literal:
        for option in args:
            if raw == str(option):
                return option
        options = [str(option) for option in args]
        raise error_cls(
            f"invalid value for parameter {key!r}: expected one of "
            f"{', '.join(repr(option) for option in options)}"
        )
    return raw


class _DriverStandIn:
    """Stand-in for the driver-supplied first argument (host or ctx)."""
