# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Deploy-callable validation.

The ``wave`` and ``local`` actions share this low-level validator, which checks
the deploy callable they produce against the deploy signature before any host
is contacted:

    def deploy(host: Host) -> Generator[StageItem, Any]:

Validation uses the :mod:`collections.abc` ABCs: the object must be an
instance of :class:`collections.abc.Callable`, its signature must bind exactly
one positional parameter (the host), and a return annotation -- when present
-- must resolve to a :class:`collections.abc.Generator`. Annotation checks are
lenient about spelling (``typing.Generator`` and bare strings both count) and
about absence: an unannotated callable is accepted, and the runtime contract
"the body yields stage items" stays with reemote's driver, which raises
``DeployRequestError`` on a body that breaks it. The shared wave loader applies
the stricter synchronous generator and ``Host`` / ``Generator[StageItem, Any]``
checks and wraps failures as ``WaveValidationError``.
"""

import functools
import inspect
import re
from collections.abc import Callable, Generator
from pathlib import Path
from typing import get_origin

from reemote_cli.errors import DeployValidationError

# A string (PEP 563 / unresolvable) return annotation is accepted when it
# names Generator: a bare or module-qualified spelling, with or without a
# generic parameter list. ``AsyncGenerator`` does not match -- the regex
# anchors the bare name -- and neither does any other type.
_GENERATOR_ANNOTATION = re.compile(r"^(?:[\w\.]+\.)?Generator(?:\s*\[|\s*$)")

# Parameter kinds that break the deploy shape, together with the
# exactly-one-parameter rule above: the signature must accept exactly one
# positional argument (the host), so a *args, **kwargs or keyword-only
# parameter is refused at validation time.
_BAD_PARAMETER_KINDS = (
    inspect.Parameter.VAR_POSITIONAL,
    inspect.Parameter.VAR_KEYWORD,
    inspect.Parameter.KEYWORD_ONLY,
)


def _hook_sync_targets(hook: object) -> list[object]:
    """Return the callables that actually run when ``hook`` is called.

    ``inspect.iscoroutinefunction`` and friends do not see through callable
    objects, ``functools.partial`` wrappers, method descriptors, or
    ``functools.wraps`` ``__wrapped__`` chains, so unwrap and follow those
    shapes. A class hook is invoked through its constructor rather than the
    instance ``__call__``, so a class is checked via its metaclass call,
    ``__init__`` and ``__new__``; an instance is also checked via its type's
    ``__call__`` recursively so nested callable attributes are inspected.
    """
    targets: list[object] = []
    seen: set[int] = set()

    def visit(target: object) -> None:
        if id(target) in seen:
            return
        seen.add(id(target))
        wrapped = getattr(target, "__wrapped__", None)
        if wrapped is not None and wrapped is not target:
            visit(wrapped)
        if isinstance(target, functools.partial):
            visit(target.func)
            return
        if isinstance(target, (staticmethod, classmethod)):
            visit(target.__func__)
            return
        if inspect.isclass(target):
            for candidate in (
                type(target).__call__,
                getattr(target, "__init__", None),
                getattr(target, "__new__", None),
            ):
                if candidate is not None:
                    visit(candidate)
            return
        targets.append(target)
        if not inspect.isroutine(target):
            call = getattr(type(target), "__call__", None)
            if call is not None:
                visit(call)

    visit(hook)
    return targets


def validate_deploy_callable(
    deploy: object,
    function_name: str,
    path: str | Path,
    *,
    example: str = (
        "def deploy(host: Host) -> Generator[StageItem, Any]:"
    ),
) -> None:
    """Check that ``deploy`` has the deploy signature, or refuse it.

    The rules, in order: the object must be a :class:`collections.abc.Callable`
    instance; its signature must consist of exactly one positional parameter
    (the host) -- any additional parameter, defaulted or not, and
    ``*args``/``**kwargs``/keyword-only parameters all fail, and binding a
    stand-in host re-checks the arity for callables whose signature is not a
    plain function's; and a return annotation, when present and resolvable,
    must be a :class:`collections.abc.Generator`.
    """
    # The ABC check, not ``callable()``: an instance of a class with
    # ``__call__`` passes just like a plain function.
    if not isinstance(deploy, Callable):
        raise DeployValidationError(
            f"{function_name!r} in {path} is not callable (a "
            f"{type(deploy).__name__}); a deploy is a callable taking exactly "
            f"one positional parameter, like {example}"
        )
    try:
        signature = inspect.signature(deploy)
    except (TypeError, ValueError) as exc:
        raise DeployValidationError(
            f"cannot inspect the signature of {function_name!r} in {path}: {exc}"
        ) from exc

    parameters = list(signature.parameters.values())
    if (
        len(parameters) != 1
        or parameters[0].kind in _BAD_PARAMETER_KINDS
    ):
        raise DeployValidationError(
            f"{function_name!r} in {path} must take exactly one positional "
            f"parameter (the host), got signature {signature}; write "
            f"{example}"
        )
    try:
        # Binding proves the callable accepts one positional argument without
        # evaluating any annotation: any stand-in object works.
        signature.bind(_StandInHost())
    except TypeError as exc:
        raise DeployValidationError(
            f"{function_name!r} in {path} cannot be called with one positional "
            f"argument (the host): {exc}"
        ) from exc

    _check_return_annotation(signature, function_name, path)


def _check_return_annotation(
    signature: inspect.Signature, function_name: str, path: str | Path
) -> None:
    """Refuse a return annotation that is not a Generator, if there is one.

    ``typing.Generator[...]`` and ``collections.abc.Generator`` resolve through
    ``get_origin`` to the same ABC and pass by subclass check; a bare ABC
    passes as itself. Annotations Python could not evaluate (PEP 563 strings,
    PEP 649 forward references) are matched by name on their string form, so
    ``"Generator"`` and ``"Generator[StageItem, Any]"`` still count -- while
    any other annotation (``int``, ``AsyncGenerator``, ``str``) is refused. A
    annotation passes: the generator contract is enforced at run time by
    reemote's driver.
    """
    annotation = signature.return_annotation
    if annotation is inspect.Signature.empty:
        return
    if _resolves_to_generator(annotation):
        return
    raise DeployValidationError(
        f"{function_name!r} in {path} must return a Generator of stage items "
        "(-> Generator[StageItem, Any]), got the "
        f"return annotation {annotation!r}"
    )


def _resolves_to_generator(annotation: object) -> bool:
    """Whether ``annotation`` names a :class:`collections.abc.Generator`."""
    try:
        origin = get_origin(annotation) or annotation
    except Exception:
        origin = None
    if isinstance(origin, type) and issubclass(origin, Generator):
        return True
    # Unresolvable annotations surface as strings or ForwardRef objects whose
    # ``str`` form is the original spelling; match the Generator name there.
    text = origin if isinstance(origin, str) else str(annotation)
    return bool(_GENERATOR_ANNOTATION.match(text.strip()))


class _StandInHost:
    """Stand-in host object used only to prove a deploy binds with one argument."""
