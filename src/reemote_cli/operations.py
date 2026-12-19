# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Reemote operation resolution and parameter validation for ``operation``.

``reemote operation INVENTORY MODULE.OPERATION [-D KEY=VALUE ...]`` runs one
reemote operation on every inventory host. The operation is named by its
reemote module and function -- ``cargo.Packages`` resolves
``reemote.modules.cargo.packages`` (the operation functions are snake_case;
a CamelCase/PascalCase spelling falls back to snake_case when the exact name
is not itself an operation) -- and the ``-D`` overrides become that operation's
keyword arguments after the driver-supplied ``ctx`` parameter.

Resolution and parameter validation happen before any host is materialized or
connected: a malformed name, unknown module or operation, non-operation
attribute, unknown parameter, missing required parameter or unconvertible value
raises :class:`OperationValidationError`.

Coercion uses the shared rules in :mod:`reemote_cli.parameters` with one
operation-specific difference: every sequence result is built as a tuple,
because reemote's ``OperationRequest`` requires hashable keyword arguments
(``packages=("ripgrep",)``, never ``packages=["ripgrep"]``). A single
comma-free value for a union with a scalar alternative (such as
``str | list[str] | tuple[str, ...] | None``) stays that scalar.
"""

import importlib
import inspect
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from reemote import OperationRequest

from reemote_cli.errors import OperationValidationError
from reemote_cli.parameters import resolve_type_hints, validate_parameters


def resolve_operation(name: str) -> Callable:
    """Resolve ``MODULE.OPERATION`` (for example ``cargo.Packages``) to a callable.

    The module is looked up under ``reemote.modules``. Exact attribute lookup
    is tried first, then a CamelCase-to-snake_case spelling (``Packages`` ->
    ``packages``, ``CacheClean`` -> ``cache_clean``). The resolved object must
    be an async generator function whose first parameter can receive reemote's
    ``OpContext`` positionally; anything else raises
    :class:`OperationValidationError`.
    """
    module_name, separator, operation_name = name.partition(".")
    if (
        not separator
        or not module_name
        or not operation_name
        or "." in operation_name
        or not module_name.isidentifier()
        or not operation_name.isidentifier()
    ):
        raise OperationValidationError(
            f"invalid operation name {name!r}: expected MODULE.OPERATION, for "
            "example cargo.Packages"
        )
    try:
        module = importlib.import_module(f"reemote.modules.{module_name}")
    except ModuleNotFoundError as exc:
        raise OperationValidationError(
            f"unknown reemote operation module {module_name!r} in {name!r}"
        ) from exc

    candidates: list[str] = []
    if hasattr(module, operation_name):
        candidates.append(operation_name)
    snake_name = _to_snake_case(operation_name)
    if snake_name != operation_name and hasattr(module, snake_name):
        candidates.append(snake_name)
    for candidate in candidates:
        operation = getattr(module, candidate)
        if _is_operation(operation):
            return operation
    if candidates:
        raise OperationValidationError(
            f"{name!r} is not a reemote operation: expected an async generator "
            "function taking OpContext as its first parameter, like async def "
            "packages(ctx: OpContext, ...)"
        )
    raise OperationValidationError(
        f"no operation named {operation_name!r} in reemote module "
        f"{module_name!r}"
    )


def validate_operation_parameters(
    operation: Callable,
    name: str,
    overrides: Mapping[str, str] | Iterable[tuple[str, str]],
) -> dict[str, Any]:
    """Validate ``overrides`` against the operation's signature.

    ``overrides`` may be a mapping (one value per key) or an iterable of
    ``(key, raw_value)`` pairs preserving repeated ``-D`` occurrences. Returns a
    new kwargs dictionary in first-key order, with scalar values coerced to the
    parameter's annotated type and every list/tuple value built as a tuple so
    the resulting reemote ``OperationRequest`` stays hashable. Validation fails
    before any host is contacted.
    """
    try:
        signature = inspect.signature(operation)
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(
            f"cannot inspect the signature of {name!r}: {exc}"
        ) from exc
    hints = resolve_type_hints(operation, signature)
    return validate_parameters(
        signature,
        hints,
        overrides,
        error_cls=OperationValidationError,
        subject="operation",
        display_name=name,
        first_parameter="ctx",
        first_context="async",
        tuple_sequences=True,
    )


def operation_display_name(name: str) -> str:
    """Normalize ``MODULE.OPERATION`` for display (``cargo.Packages`` ->
    ``cargo.packages``).

    Only the module/operation name is shown -- never the ``-D`` parameter
    values, which may be secrets.
    """
    module_name, separator, operation_name = name.partition(".")
    if not separator:
        return name
    return f"{module_name}.{_to_snake_case(operation_name)}"


def make_operation_deploy(
    operation: Callable,
    kwargs: Mapping[str, Any],
    name: str | None = None,
) -> Callable:
    """Return a one-request deploy generator for ``reemote.run``.

    The request is built with :class:`reemote.OperationRequest` directly
    rather than :func:`reemote.op` so every ``-D`` parameter is forwarded to
    the operation verbatim: ``op()`` reserves ``name``/``sudo``/``su``/``doas``/
    ``env``/``when`` as request meta-parameters and would swallow a parameter
    of that name. ``name`` sets the request's display name (for example
    ``cargo.packages``), falling back to the operation function's own name
    when omitted. Every host's generator yields the same request value in both
    phases, so reemote's determinism guard holds.
    """
    request_kwargs = dict(kwargs)
    request_name = name or ""

    def deploy(host):
        yield OperationRequest(
            func=operation, kwargs=dict(request_kwargs), name=request_name
        )

    return deploy


def _to_snake_case(name: str) -> str:
    """Convert a CamelCase/PascalCase name to snake_case."""
    first = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", first).lower()


def _is_operation(candidate: object) -> bool:
    """Whether ``candidate`` is an async generator taking a positional context."""
    if not inspect.isasyncgenfunction(candidate):
        return False
    try:
        parameters = list(inspect.signature(candidate).parameters.values())
    except (TypeError, ValueError):
        return False
    if not parameters:
        return False
    return parameters[0].kind in (
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
    )
