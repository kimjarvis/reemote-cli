# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.waves``: wave resolution and role variables.

This module is exercised entirely offline: the real ``cargo.provision`` wave
is resolved and its factory is called (the returned deploy is never run
against a host), while synthetic wave modules registered in ``sys.modules``
cover the factory shape, variable resolution and error paths.
"""

import asyncio
import sys
import types
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, ConfigDict

from reemote import VarsSet

from reemote_cli import waves as waves_module
from reemote_cli.errors import WaveValidationError
from reemote_cli.waves import (
    make_wave_deploy,
    resolve_wave,
    resolve_wave_variables,
    wave_vars_model,
)

from .conftest import VALID_ENTRY


class SampleVars(BaseModel):
    """Synthetic role-variable model with a bool and a tuple field."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    present: bool = True
    tags: tuple[str, ...] = ()


def sample_wave(v: VarsSet[SampleVars]):
    """A valid wave factory; the returned deploy records its VarsSet."""

    def deploy(host):
        if False:
            yield None

    deploy.vars = v
    return deploy


def install_wave_module(monkeypatch, module_name: str, **attributes):
    """Register a synthetic ``reemote.waves.<module_name>`` module."""
    module = types.ModuleType(f"reemote.waves.{module_name}")
    for name, value in attributes.items():
        setattr(module, name, value)
    monkeypatch.setitem(sys.modules, f"reemote.waves.{module_name}", module)
    return module


# ---------------------------------------------------------------------------
# resolve_wave: real cargo.provision and malformed/unknown names
# ---------------------------------------------------------------------------


def test_resolve_real_cargo_provision_wave():
    from reemote.waves.cargo import provision

    assert resolve_wave("cargo.provision") is provision


def test_wave_vars_model_reads_real_cargo_model():
    from reemote.waves.cargo import CargoProvisionVars, provision

    assert wave_vars_model(provision, "cargo.provision") is CargoProvisionVars


def test_resolve_real_roles_apache_wave_from_reemote_roles():
    from reemote.roles.apache import apache

    assert resolve_wave("roles.apache") is apache


@pytest.mark.parametrize(
    "name",
    [
        "provision",
        ".provision",
        "cargo.",
        "cargo.provision.extra",
        "not valid.Wave",
        "cargo.not-valid",
    ],
)
def test_malformed_wave_name_is_rejected(name):
    with pytest.raises(WaveValidationError) as excinfo:
        resolve_wave(name)
    message = str(excinfo.value)
    assert "invalid wave name" in message
    assert "expected MODULE.WAVE" in message
    assert "cargo.provision" in message


def test_unknown_wave_module_is_rejected():
    with pytest.raises(WaveValidationError) as excinfo:
        resolve_wave("no_such_reemote_wave_module.SomeWave")
    message = str(excinfo.value)
    assert "unknown reemote wave module 'no_such_reemote_wave_module'" in message


def test_unknown_wave_is_rejected():
    with pytest.raises(WaveValidationError) as excinfo:
        resolve_wave("cargo.NoSuchWave")
    message = str(excinfo.value)
    assert "no wave named 'NoSuchWave'" in message
    assert "cargo" in message


def test_non_callable_wave_attribute_is_rejected():
    with pytest.raises(WaveValidationError) as excinfo:
        resolve_wave("cargo.__all__")
    message = str(excinfo.value)
    assert "is not a reemote wave" in message
    assert "callable wave factory" in message
    assert "VarsSet[CargoProvisionVars]" in message


def test_missing_wave_module_dependency_is_reported(monkeypatch):
    real_import = waves_module.importlib.import_module

    def fake_import(name, package=None):
        if name == "reemote.waves.broken":
            raise ModuleNotFoundError(
                "No module named 'missing_dep'", name="missing_dep"
            )
        return real_import(name, package)

    monkeypatch.setattr(
        waves_module,
        "importlib",
        SimpleNamespace(import_module=fake_import),
    )
    with pytest.raises(WaveValidationError) as excinfo:
        resolve_wave("broken.wave")
    assert "missing dependency 'missing_dep'" in str(excinfo.value)


def test_missing_waves_package_reports_unknown_module(monkeypatch):
    def fake_import(name, package=None):
        raise ModuleNotFoundError(
            "No module named 'reemote.waves'", name="reemote.waves"
        )

    monkeypatch.setattr(
        waves_module,
        "importlib",
        SimpleNamespace(import_module=fake_import),
    )
    with pytest.raises(WaveValidationError) as excinfo:
        resolve_wave("cargo.provision")
    assert "unknown reemote wave module 'cargo'" in str(excinfo.value)


def test_resolve_wave_falls_back_to_wave_submodule(monkeypatch):
    install_wave_module(monkeypatch, "synth_package")
    submodule = types.ModuleType("reemote.waves.synth_package.sample")
    submodule.sample = sample_wave
    monkeypatch.setitem(
        sys.modules, "reemote.waves.synth_package.sample", submodule
    )
    assert resolve_wave("synth_package.sample") is sample_wave


# ---------------------------------------------------------------------------
# wave_vars_model: factory signature and annotation
# ---------------------------------------------------------------------------


def test_wave_vars_model_accepts_string_annotation():
    def future_wave(v: "VarsSet[SampleVars]"):
        return sample_wave(v)

    assert wave_vars_model(future_wave, "synth.future_wave") is SampleVars


def test_wave_without_parameter_is_rejected():
    def no_param_wave():
        return sample_wave

    with pytest.raises(WaveValidationError) as excinfo:
        wave_vars_model(no_param_wave, "synth.no_param_wave")
    message = str(excinfo.value)
    assert "must take exactly one positional parameter" in message
    assert "VarsSet[CargoProvisionVars]" in message


def test_wave_with_two_parameters_is_rejected():
    def two_param_wave(v: VarsSet[SampleVars], extra: int):
        return sample_wave(v)

    with pytest.raises(WaveValidationError) as excinfo:
        wave_vars_model(two_param_wave, "synth.two_param_wave")
    assert "must take exactly one positional parameter" in str(excinfo.value)


def test_wave_with_varargs_is_rejected():
    def varargs_wave(*v: VarsSet[SampleVars]):
        return sample_wave

    with pytest.raises(WaveValidationError) as excinfo:
        wave_vars_model(varargs_wave, "synth.varargs_wave")
    assert "must take exactly one positional parameter" in str(excinfo.value)


def test_wave_with_keyword_only_parameter_is_rejected():
    def keyword_only_wave(*, v: VarsSet[SampleVars]):
        return sample_wave

    with pytest.raises(WaveValidationError) as excinfo:
        wave_vars_model(keyword_only_wave, "synth.keyword_only_wave")
    assert "must take exactly one positional parameter" in str(excinfo.value)


def test_unannotated_wave_parameter_is_rejected():
    def unannotated_wave(v):
        return sample_wave

    with pytest.raises(WaveValidationError) as excinfo:
        wave_vars_model(unannotated_wave, "synth.unannotated_wave")
    message = str(excinfo.value)
    assert "must be annotated VarsSet[RoleVarsModel]" in message


def test_wave_parameter_not_annotated_as_vars_set_is_rejected():
    def plain_model_wave(v: SampleVars):
        return sample_wave

    with pytest.raises(WaveValidationError) as excinfo:
        wave_vars_model(plain_model_wave, "synth.plain_model_wave")
    message = str(excinfo.value)
    assert "must be annotated VarsSet[RoleVarsModel]" in message
    assert "SampleVars" in message


def test_wave_vars_set_of_non_model_is_rejected():
    def non_model_wave(v: VarsSet[int]):
        return sample_wave

    with pytest.raises(WaveValidationError) as excinfo:
        wave_vars_model(non_model_wave, "synth.non_model_wave")
    message = str(excinfo.value)
    assert "must use a pydantic BaseModel in VarsSet[...]" in message


# ---------------------------------------------------------------------------
# resolve_wave_variables: defaults, inventory roles, overrides, errors
# ---------------------------------------------------------------------------


def test_wave_variables_use_model_defaults():
    from reemote.waves.cargo import CargoProvisionVars

    vars_set = resolve_wave_variables(
        CargoProvisionVars, "cargo.provision", [VALID_ENTRY]
    )
    assert vars_set.role == "cargo.provision"
    assert vars_set["ubuntu26"].present is True


def test_wave_variables_read_inventory_roles_under_full_wave_name():
    from reemote.waves.cargo import CargoProvisionVars

    inventory = [
        {**VALID_ENTRY, "roles": {"cargo.provision": {"present": False}}}
    ]
    vars_set = resolve_wave_variables(
        CargoProvisionVars, "cargo.provision", inventory
    )
    assert vars_set["ubuntu26"].present is False


def test_wave_variables_ignore_roles_keyed_by_module_only():
    from reemote.waves.cargo import CargoProvisionVars

    inventory = [{**VALID_ENTRY, "roles": {"cargo": {"present": False}}}]
    vars_set = resolve_wave_variables(
        CargoProvisionVars, "cargo.provision", inventory
    )
    assert vars_set["ubuntu26"].present is True


def test_wave_variables_override_wins_over_inventory_roles():
    from reemote.waves.cargo import CargoProvisionVars

    inventory = [
        {**VALID_ENTRY, "roles": {"cargo.provision": {"present": False}}}
    ]
    vars_set = resolve_wave_variables(
        CargoProvisionVars,
        "cargo.provision",
        inventory,
        overrides={"present": "True"},
    )
    assert vars_set["ubuntu26"].present is True


def test_wave_invalid_override_value_is_a_wave_validation_error():
    from reemote.waves.cargo import CargoProvisionVars

    with pytest.raises(WaveValidationError) as excinfo:
        resolve_wave_variables(
            CargoProvisionVars,
            "cargo.provision",
            [VALID_ENTRY],
            overrides={"present": "not-a-bool"},
        )
    message = str(excinfo.value)
    assert "invalid variables for wave 'cargo.provision'" in message
    assert "present" in message


def test_wave_unknown_inventory_role_key_is_a_wave_validation_error():
    from reemote.waves.cargo import CargoProvisionVars

    inventory = [
        {**VALID_ENTRY, "roles": {"cargo.provision": {"bogus": True}}}
    ]
    with pytest.raises(WaveValidationError) as excinfo:
        resolve_wave_variables(
            CargoProvisionVars, "cargo.provision", inventory
        )
    message = str(excinfo.value)
    assert "invalid variables for wave 'cargo.provision'" in message
    assert "bogus" in message


def test_wave_unknown_override_key_is_a_wave_validation_error():
    from reemote.waves.cargo import CargoProvisionVars

    with pytest.raises(WaveValidationError) as excinfo:
        resolve_wave_variables(
            CargoProvisionVars,
            "cargo.provision",
            [VALID_ENTRY],
            overrides={"bogus": "True"},
        )
    message = str(excinfo.value)
    assert "invalid variables for wave 'cargo.provision'" in message
    assert "bogus" in message


def test_wave_invalid_inventory_roles_schema_is_a_wave_validation_error():
    from reemote.waves.cargo import CargoProvisionVars

    inventory = [{**VALID_ENTRY, "roles": "not-a-mapping"}]
    with pytest.raises(WaveValidationError) as excinfo:
        resolve_wave_variables(
            CargoProvisionVars, "cargo.provision", inventory
        )
    assert "invalid variables for wave 'cargo.provision'" in str(
        excinfo.value
    )


# ---------------------------------------------------------------------------
# make_wave_deploy: factory call, deploy validation, error wrapping
# ---------------------------------------------------------------------------


def test_make_wave_deploy_for_real_cargo_provision():
    deploy = asyncio.run(
        make_wave_deploy(
            "cargo.provision", [VALID_ENTRY], {"present": "True"}
        )
    )
    assert callable(deploy)
    # An unsupported family returns before its first yield, so no request is
    # produced and no host is contacted.
    host = SimpleNamespace(name="ubuntu26", family="Arch")
    assert list(deploy(host)) == []


def test_make_wave_deploy_for_real_roles_apache():
    deploy = asyncio.run(
        make_wave_deploy(
            "roles.apache", [VALID_ENTRY], {"listen_port": "8080"}
        )
    )
    assert callable(deploy)


def test_make_wave_deploy_calls_factory_with_resolved_vars(monkeypatch):
    install_wave_module(monkeypatch, "synth_factory", sample=sample_wave)
    inventory = [
        {
            **VALID_ENTRY,
            "roles": {
                "synth_factory.sample": {
                    "present": False,
                    "tags": ["inv-a", "inv-b"],
                }
            },
        }
    ]
    deploy = asyncio.run(
        make_wave_deploy(
            "synth_factory.sample",
            inventory,
            {"tags": ("cli-a", "cli-b")},
        )
    )
    seen = deploy.vars
    assert seen.role == "synth_factory.sample"
    model = seen["ubuntu26"]
    assert model.present is False
    assert model.tags == ("cli-a", "cli-b")


def test_make_wave_deploy_awaits_async_factory(monkeypatch):
    async def async_wave(v: VarsSet[SampleVars]):
        return sample_wave(v)

    install_wave_module(monkeypatch, "synth_async", sample=async_wave)
    deploy = asyncio.run(
        make_wave_deploy("synth_async.sample", [VALID_ENTRY])
    )
    assert callable(deploy)
    assert deploy.vars.role == "synth_async.sample"


def test_make_wave_deploy_factory_failure_is_wrapped(monkeypatch):
    def raising_wave(v: VarsSet[SampleVars]):
        raise RuntimeError("first line\nsecond line")

    install_wave_module(monkeypatch, "synth_raising", sample=raising_wave)
    with pytest.raises(WaveValidationError) as excinfo:
        asyncio.run(
            make_wave_deploy("synth_raising.sample", [VALID_ENTRY])
        )
    message = str(excinfo.value)
    assert "wave 'synth_raising.sample' failed to build its deploy" in message
    assert "first line second line" in message
    assert "\n" not in message


def test_make_wave_deploy_async_factory_failure_is_wrapped(monkeypatch):
    async def raising_async_wave(v: VarsSet[SampleVars]):
        raise RuntimeError("first line\nsecond line")

    install_wave_module(
        monkeypatch, "synth_async_raising", sample=raising_async_wave
    )
    with pytest.raises(WaveValidationError) as excinfo:
        asyncio.run(
            make_wave_deploy("synth_async_raising.sample", [VALID_ENTRY])
        )
    message = str(excinfo.value)
    assert (
        "wave 'synth_async_raising.sample' failed to build its deploy"
        in message
    )
    assert "first line second line" in message
    assert "\n" not in message


def test_make_wave_deploy_empty_factory_error_uses_exception_type(monkeypatch):
    def raising_wave(v: VarsSet[SampleVars]):
        raise ValueError()

    install_wave_module(monkeypatch, "synth_empty", sample=raising_wave)
    with pytest.raises(WaveValidationError) as excinfo:
        asyncio.run(
            make_wave_deploy("synth_empty.sample", [VALID_ENTRY])
        )
    assert "ValueError" in str(excinfo.value)


def test_make_wave_deploy_non_callable_result_is_wrapped(monkeypatch):
    def non_callable_wave(v: VarsSet[SampleVars]):
        return 42

    install_wave_module(monkeypatch, "synth_value", sample=non_callable_wave)
    with pytest.raises(WaveValidationError) as excinfo:
        asyncio.run(
            make_wave_deploy("synth_value.sample", [VALID_ENTRY])
        )
    message = str(excinfo.value)
    assert "is not callable" in message
    assert "synth_value.sample" in message


def test_make_wave_deploy_wrong_signature_result_is_wrapped(monkeypatch):
    def two_param_deploy_wave(v: VarsSet[SampleVars]):
        def deploy(host, extra):
            if False:
                yield None

        return deploy

    install_wave_module(
        monkeypatch, "synth_signature", sample=two_param_deploy_wave
    )
    with pytest.raises(WaveValidationError) as excinfo:
        asyncio.run(
            make_wave_deploy("synth_signature.sample", [VALID_ENTRY])
        )
    message = str(excinfo.value)
    assert "must take exactly one positional parameter (the host)" in message


def test_make_wave_deploy_bad_return_annotation_result_is_wrapped(monkeypatch):
    def non_generator_wave(v: VarsSet[SampleVars]):
        def deploy(host) -> int:
            return 1

        return deploy

    install_wave_module(
        monkeypatch, "synth_return", sample=non_generator_wave
    )
    with pytest.raises(WaveValidationError) as excinfo:
        asyncio.run(
            make_wave_deploy("synth_return.sample", [VALID_ENTRY])
        )
    message = str(excinfo.value)
    assert "must return a Generator of requests" in message


def test_make_wave_deploy_reports_resolution_error_before_calling(monkeypatch):
    called = []

    def sample(v: VarsSet[SampleVars]):
        called.append(v)
        return sample_wave(v)

    install_wave_module(monkeypatch, "synth_unused", sample=sample)
    with pytest.raises(WaveValidationError):
        asyncio.run(
            make_wave_deploy("synth_unused.NoSuchWave", [VALID_ENTRY])
        )
    assert called == []
