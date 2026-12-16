# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Deploy file loading and deploy-callable validation.

The CLI takes a Python file plus the name of a callable in it and turns that
into the ``deploy_func`` argument of ``reemote.run``. The file is loaded as a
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
"the body yields ``OperationRequest`` objects" stays with reemote's driver,
which raises ``DeployRequestError`` on a body that breaks it.
"""

import importlib.util
import inspect
import re
import sys
from collections.abc import Callable, Generator
from pathlib import Path
from typing import get_origin

from reemote_cli.errors import DeployLoadError, DeployValidationError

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


def load_deploy(path: str | Path, function_name: str) -> Callable:
    """Load the deploy callable ``function_name`` from the Python file at ``path``.

    Returns the callable, ready for ``reemote.run``. Raises
    :class:`DeployLoadError` when the file is missing or cannot be loaded as
    Python, and :class:`DeployValidationError` when the file loads but the
    named attribute is missing or not a callable with the deploy signature.
    """
    path = Path(path)
    if not path.is_file():
        raise DeployLoadError(f"deploy file does not exist: {path}")
    module = _load_module(path)
    if not hasattr(module, function_name):
        raise DeployValidationError(
            f"no callable named {function_name!r} in {path}; name the deploy "
            "function in the file as the third argument"
        )
    deploy = getattr(module, function_name)
    validate_deploy_callable(deploy, function_name, path)
    return deploy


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
        f"{function_name!r} in {path} must return a Generator of "
        f"OperationRequest objects (-> Generator[OperationRequest]), got the "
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
