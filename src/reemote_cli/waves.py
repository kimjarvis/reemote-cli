# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Reemote wave resolution and role-variable binding for the ``wave`` action.

``reemote wave INVENTORY MODULE.WAVE [-D KEY=VALUE ...]`` runs one reusable
reemote wave on every inventory host through the barrier-aware wave driver
(``reemote.run_waves``). The wave is named by its namespace package and
factory -- ``cargo.provision`` resolves the ``provision`` factory exported by
``reemote.waves.cargo`` (from ``reemote/waves/cargo/provision.py``), while the ``roles``
namespace resolves directly against ``reemote.roles`` -- ``roles.apache``
resolves the ``apache`` factory from ``reemote/roles/apache.py``.

A wave factory takes one resolved :class:`reemote.VarsSet` parameter annotated
with the wave's role-variable model and returns a per-host deploy::

    def provision(v: VarsSet[CargoProvisionVars]) -> Deploy: ...

A factory may also be ``async`` (``reemote.roles.datadog`` fetches signing
keys while building its deploy); the returned awaitable is awaited before the
deploy is validated.

The CLI reads that model from the factory's parameter annotation, resolves one
model per inventory host through ``resolve_vars`` -- model defaults, then the
host's ``roles["MODULE.WAVE"]`` mapping, then the call-site ``-D``/
``--define`` overrides -- and calls the factory with the resolved ``VarsSet``.
The returned deploy is validated against the same one-host generator signature
a deploy file's deploy must satisfy.

Resolution, variable validation, the factory call and deploy validation all
happen before any host is materialized or contacted: a malformed name, unknown
wave namespace, module or wave, non-wave attribute, factory whose parameter
is not annotated ``VarsSet[Model]``, invalid or missing role variable, factory failure
or bad deploy result raises :class:`WaveValidationError`.
"""

import importlib
import inspect
from collections.abc import Callable, Mapping
from typing import Any, get_args, get_origin

from pydantic import BaseModel

from reemote import VarsSet, resolve_vars

from reemote_cli.deploy import validate_deploy_callable
from reemote_cli.errors import DeployValidationError, WaveValidationError
from reemote_cli.parameters import resolve_type_hints


_WAVE_NAMESPACES = {"roles": "reemote.roles"}
_WAVE_PACKAGE = "reemote.waves"


def _is_missing_ancestor(exc: ModuleNotFoundError, module_name: str) -> bool:
    """Return whether ``exc`` reports a missing module or ancestor package."""
    missing = exc.name
    return missing is not None and (
        module_name == missing or module_name.startswith(f"{missing}.")
    )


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
        wave = getattr(submodule, wave_name, None)
    if wave is None:
        raise WaveValidationError(
            f"no wave named {wave_name!r} in reemote wave module {module_name!r}"
        )
    if not callable(wave):
        raise WaveValidationError(
            f"{name!r} is not a reemote wave: expected a callable wave factory, "
            "like def provision(v: VarsSet[CargoProvisionVars]) -> Deploy"
        )
    return wave


def wave_vars_model(wave: Callable, name: str) -> type[BaseModel]:
    """Return the role-variable model from ``wave``'s ``VarsSet[Model]`` hint.

    The factory must take exactly one positional parameter annotated with
    ``VarsSet[SomeBaseModel]``. Any other shape raises
    :class:`WaveValidationError` explaining the expected wave signature.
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
    one line, before any host is contacted.
    """
    try:
        return resolve_vars(model, role, inventory, overrides=overrides)
    except (ValueError, TypeError) as exc:
        detail = " ".join(str(exc).split())
        raise WaveValidationError(
            f"invalid variables for wave {role!r}: "
            f"{detail or type(exc).__name__}"
        ) from exc


async def make_wave_deploy(
    name: str,
    inventory: list[dict],
    overrides: Mapping[str, Any] | None = None,
) -> Callable:
    """Resolve wave ``name``, bind its role variables and return its deploy.

    Resolves the wave factory and its ``VarsSet`` model, resolves one model per
    inventory host from model defaults, the host's ``roles[name]`` mapping and
    the call-site ``overrides``, then calls the factory with the resolved
    ``VarsSet`` (awaiting it when the factory is ``async``). The returned
    per-host deploy callable is validated against the same one-host generator
    signature a deploy file's deploy must satisfy. Failures raise
    :class:`WaveValidationError` before any host is contacted.
    """
    factory = resolve_wave(name)
    model = wave_vars_model(factory, name)
    vars_set = resolve_wave_variables(model, name, inventory, overrides)
    try:
        deploy = factory(vars_set)
        if inspect.isawaitable(deploy):
            deploy = await deploy
    except Exception as exc:
        detail = " ".join(str(exc).split())
        raise WaveValidationError(
            f"wave {name!r} failed to build its deploy: "
            f"{detail or type(exc).__name__}"
        ) from exc
    factory_name = name.rpartition(".")[2]
    try:
        validate_deploy_callable(deploy, factory_name, f"wave {name!r}")
    except DeployValidationError as exc:
        raise WaveValidationError(str(exc)) from exc
    return deploy
