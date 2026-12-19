# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Deploy file loading and deploy-callable validation.

The CLI takes a Python file plus the name of a callable in it and turns that
into the ``deploy_func`` argument of ``reemote.run`` (or
``reemote.run_waves`` for a barrier-aware role). The file is loaded as a
module with ``importlib`` (so ``__file__`` resolves and the module's own
``sys.path`` setup runs), and the named object is validated against the deploy
signature before any host is contacted:

    def deploy(host: Host) -> Generator[OperationRequest]:

Validation uses the :mod:`collections.abc` ABCs: the object must be an
instance of :class:`collections.abc.Callable`, its signature must bind exactly
one positional parameter (the host), and a return annotation -- when present
-- must resolve to a :class:`collections.abc.Generator`. Annotation checks are
lenient about spelling (``typing.Generator`` and bare strings both count) and
about absence: an unannotated callable is accepted, and the runtime contract
"the body yields requests" stays with reemote's driver, which raises
``DeployRequestError`` on a body that breaks it. Both a plain
``Generator[OperationRequest]`` deploy and a barrier-aware role's
``Generator[StageItem]`` deploy pass.

Optional module hook
--------------------

A deploy module may define a module-level synchronous ``configure(inventory)``
or ``configure(inventory, overrides)`` callable (the name ``configure`` is
reserved in deploy modules; setting it to ``None`` or omitting it means no
hook). When present, ``load_deploy`` calls it once before looking up and
validating the named deploy callable, so the hook may resolve role variables
(``resolve_vars`` over the exact inventory the CLI loaded and the
``-D``/``--define`` overrides instead of re-reading the file itself) and
mutate module state, including (re)defining the named deploy callable.
``inventory`` is the live loaded list of entry dictionaries. ``overrides`` is
a fresh mapping of the parsed ``-D KEY=VALUE`` values -- scalar raw strings,
with list/tuple spellings decoded to Python lists/tuples, deduplicated
last-wins -- and is passed only to a two-parameter hook
(a ``configure(inventory)`` hook is valid only when no overrides were given;
supplying overrides with a one-parameter hook or with no hook at all raises
:class:`DeployValidationError` rather than silently dropping them). The hook
must be synchronous: async or generator functions, and callables, wrappers,
or classes whose effective call is async or a generator, are refused. Its
return value is ignored, and an exception raised by the hook is wrapped as
:class:`DeployLoadError` naming the file and the hook with its message
flattened to one line. The inventory is required when a hook is present.
"""

import functools
import importlib.util
import inspect
import re
import sys
from collections.abc import Callable, Generator, Mapping
from pathlib import Path
from typing import Any, get_origin

from reemote_cli.errors import DeployLoadError, DeployValidationError
from reemote_cli.overrides import decode_override_value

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


def load_deploy(
    path: str | Path,
    function_name: str,
    inventory: list[dict] | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> Callable:
    """Load the deploy callable ``function_name`` from the Python file at ``path``.

    Returns the callable, ready for ``reemote.run`` or ``reemote.run_waves``.
    Raises :class:`DeployLoadError` when the file is missing or cannot be
    loaded as Python, or when the optional ``configure`` hook raises, and
    :class:`DeployValidationError` when the hook has a bad shape or cannot
    receive the supplied ``overrides``, or when the named attribute is missing
    or not a callable with the deploy signature. If the module defines a
    ``configure(inventory)`` or ``configure(inventory, overrides)`` hook, it is
    called once before the named callable is looked up and validated (so the
    hook may define or rebind it); ``inventory`` is required when the hook is
    present, ``overrides`` is passed only to a two-parameter hook, and the
    hook's return value is ignored.
    """
    path = Path(path)
    if not path.is_file():
        raise DeployLoadError(f"deploy file does not exist: {path}")
    module = _load_module(path)
    _call_configure(module, inventory, overrides, path)
    if not hasattr(module, function_name):
        raise DeployValidationError(
            f"no callable named {function_name!r} in {path}; name the deploy "
            "function in the file as the third argument"
        )
    deploy = getattr(module, function_name)
    validate_deploy_callable(deploy, function_name, path)
    return deploy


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


def _call_configure(
    module,
    inventory: list[dict] | None,
    overrides: Mapping[str, Any] | None,
    path: Path,
) -> None:
    """Call the optional module-level ``configure`` hook, if any.

    The hook lets a deploy module wrapping a role resolve its variables from
    the inventory the CLI loaded and the ``-D``/``--define`` overrides
    (``resolve_vars`` takes the inventory list and an overrides mapping, which
    the per-host deploy callable never sees), and it runs before the named
    deploy callable is looked up and validated, so the hook may define or
    rebind it. ``configure`` is a reserved name: a non-``None`` attribute of
    that name is treated as the hook, while ``configure = None`` is the same as
    omitting it. The hook must be a synchronous callable taking one or two
    positional parameters: ``inventory`` and, optionally, ``overrides`` (a
    fresh dict copy of the supplied overrides, with scalar strings and
    list/tuple spellings decoded to lists/tuples when supplied as strings). A
    one-parameter hook is valid only when no overrides were supplied; giving
    overrides to a one-parameter hook, or to a module with no hook, raises
    :class:`DeployValidationError` so they are never silently dropped. Other
    shapes -- including an async or generator function, wrapper, or class
    whose effective call is async or a generator, whose body would otherwise
    never run -- also raise :class:`DeployValidationError`. The inventory is
    required when a hook is present. An exception raised by the hook itself is
    wrapped as :class:`DeployLoadError` naming the file and the hook, so a bad
    role variable is reported with its origin by ``main`` as a one-line error.
    """
    override_values = {
        key: decode_override_value(value) if isinstance(value, str) else value
        for key, value in (overrides or {}).items()
    }
    hook = getattr(module, "configure", None)
    if hook is None:
        if override_values:
            raise DeployValidationError(
                f"'-D/--define' overrides were given, but {path} defines no "
                "'configure(inventory, overrides)' hook to receive them; define "
                "def configure(inventory, overrides):"
            )
        return
    if not isinstance(hook, Callable):
        raise DeployValidationError(
            f"'configure' in {path} is not callable (a "
            f"{type(hook).__name__}); 'configure' is reserved as the optional "
            "deploy hook -- rename it, set 'configure = None' to disable it, "
            "or define def configure(inventory, overrides):"
        )
    # ``iscoroutinefunction`` and friends do not see through callable
    # objects, partials, or method descriptors, so inspect the effective
    # call targets resolved by the helper.
    if any(
        inspect.iscoroutinefunction(target)
        or inspect.isasyncgenfunction(target)
        or inspect.isgeneratorfunction(target)
        for target in _hook_sync_targets(hook)
    ):
        raise DeployValidationError(
            f"'configure' in {path} must be a synchronous function, not an "
            "async or generator function; 'configure' is reserved as the "
            "optional deploy hook -- rename it, set 'configure = None' to "
            "disable it, or define def configure(inventory, overrides):"
        )
    if inventory is None:
        raise DeployValidationError(
            f"'configure' in {path} needs the loaded inventory, but "
            "load_deploy was called without one; 'configure' is reserved as "
            "the optional deploy hook -- rename it, set 'configure = None' to "
            "disable it, or define def configure(inventory, overrides):"
        )
    try:
        signature = inspect.signature(hook)
    except (TypeError, ValueError) as exc:
        raise DeployValidationError(
            f"cannot inspect the signature of 'configure' in {path}: {exc}; "
            "'configure' is reserved as the optional deploy hook -- rename it, "
            "set 'configure = None' to disable it, or define "
            "def configure(inventory, overrides):"
        ) from exc
    parameters = list(signature.parameters.values())
    if len(parameters) not in (1, 2) or any(
        parameter.kind in _BAD_PARAMETER_KINDS for parameter in parameters
    ):
        raise DeployValidationError(
            f"'configure' in {path} must take one or two positional parameters "
            f"(the inventory, and optionally the overrides), got signature "
            f"{signature}; 'configure' is reserved as the optional deploy "
            "hook -- rename it, set 'configure = None' to disable it, or "
            "write def configure(inventory, overrides):"
        )
    takes_overrides = len(parameters) == 2
    if override_values and not takes_overrides:
        raise DeployValidationError(
            f"'configure' in {path} takes only the inventory, so -D/--define "
            "overrides cannot be passed to it; 'configure' is reserved as the "
            "optional deploy hook -- rename it, set 'configure = None' to "
            "disable it, or define def configure(inventory, overrides):"
        )
    call_args = (inventory, override_values) if takes_overrides else (inventory,)
    try:
        signature.bind(*call_args)
    except TypeError as exc:
        raise DeployValidationError(
            f"'configure' in {path} cannot be called with its arguments "
            f"({len(call_args)} positional): {exc}; 'configure' is reserved "
            "as the optional deploy hook -- rename it, set 'configure = None' "
            "to disable it, or define def configure(inventory, overrides):"
        ) from exc
    try:
        hook(*call_args)
    except Exception as exc:
        # Flatten newlines so pydantic ValidationError and other multi-line
        # hook failures stay one ERROR line in main's report; an empty message
        # falls back to the exception type.
        detail = " ".join(str(exc).splitlines())
        raise DeployLoadError(
            f"error in configure() of {path}: {detail or type(exc).__name__}"
        ) from exc


def _load_module(path: Path):
    """Execute the file at ``path`` as a module and return the module object.

    The module is registered in ``sys.modules`` under a CLI-owned name before
    ``exec_module`` runs, so the file's own imports (and any lazy annotation
    resolution against its namespace) work exactly as they would for a real
    import. A ``SyntaxError`` or an exception raised by the file's
    module-level code is wrapped as :class:`DeployLoadError` naming the file.
    """
    name = f"reemote_deploy_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise DeployLoadError(f"cannot load deploy file {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except SyntaxError as exc:
        del sys.modules[name]
        raise DeployLoadError(f"{path} is not valid Python: {exc}") from exc
    except Exception as exc:
        del sys.modules[name]
        raise DeployLoadError(f"error executing deploy file {path}: {exc!r}") from exc
    return module


def validate_deploy_callable(
    deploy: object, function_name: str, path: str | Path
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
            "one positional parameter, like "
            "def deploy(host: Host) -> Generator[OperationRequest]:"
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
            "def deploy(host: Host) -> Generator[OperationRequest]:"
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
    ``"Generator[OperationRequest]"`` still counts -- while any other
    annotation (``int``, ``AsyncGenerator``, ``str``) is refused. A missing
    annotation passes: the generator contract is enforced at run time by
    reemote's driver.
    """
    annotation = signature.return_annotation
    if annotation is inspect.Signature.empty:
        return
    if _resolves_to_generator(annotation):
        return
    raise DeployValidationError(
        f"{function_name!r} in {path} must return a Generator of requests "
        "(-> Generator[OperationRequest] for run deploys, or "
        "Generator[StageItem] for barrier-aware role deploys), got the "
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
