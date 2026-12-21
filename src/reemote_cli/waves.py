# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Reemote wave resolution and role-variable binding for the ``wave`` action.

``reemote wave INVENTORY MODULE.WAVE [-D KEY=VALUE ...]`` runs one reusable
reemote wave on every inventory host through the barrier-aware wave driver
(``reemote.run_waves``). The wave is named by its namespace package and
factory -- ``cargo.provision`` resolves the ``provision`` factory exported by
``reemote.waves.cargo`` (from ``reemote/waves/cargo/provision.py``), while the
``roles`` namespace resolves directly against ``reemote.roles`` -- ``roles.apache``
resolves the ``apache`` factory from ``reemote/roles/apache.py``.

This module only resolves the reusable module that supplies the wave. Once
resolved, the module goes through the same
:func:`~reemote_cli.wave_loader.load_wave_deploy` checks as the ``local``
action's Python file: ``__all__`` export validation, wave signature validation
(``def wave() -> Deploy`` or ``def wave(v: VarsSet[Model]) -> Deploy``),
``VarsSet`` model checking and per-host variable resolution, and the strict
one-host generator deploy requirement. The only difference between the
``wave`` and ``local`` actions is the source of the wave.

A factory may also be ``async`` (``reemote.roles.datadog`` fetches signing
keys while building its deploy); the returned awaitable is awaited before the
deploy is validated.

When the factory declares a ``VarsSet[Model]`` parameter, the CLI reads the
model from that annotation, resolves one model per inventory host through
``resolve_vars`` -- model defaults, then the host's ``roles["MODULE.WAVE"]``
mapping, then the call-site ``-D``/``--define`` overrides -- and calls the
factory with the resolved ``VarsSet``. A factory declared with no parameters
takes no variables and rejects ``-D`` overrides. The returned deploy is
validated against the strict one-host generator signature a deploy callable
must satisfy.

Resolution, static source validation, variable validation, the factory call
and deploy validation all happen before any host is materialized or contacted:
a malformed name, unknown wave namespace, module or wave, non-wave attribute,
invalid exports, an invalid factory signature or a parameter (when present)
not annotated ``VarsSet[Model]``, invalid or missing role variable, factory
failure or bad deploy result raises :class:`WaveValidationError`. Pydantic
validation errors are formatted without echoing the offending input value
(which may be a secret) or its documentation URL.
"""

import ast
import importlib
import sys
import types
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from reemote_cli.errors import WaveValidationError
from reemote_cli.wave_loader import (
    PreparedWaveSource,
    format_variable_error,
    load_wave_deploy,
    resolve_wave_variables,
    validate_wave_ast,
    wave_vars_model,
)


_WAVE_NAMESPACES = {"roles": "reemote.roles"}
_WAVE_PACKAGE = "reemote.waves"


def _is_missing_ancestor(exc: ModuleNotFoundError, module_name: str) -> bool:
    """Return whether ``exc`` reports a missing module or ancestor package."""
    missing = exc.name
    return missing is not None and (
        module_name == missing or module_name.startswith(f"{missing}.")
    )


def _resolve_wave_module(name: str) -> tuple[types.ModuleType, Callable]:
    """Resolve ``name`` to its module and wave factory."""
    module_name, separator, wave_name = name.partition(".")
    if (
        not separator
        or not module_name
        or not wave_name
        or "." in wave_name
        or not module_name.isidentifier()
        or not wave_name.isidentifier()
    ):
        raise WaveValidationError(
            f"invalid wave name {name!r}: expected MODULE.WAVE, for example "
            "cargo.provision"
        )
    target = _WAVE_NAMESPACES.get(
        module_name, f"{_WAVE_PACKAGE}.{module_name}"
    )
    try:
        module = importlib.import_module(target)
    except ModuleNotFoundError as exc:
        if _is_missing_ancestor(exc, target):
            raise WaveValidationError(
                f"unknown reemote wave module {module_name!r} in {name!r}"
            ) from exc
        raise WaveValidationError(
            f"cannot import reemote wave module {module_name!r} in {name!r}: "
            f"missing dependency {exc.name!r}"
        ) from exc

    wave = getattr(module, wave_name, None)
    if wave is None:
        submodule_name = f"{target}.{wave_name}"
        try:
            submodule = importlib.import_module(submodule_name)
        except ModuleNotFoundError as exc:
            if _is_missing_ancestor(exc, submodule_name):
                raise WaveValidationError(
                    f"no wave named {wave_name!r} in reemote wave module "
                    f"{module_name!r}"
                ) from exc
            raise WaveValidationError(
                f"cannot import reemote wave module {submodule_name!r} in "
                f"{name!r}: missing dependency {exc.name!r}"
            ) from exc
        module = submodule
        wave = getattr(module, wave_name, None)
    if wave is None:
        raise WaveValidationError(
            f"no wave named {wave_name!r} in reemote wave module {module_name!r}"
        )
    if not callable(wave):
        raise WaveValidationError(
            f"{name!r} is not a reemote wave: expected a callable wave factory, "
            "like def provision(v: VarsSet[CargoProvisionVars]) -> Deploy"
        )
    return module, wave


def resolve_wave(name: str) -> Callable:
    """Resolve ``MODULE.WAVE`` (for example ``cargo.provision``) to a factory.

    The module is looked up under the ``reemote.waves`` package, except the
    ``roles`` namespace which resolves against ``reemote.roles`` (so
    ``roles.apache`` runs the factory from ``reemote/roles/apache.py``
    directly). The named attribute must be a callable wave factory; when the
    package does not re-export it, the matching ``<target>.<wave>`` submodule
    is imported and searched for the factory of the same name. A malformed
    name, unknown module or wave, or non-callable attribute raises
    :class:`WaveValidationError`.
    """
    _, wave = _resolve_wave_module(name)
    return wave


def _parse_module_source(
    module: types.ModuleType, wave_name: str
) -> tuple[Path, ast.Module] | None:
    """Parse ``module``'s source file when it defines ``wave_name``."""
    filename = getattr(module, "__file__", None)
    if not filename:
        return None
    path = Path(filename)
    try:
        tree = ast.parse(path.read_bytes(), filename=str(path))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == wave_name
        ):
            return path, tree
    return None


def _source_ast_for_wave(
    module: types.ModuleType, wave: Callable, wave_name: str
) -> tuple[Path, ast.Module] | None:
    """Find the source tree defining ``wave``, if its module has a file.

    Synthetic in-memory wave modules have no ``__file__``; their runtime
    checks still run, but there is no static source to validate.
    """
    if not getattr(module, "__file__", None):
        return None
    found = _parse_module_source(module, wave_name)
    if found is not None:
        return found
    defining_name = getattr(wave, "__module__", None)
    defining = sys.modules.get(defining_name) if defining_name else None
    if defining is not None and defining is not module:
        return _parse_module_source(defining, wave_name)
    return None


def _prepare_wave_source(name: str) -> PreparedWaveSource:
    """Resolve ``MODULE.WAVE`` and statically validate its defining source."""
    module, wave = _resolve_wave_module(name)
    wave_name = name.rpartition(".")[2]
    vars_name: str | None = None
    found = _source_ast_for_wave(module, wave, wave_name)
    if found is not None:
        path, tree = found
        vars_name = validate_wave_ast(tree, path, wave_name)
    return PreparedWaveSource(
        wave_name=wave_name,
        role=name,
        subject=f"wave {name!r}",
        deploy_subject=f"wave {name!r}",
        location=f"wave {name!r}",
        module=module,
        vars_name=vars_name,
    )


async def make_wave_deploy(
    name: str,
    inventory: list[dict],
    overrides: Mapping[str, Any] | None = None,
) -> Callable:
    """Resolve wave ``name``, bind its role variables and return its deploy.

    Resolves the wave module and factory, validates its exports, wave
    signature and returned deploy with the same checks as the ``local``
    action, resolves one model per inventory host from model defaults, the
    host's ``roles[name]`` mapping and the call-site ``overrides``, then calls
    the factory with the resolved ``VarsSet`` (awaiting it when the factory is
    ``async``). Failures raise :class:`WaveValidationError` before any host is
    contacted.
    """
    source = _prepare_wave_source(name)
    return await load_wave_deploy(source, inventory, overrides)


__all__ = [
    "format_variable_error",
    "make_wave_deploy",
    "resolve_wave",
    "resolve_wave_variables",
    "wave_vars_model",
]
