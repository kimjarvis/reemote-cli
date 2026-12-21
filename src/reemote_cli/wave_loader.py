# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Shared wave loading, signature and deploy validation.

The ``wave`` and ``local`` actions differ only in where their wave source comes
from: a reusable module resolved from ``reemote.waves`` / ``reemote.roles``
for ``wave``, or a local Python file for ``local``. Once a source is prepared,
both actions run the same checks and build their deploy through
:func:`load_wave_deploy`:

- the module's ``__all__`` (when present) must be a list or tuple of strings
  containing the wave and, when the wave declares ``VarsSet``, its pydantic
  variables class;
- the wave factory must have signature ``def wave() -> Deploy`` or
  ``def wave(v: VarsSet[Model]) -> Deploy`` (annotations are optional except
  the ``VarsSet`` parameter annotation, which supplies the variables model);
- when the wave declares ``VarsSet[Model]`` the model's fields are resolved
  per inventory host from the model defaults, the host's ``roles[role]``
  mapping and the ``-D`` overrides, with ``-D`` keys checked against the
  inputs pydantic binds (field names, aliases, ``validation_alias`` /
  ``AliasChoices``) and the model validated even when the inventory is empty;
  a wave without ``VarsSet`` takes no variables and rejects ``-D`` overrides;
- the callable the factory returns (after awaiting an async factory) must be a
  synchronous one-parameter generator whose optional annotations are ``Host``
  and ``Generator[StageItem, Any]`` (a third generator output type is allowed).

Local wave files additionally parse and validate their source with :mod:`ast`
before import; reusable wave modules may also supply their defining source
tree for the same static check. Failures raise :class:`WaveValidationError`
(or :class:`DeployLoadError` when a local file cannot be loaded).
"""

import ast
import functools
import inspect
import types
import typing
from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args, get_origin

from pydantic import AliasChoices, BaseModel, ValidationError

from reemote import Deploy, Host, StageItem, VarsSet, resolve_vars
from reemote_cli.deploy import _hook_sync_targets, validate_deploy_callable
from reemote_cli.errors import DeployValidationError, WaveValidationError
from reemote_cli.parameters import resolve_type_hints

_MISSING = object()


@dataclass(frozen=True)
class PreparedWaveSource:
    """A wave module prepared for shared validation and deploy construction.

    ``wave_name`` is the exported factory name (and the top-level function
    expected in the source), ``role`` is the inventory ``roles`` key used by
    ``resolve_vars``, ``subject`` is the wording used in variable/factory
    errors, ``deploy_subject`` the wording used for returned-deploy errors and
    ``location`` the source label used in structural errors.
    """

    wave_name: str
    role: str
    subject: str
    deploy_subject: str
    location: str
    module: types.ModuleType
    vars_name: str | None = None


def format_variable_error(exc: Exception) -> str:
    """Format a variable-resolution error as one line with inputs redacted.

    Pydantic ``ValidationError`` strings normally include the offending
    ``input_value`` and a documentation URL. Input values may be secrets, so
    only each error's location and message are kept. Other errors (such as
    ``RoleVarsError`` or a factory exception) are flattened to one line as
    before.
    """
    if isinstance(exc, ValidationError):
        parts: list[str] = []
        for error in exc.errors(include_input=False, include_url=False):
            location = ".".join(str(part) for part in error.get("loc", ()))
            message = error.get("msg", "invalid value")
            parts.append(
                f"{location}: {message}" if location else message
            )
        return "; ".join(parts) or "invalid value"
    return " ".join(str(exc).split())


def wave_vars_model(wave: Callable, name: str) -> type[BaseModel]:
    """Return the role-variable model from ``wave``'s ``VarsSet[Model]`` hint.

    Compatibility helper for callers that require a model-parameter wave: the
    factory must take exactly one positional parameter annotated with
    ``VarsSet[SomeBaseModel]`` (unlike :func:`load_wave_deploy`, a zero-argument
    wave is not accepted) and the return annotation is not checked. Any other
    shape raises :class:`WaveValidationError` explaining the expected wave
    signature.
    """
    try:
        signature = inspect.signature(wave)
    except (TypeError, ValueError) as exc:
        raise WaveValidationError(
            f"cannot inspect the signature of wave {name!r}: {exc}"
        ) from exc
    parameters = list(signature.parameters.values())
    if len(parameters) != 1 or parameters[0].kind not in (
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
    ):
        raise WaveValidationError(
            f"wave {name!r} must take exactly one positional parameter (its "
            f"resolved role variables), got signature {signature}; write "
            "def provision(v: VarsSet[CargoProvisionVars]) -> Deploy:"
        )
    hints = resolve_type_hints(wave, signature)
    annotation = hints.get(parameters[0].name, parameters[0].annotation)
    if annotation is inspect.Parameter.empty:
        raise WaveValidationError(
            f"wave {name!r} parameter must be annotated "
            "VarsSet[RoleVarsModel]; write "
            "def provision(v: VarsSet[CargoProvisionVars]) -> Deploy:"
        )
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is not VarsSet or len(args) != 1:
        raise WaveValidationError(
            f"wave {name!r} parameter must be annotated "
            f"VarsSet[RoleVarsModel], got {annotation!r}; write "
            "def provision(v: VarsSet[CargoProvisionVars]) -> Deploy:"
        )
    model = args[0]
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        raise WaveValidationError(
            f"wave {name!r} parameter must use a pydantic BaseModel in "
            f"VarsSet[...], got {model!r}"
        )
    return model


def _unwrap_annotation(node: ast.AST | None) -> ast.AST | None:
    """Unwrap a quoted forward-reference annotation into its expression."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return ast.parse(node.value, mode="eval").body
        except SyntaxError:
            return node
    return node


def _final_name(node: ast.AST | None) -> str | None:
    """Return the bare final name of a Name/Attribute annotation."""
    node = _unwrap_annotation(node)
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _annotation_spelling(annotation: object) -> str | None:
    """Return the source spelling of an unresolved string annotation."""
    if isinstance(annotation, str):
        return annotation
    forward_arg = getattr(annotation, "__forward_arg__", None)
    if isinstance(forward_arg, str):
        return forward_arg
    return None


def _parse_annotation_spelling(spelling: str) -> ast.AST | None:
    """Parse an unresolved annotation string into an expression node."""
    try:
        return ast.parse(spelling, mode="eval").body
    except SyntaxError:
        return None


def _matches_type(
    node: ast.AST | None,
    expected_name: str,
    *,
    aliases: Mapping[str, str] | None = None,
    namespace: Mapping[str, object] | None = None,
    expected: object | None = None,
) -> bool:
    """Whether ``node`` names ``expected_name``, following import aliases."""
    node = _unwrap_annotation(node)
    if isinstance(node, ast.Name):
        name = aliases.get(node.id, node.id) if aliases else node.id
        if name == expected_name:
            return True
        if namespace is not None and expected is not None:
            value = namespace.get(node.id)
            if value is expected or get_origin(value) is expected:
                return True
        return False
    if isinstance(node, ast.Attribute):
        return node.attr == expected_name
    return False


def _import_aliases(tree: ast.Module) -> dict[str, str]:
    """Map ``from x import Original as Alias`` bindings to ``Original``."""
    aliases: dict[str, str] = {}
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom):
            continue
        for imported in node.names:
            if imported.name == "*":
                continue
            bound = imported.asname or imported.name.rpartition(".")[2]
            target = imported.name.rpartition(".")[2]
            if bound != target:
                aliases[bound] = target
    return aliases


def _is_generator_stage_return_ast(
    annotation: ast.AST | None,
    *,
    aliases: Mapping[str, str] | None = None,
    namespace: Mapping[str, object] | None = None,
) -> bool:
    """Whether an AST annotation is Generator[StageItem, Any[, Output]]."""
    annotation = _unwrap_annotation(annotation)
    if not (
        isinstance(annotation, ast.Subscript)
        and _matches_type(
            annotation.value,
            "Generator",
            aliases=aliases,
            namespace=namespace,
            expected=Generator,
        )
    ):
        return False
    return_args = _subscript_args(annotation)
    return len(return_args) in (2, 3) and _matches_type(
        return_args[0],
        "StageItem",
        aliases=aliases,
        namespace=namespace,
        expected=StageItem,
    ) and _matches_type(
        return_args[1],
        "Any",
        aliases=aliases,
        namespace=namespace,
        expected=Any,
    )


def _subscript_args(node: ast.Subscript) -> list[ast.AST]:
    """Return the subscript slice elements as a list."""
    slice_node = node.slice
    if isinstance(slice_node, ast.Tuple):
        return list(slice_node.elts)
    return [slice_node]


def _static_export_list(node: ast.AST | None) -> list[str] | None:
    """Return literal string names from a list/tuple or ``+`` concatenation."""
    if isinstance(node, (ast.List, ast.Tuple)):
        names: list[str] = []
        for element in node.elts:
            if not (
                isinstance(element, ast.Constant)
                and isinstance(element.value, str)
            ):
                return None
            names.append(element.value)
        return names
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _static_export_list(node.left)
        right = _static_export_list(node.right)
        if left is not None and right is not None:
            return [*left, *right]
    return None


def _module_exports(tree: ast.Module) -> list[str] | None:
    """Statically read module ``__all__`` when it has a literal value.

    Handles a literal list/tuple assignment and ``+=`` or ``+`` concatenation.
    Returns ``None`` when ``__all__`` is absent or built dynamically (for
    example conditionally, from a name or through a mutating method call); the
    runtime check after import then validates a present ``__all__`` (or skips
    it when absent) instead of rejecting a valid module early.
    """
    exports: list[str] | None = None
    known = True
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__all__"
            for target in node.targets
        ):
            exports = _static_export_list(node.value)
            known = exports is not None
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "__all__"
        ):
            exports = _static_export_list(node.value)
            known = exports is not None
        elif (
            isinstance(node, ast.AugAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "__all__"
            and isinstance(node.op, ast.Add)
        ):
            addition = _static_export_list(node.value)
            if known and exports is not None and addition is not None:
                exports = [*exports, *addition]
            else:
                known = False
                exports = None
        elif not isinstance(
            node,
            (
                ast.Import,
                ast.ImportFrom,
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.ClassDef,
            ),
        ) and any(
            isinstance(sub, ast.Name) and sub.id == "__all__"
            for sub in ast.walk(node)
        ):
            # For example ``__all__.append(...)`` or ``__all__[0] = ...``:
            # defer to the runtime check after import.
            known = False
            exports = None
    if not known or exports is None:
        return None
    return exports


def _top_level_function(
    tree: ast.Module, name: str
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    """Return the top-level function named ``name``, if any."""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
            node.name == name
        ):
            return node
    return None


def _single_positional_parameter(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    label: str,
    path: Path,
) -> ast.arg:
    """Require exactly one positional parameter and return its AST node."""
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    if (
        len(positional) != 1
        or arguments.vararg is not None
        or arguments.kwonlyargs
        or arguments.kwarg is not None
    ):
        raise WaveValidationError(
            f"{label} in {path} must take exactly one positional parameter"
        )
    return positional[0]


def _has_top_level_definition(tree: ast.Module, name: str) -> bool:
    """Whether the module defines, imports or aliases a top-level name."""
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return True
        if isinstance(node, ast.ImportFrom):
            for imported in node.names:
                if imported.name == "*":
                    # A star import may bind any exported name; defer to the
                    # post-import lookup and validation checks.
                    return True
                bound = imported.asname or imported.name.rpartition(".")[2]
                if bound == name:
                    return True
        elif isinstance(node, ast.Import):
            for imported in node.names:
                bound = imported.asname or imported.name.partition(".")[0]
                if bound == name:
                    return True
        elif isinstance(node, ast.Assign):
            if any(
                isinstance(target, ast.Name) and target.id == name
                for target in node.targets
            ):
                return True
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == name:
                return True
    return False


def _find_deploy_function(
    wave_function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    """Find a ``deploy`` defined directly by the wave factory.

    Async ``deploy`` definitions are returned so signature validation can
    reject them. Definitions inside another helper function or class are
    ignored; the returned callable is validated strictly at run time
    regardless of name.
    """
    pending = list(wave_function.body)
    while pending:
        node = pending.pop(0)
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "deploy"
        ):
            return node
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ):
            continue
        pending[0:0] = list(ast.iter_child_nodes(node))
    return None


def _check_exports(
    location: str | Path,
    required: list[str],
    exports: list[str] | tuple[str, ...],
) -> None:
    """Require every name in ``required`` to be listed in ``exports``."""
    missing = [name for name in required if name not in exports]
    if missing:
        names = " and ".join(repr(name) for name in missing)
        raise WaveValidationError(f"{location} must export {names} in __all__")


def validate_wave_ast(
    tree: ast.Module, path: Path, wave_name: str
) -> str | None:
    """Validate exports, wave signature, optional model class and deploy."""
    exports = _module_exports(tree)
    aliases = _import_aliases(tree)
    wave_function = _top_level_function(tree, wave_name)
    if wave_function is None:
        raise WaveValidationError(
            f"no wave function named {wave_name!r} in {path}"
        )
    arguments = wave_function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    if (
        not positional
        and arguments.vararg is None
        and not arguments.kwonlyargs
        and arguments.kwarg is None
    ):
        vars_name: str | None = None
    else:
        parameter = _single_positional_parameter(
            wave_function, f"wave function {wave_name!r}", path
        )
        annotation = _unwrap_annotation(parameter.annotation)
        if not (
            isinstance(annotation, ast.Subscript)
            and _matches_type(annotation.value, "VarsSet", aliases=aliases)
        ):
            raise WaveValidationError(
                f"wave function {wave_name!r} in {path} must have signature "
                f"def {wave_name}(v: VarsSet[VarsClass]) -> Deploy or "
                f"def {wave_name}() -> Deploy"
            )
        vars_args = _subscript_args(annotation)
        if len(vars_args) != 1:
            raise WaveValidationError(
                f"wave function {wave_name!r} in {path} must annotate its "
                "parameter as VarsSet[VarsClass]"
            )
        vars_name = _final_name(vars_args[0])
        if not vars_name:
            raise WaveValidationError(
                f"wave function {wave_name!r} in {path} must name its pydantic "
                "variables class in VarsSet[VarsClass]"
            )
    if (
        wave_function.returns is not None
        and not _matches_type(
            wave_function.returns, "Deploy", aliases=aliases
        )
    ):
        expected = (
            f"def {wave_name}(v: VarsSet[{vars_name}]) -> Deploy"
            if vars_name
            else f"def {wave_name}() -> Deploy"
        )
        raise WaveValidationError(
            f"wave function {wave_name!r} in {path} must return Deploy, like "
            f"{expected}"
        )
    if vars_name and not _has_top_level_definition(tree, vars_name):
        raise WaveValidationError(
            f"variables class {vars_name!r} for wave {wave_name!r} is not "
            f"defined or imported in {path}"
        )
    if exports is not None:
        required_exports = [wave_name]
        if vars_name:
            required_exports.insert(0, vars_name)
        _check_exports(path, required_exports, exports)
    deploy_function = _find_deploy_function(wave_function)
    if deploy_function is not None:
        if isinstance(deploy_function, ast.AsyncFunctionDef):
            raise WaveValidationError(
                f"deploy in wave {wave_name!r} in {path} must be a "
                "synchronous generator function returning "
                "Generator[StageItem, Any]"
            )
        deploy_parameter = _single_positional_parameter(
            deploy_function, f"deploy in wave {wave_name!r}", path
        )
        if (
            deploy_parameter.annotation is not None
            and not _matches_type(
                deploy_parameter.annotation, "Host", aliases=aliases
            )
        ):
            raise WaveValidationError(
                f"deploy in wave {wave_name!r} in {path} must annotate its "
                "parameter as Host: def deploy(host: Host) -> "
                "Generator[StageItem, Any]"
            )
        if deploy_function.returns is not None and not (
            _is_generator_stage_return_ast(
                deploy_function.returns, aliases=aliases
            )
        ):
            raise WaveValidationError(
                f"deploy in wave {wave_name!r} in {path} must return "
                "Generator[StageItem, Any]"
            )
    return vars_name


def _deploy_annotation_globals(deploy: object) -> dict[str, Any]:
    """Return module globals for resolving a callable's annotations."""
    target = deploy
    seen: set[int] = set()
    while id(target) not in seen:
        seen.add(id(target))
        wrapped = getattr(target, "__wrapped__", None)
        if wrapped is not None and wrapped is not target:
            target = wrapped
            continue
        func = getattr(target, "__func__", None)
        if func is not None and func is not target:
            target = func
            continue
        if isinstance(target, functools.partial):
            target = target.func
            continue
        if not inspect.isroutine(target) and not inspect.isclass(target):
            call = getattr(type(target), "__call__", None)
            if call is not None and call is not target:
                target = call
                continue
        break
    globalns = getattr(target, "__globals__", None)
    return globalns if isinstance(globalns, dict) else {}


def _deploy_annotations(
    deploy: object, signature: inspect.Signature
) -> dict[str, Any]:
    """Resolve a callable's annotations, tolerating partial failures."""
    if inspect.isroutine(deploy):
        try:
            hints = typing.get_type_hints(deploy)
        except Exception:
            hints = {}
        if hints:
            return hints
    globalns = _deploy_annotation_globals(deploy)
    annotations: list[tuple[str, Any]] = [
        (name, parameter.annotation)
        for name, parameter in signature.parameters.items()
    ]
    annotations.append(("return", signature.return_annotation))
    hints: dict[str, Any] = {}
    for name, annotation in annotations:
        if annotation is inspect.Parameter.empty:
            continue
        holder = types.SimpleNamespace(
            __annotations__={name: annotation},
            __globals__=globalns,
        )
        try:
            hints.update(typing.get_type_hints(holder))
        except Exception:
            continue
    return hints


def _annotation_matches_type(
    annotation: object,
    expected_name: str,
    expected: object,
    namespace: Mapping[str, object] | None = None,
) -> bool:
    """Whether a resolved or unresolved annotation names ``expected``."""
    if annotation is expected:
        return True
    try:
        if annotation == expected:
            return True
    except Exception:
        pass
    spelling = _annotation_spelling(annotation)
    if spelling is None:
        return False
    node = _parse_annotation_spelling(spelling)
    if node is None:
        return False
    return _matches_type(
        node,
        expected_name,
        namespace=namespace,
        expected=expected,
    )


def _annotation_matches_generator_stage_return(
    annotation: object,
    namespace: Mapping[str, object] | None = None,
) -> bool:
    """Whether an annotation is Generator[StageItem, Any[, Output]]."""
    if get_origin(annotation) is Generator:
        args = get_args(annotation)
        return (
            len(args) in (2, 3)
            and args[0] is StageItem
            and args[1] is Any
        )
    spelling = _annotation_spelling(annotation)
    if spelling is None:
        return False
    node = _parse_annotation_spelling(spelling)
    if node is None:
        return False
    return _is_generator_stage_return_ast(node, namespace=namespace)


def _wave_factory_model(
    wave: Callable, source: PreparedWaveSource
) -> type[BaseModel] | None:
    """Validate ``wave``'s factory signature and return its ``VarsSet`` model.

    Returns ``None`` for a no-argument wave. One positional parameter must be
    annotated ``VarsSet[Model]`` with a pydantic ``BaseModel`` subclass. An
    optional return annotation must be ``Deploy``.
    """
    name = source.wave_name
    location = source.location
    try:
        signature = inspect.signature(wave)
    except (TypeError, ValueError) as exc:
        raise WaveValidationError(
            f"cannot inspect the signature of wave {name!r} in {location}: "
            f"{exc}"
        ) from exc
    parameters = list(signature.parameters.values())
    hints = _deploy_annotations(wave, signature)
    if not parameters:
        model: type[BaseModel] | None = None
        _validate_factory_return_annotation(
            wave, signature, source, None, hints
        )
        return model
    positional = [
        parameter
        for parameter in parameters
        if parameter.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    if len(parameters) != 1 or len(positional) != 1:
        raise WaveValidationError(
            f"wave function {name!r} in {location} must take exactly one "
            "positional parameter"
        )
    parameter = positional[0]
    annotation = hints.get(parameter.name, parameter.annotation)
    if annotation is inspect.Parameter.empty:
        raise WaveValidationError(
            f"wave function {name!r} in {location} must have signature "
            f"def {name}(v: VarsSet[VarsClass]) -> Deploy or "
            f"def {name}() -> Deploy"
        )
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is not VarsSet:
        raise WaveValidationError(
            f"wave function {name!r} in {location} must have signature "
            f"def {name}(v: VarsSet[VarsClass]) -> Deploy or "
            f"def {name}() -> Deploy"
        )
    if len(args) != 1:
        raise WaveValidationError(
            f"wave function {name!r} in {location} must annotate its "
            "parameter as VarsSet[VarsClass]"
        )
    model = args[0]
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        raise WaveValidationError(
            f"wave function {name!r} in {location} must use a pydantic "
            f"BaseModel in VarsSet[...], got {model!r}"
        )
    _validate_factory_return_annotation(
        wave, signature, source, model.__name__, hints
    )
    return model


def _validate_factory_return_annotation(
    wave: Callable,
    signature: inspect.Signature,
    source: PreparedWaveSource,
    model_name: str | None,
    hints: Mapping[str, Any],
) -> None:
    """Refuse a wave factory return annotation that is not ``Deploy``."""
    annotation = hints.get("return", signature.return_annotation)
    if annotation is inspect.Signature.empty:
        return
    namespace = _deploy_annotation_globals(wave)
    if _annotation_matches_type(annotation, "Deploy", Deploy, namespace):
        return
    expected = (
        f"def {source.wave_name}(v: VarsSet[{model_name}]) -> Deploy"
        if model_name
        else f"def {source.wave_name}() -> Deploy"
    )
    raise WaveValidationError(
        f"wave function {source.wave_name!r} in {source.location} must return "
        f"Deploy, like {expected}"
    )


def _validate_deploy(deploy: object, source: PreparedWaveSource) -> None:
    """Validate the callable a wave returned against the wave contract."""
    validate_deploy_callable(
        deploy,
        "deploy",
        source.location,
        example="def deploy(host: Host) -> Generator[StageItem, Any]:",
    )
    targets = _hook_sync_targets(deploy)
    if any(
        inspect.iscoroutinefunction(target)
        or inspect.isasyncgenfunction(target)
        for target in targets
    ):
        raise DeployValidationError(
            f"deploy in {source.deploy_subject} must be a synchronous "
            "generator function returning Generator[StageItem, Any]"
        )
    if not any(inspect.isgeneratorfunction(target) for target in targets):
        raise DeployValidationError(
            f"deploy in {source.deploy_subject} must be a synchronous "
            "generator function returning Generator[StageItem, Any]"
        )
    signature = inspect.signature(deploy)
    hints = _deploy_annotations(deploy, signature)
    namespace = _deploy_annotation_globals(deploy)
    parameter = next(iter(signature.parameters.values()))
    parameter_annotation = hints.get(parameter.name, parameter.annotation)
    if parameter_annotation is not inspect.Parameter.empty and not (
        _annotation_matches_type(
            parameter_annotation, "Host", Host, namespace
        )
    ):
        raise DeployValidationError(
            f"deploy in {source.deploy_subject} must annotate its "
            "parameter as Host: def deploy(host: Host) -> "
            "Generator[StageItem, Any]"
        )
    return_annotation = hints.get("return", signature.return_annotation)
    if return_annotation is not inspect.Signature.empty and not (
        _annotation_matches_generator_stage_return(
            return_annotation, namespace
        )
    ):
        raise DeployValidationError(
            f"deploy in {source.deploy_subject} must return "
            "Generator[StageItem, Any]"
        )


def known_variable_names(model: type) -> set[str]:
    """Return the ``-D`` keys pydantic actually binds for ``model``.

    Field names are input keys when pydantic validates by name (or when the
    field has no alias); aliases and validation aliases are input keys when
    pydantic validates by alias, with ``validation_alias`` taking precedence
    over ``alias``. ``AliasPath`` choices are nested lookups and cannot be
    supplied as flat ``-D`` keys.
    """
    config = getattr(model, "model_config", {}) or {}
    validate_by_alias = bool(config.get("validate_by_alias", True))
    validate_by_name = bool(
        config.get("validate_by_name")
        or config.get("populate_by_name")
        or not validate_by_alias
    )
    known: set[str] = set()
    if validate_by_name:
        known.update(model.model_fields)
    for name, field in model.model_fields.items():
        validation_alias = getattr(field, "validation_alias", None)
        if validation_alias is not None:
            if not validate_by_alias:
                continue
            if isinstance(validation_alias, str):
                known.add(validation_alias)
            elif isinstance(validation_alias, AliasChoices):
                known.update(
                    choice
                    for choice in validation_alias.choices
                    if isinstance(choice, str)
                )
            continue
        alias = getattr(field, "alias", None)
        if not isinstance(alias, str):
            known.add(name)
        elif validate_by_alias:
            known.add(alias)
    return known


def _invalid_variables_error(
    subject: str, exc: Exception
) -> WaveValidationError:
    """Return the one-line ``WaveValidationError`` for invalid variables."""
    detail = format_variable_error(exc)
    return WaveValidationError(
        f"invalid variables for {subject}: {detail or type(exc).__name__}"
    )


def _resolve_vars_for_subject(
    model: type[BaseModel],
    role: str,
    inventory: list[dict],
    overrides: Mapping[str, Any] | None,
    subject: str,
):
    """Resolve ``model`` for ``role``, wrapping failures with ``subject``."""
    try:
        return resolve_vars(model, role, inventory, overrides=overrides)
    except (ValueError, TypeError) as exc:
        raise _invalid_variables_error(subject, exc) from exc


def resolve_wave_variables(
    model: type[BaseModel],
    role: str,
    inventory: list[dict],
    overrides: Mapping[str, Any] | None = None,
):
    """Resolve ``model`` per host via ``resolve_vars`` under ``role``.

    ``role`` is the inventory ``roles`` mapping key (the dotted wave name) and
    ``overrides`` is the ``-D``/``--define`` mapping. Invalid keys or values
    are reported as :class:`WaveValidationError` with the message flattened to
    one line and pydantic error inputs omitted (input values may be secrets),
    before any host is contacted. This compatibility helper wraps
    ``resolve_vars`` directly; unlike :func:`load_wave_deploy` it does not
    pre-check ``-D`` keys against the model or validate an empty inventory.
    """
    return _resolve_vars_for_subject(
        model, role, inventory, overrides, f"wave {role!r}"
    )


async def load_wave_deploy(
    source: PreparedWaveSource,
    inventory: list[dict],
    overrides: Mapping[str, Any] | None = None,
) -> Callable:
    """Validate a prepared wave source, resolve variables and return deploy."""
    module = source.module
    exports = getattr(module, "__all__", _MISSING)
    if exports is not _MISSING and (
        not isinstance(exports, (list, tuple))
        or any(not isinstance(name, str) for name in exports)
    ):
        raise WaveValidationError(
            f"{source.location} has an invalid __all__; when present it must "
            "be a list or tuple of strings, like "
            '__all__ = ["VarsClass", "wave"]'
        )
    wave = getattr(module, source.wave_name, None)
    if wave is None:
        raise WaveValidationError(
            f"no wave named {source.wave_name!r} in {source.location}"
        )
    if not callable(wave):
        raise WaveValidationError(
            f"wave {source.wave_name!r} in {source.location} is not callable"
        )
    model = _wave_factory_model(wave, source)
    if model is None:
        if exports is not _MISSING:
            _check_exports(source.location, [source.wave_name], exports)
        if overrides:
            raise WaveValidationError(
                f"{source.subject} does not declare VarsSet variables; "
                "-D overrides are not accepted"
            )
        variables = None
    else:
        required_model_name = source.vars_name or model.__name__
        if exports is not _MISSING:
            _check_exports(
                source.location,
                [required_model_name, source.wave_name],
                exports,
            )
        known = known_variable_names(model)
        for key in (overrides or {}):
            if key not in known:
                expected = ", ".join(sorted(known)) or "(none)"
                raise WaveValidationError(
                    f"unknown variable {key!r} for {source.subject}; "
                    f"expected one of: {expected}"
                )
        try:
            if not inventory:
                # resolve_vars validates once per inventory entry; an empty
                # inventory would otherwise skip pydantic validation entirely.
                model.model_validate(dict(overrides or {}))
        except (ValueError, TypeError) as exc:
            raise _invalid_variables_error(source.subject, exc) from exc
        variables = _resolve_vars_for_subject(
            model, source.role, inventory, overrides, source.subject
        )
    try:
        deploy = wave() if model is None else wave(variables)
        if inspect.isawaitable(deploy):
            deploy = await deploy
    except Exception as exc:
        detail = format_variable_error(exc)
        raise WaveValidationError(
            f"{source.subject} failed to build its deploy: "
            f"{detail or type(exc).__name__}"
        ) from exc
    try:
        _validate_deploy(deploy, source)
    except DeployValidationError as exc:
        raise WaveValidationError(str(exc)) from exc
    return deploy


__all__ = [
    "PreparedWaveSource",
    "format_variable_error",
    "known_variable_names",
    "load_wave_deploy",
    "resolve_wave_variables",
    "validate_wave_ast",
    "wave_vars_model",
]
