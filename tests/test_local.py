# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.local``: local Python-file wave loading.

Everything runs offline: the real AST validation, module loading, pydantic
variable resolution and deploy validation are exercised against temporary
wave files, while ``reemote_cli.main.execute_waves`` is stubbed for the CLI
flows.
"""

import asyncio
import codecs
import sys
from types import SimpleNamespace

import pytest

from reemote_cli import main as main_module
from reemote_cli.errors import DeployLoadError, WaveValidationError
from reemote_cli.local import make_local_wave_deploy
from reemote_cli.main import main

from .conftest import VALID_ENTRY

BASE_MODEL = '''\
class HelloVars(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    present: bool = True
    tags: tuple[str, ...] = ()
'''

BASE_WAVE = '''\
def hello(v: VarsSet[HelloVars]) -> Deploy:
    SEEN.append(v)

    def deploy(host: Host) -> Generator[StageItem, Any]:
        if False:
            yield None

    return deploy
'''


def wave_source(
    *,
    header="",
    generator_import="from collections.abc import Generator\n",
    model=BASE_MODEL,
    wave=BASE_WAVE,
    exports='__all__ = ["HelloVars", "hello"]',
    extra="",
):
    """Build a local wave module source with replaceable parts."""
    return (
        header
        + generator_import
        + "from typing import Any\n"
        "\n"
        "from pydantic import AliasChoices, BaseModel, ConfigDict, Field\n"
        "from reemote import Deploy, Host, StageItem, VarsSet\n"
        "\n"
        "SEEN = []\n"
        "\n"
        f"{model}\n"
        f"{wave}\n"
        f"{exports}\n"
        f"{extra}\n"
    )


def write_wave(tmp_path, source, name="wave.py", encoding="utf-8"):
    """Write wave ``source`` to a temporary file and return its path."""
    path = tmp_path / name
    path.write_text(source, encoding=encoding)
    return path


def loaded_module(path):
    """Return the module registered for a loaded local wave path."""
    for name, module in sys.modules.items():
        if name.startswith("reemote_local_") and getattr(
            module, "__file__", None
        ) == str(path):
            return module
    raise KeyError(path)


def load_deploy(path, inventory=None, overrides=None, wave_name="hello"):
    """Load a local wave through ``make_local_wave_deploy``."""
    return asyncio.run(
        make_local_wave_deploy(
            path,
            wave_name,
            [VALID_ENTRY] if inventory is None else inventory,
            overrides,
        )
    )


class StubWaveReport:
    """Minimal WaveReport stand-in for the local CLI flow."""

    def __init__(self):
        self.show_outcomes_calls = []
        self.show_commands_calls = []

    def tree(self, *, show_outcomes=True, show_commands=False):
        self.show_outcomes_calls.append(show_outcomes)
        self.show_commands_calls.append(show_commands)
        return "wave-tree"

    def merged(self):
        return SimpleNamespace(log=[])


class StubWavesDriver:
    """In-memory replacement for ``reemote_cli.main.execute_waves``."""

    def __init__(self):
        self.calls = []
        self.reports = []

    async def __call__(self, inventory, deploy, dry=False, *, on_trace=None):
        self.calls.append(
            {
                "inventory": inventory,
                "deploy": deploy,
                "dry": dry,
                "on_trace": on_trace,
            }
        )
        report = StubWaveReport()
        self.reports.append(report)
        return report, []


def test_wave_dry_heading_keeps_preview_wave_driver_prefix():
    # The StubWavesDriver CLI tests in this module assert only this stable
    # prefix, so the wording after it may follow the preview semantics.
    assert main_module.WAVES_DRY_HEADING.startswith(
        "--> Preview (wave driver"
    )


# ---------------------------------------------------------------------------
# Loading, overrides and role binding
# ---------------------------------------------------------------------------


def test_loads_local_wave_and_returns_deploy(tmp_path):
    path = write_wave(tmp_path, wave_source())
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []
    seen = loaded_module(path).SEEN[-1]
    assert seen.role == "hello"
    assert seen["ubuntu26"].present is True
    assert seen["ubuntu26"].tags == ()


NO_VARS_WAVE = '''\
def hello() -> Deploy:
    SEEN.append("called")

    def deploy(host: Host) -> Generator[StageItem, Any]:
        if False:
            yield None

    return deploy
'''


def test_loads_local_wave_without_vars_set(tmp_path):
    path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=NO_VARS_WAVE,
            exports='__all__ = ["hello"]',
        ),
    )
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []
    assert loaded_module(path).SEEN == ["called"]


def test_wave_without_vars_set_ignores_inventory_roles(tmp_path):
    path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=NO_VARS_WAVE,
            exports='__all__ = ["hello"]',
        ),
    )
    inventory = [{**VALID_ENTRY, "roles": {"hello": {"present": False}}}]
    deploy = load_deploy(path, inventory=inventory)
    assert callable(deploy)
    assert loaded_module(path).SEEN == ["called"]


def test_wave_without_vars_set_rejects_overrides(tmp_path):
    path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=NO_VARS_WAVE,
            exports='__all__ = ["hello"]',
        ),
    )
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path, overrides={"present": "True"})
    message = str(excinfo.value)
    assert "local wave 'hello'" in message
    assert "does not declare VarsSet variables" in message
    assert "-D overrides are not accepted" in message
    assert loaded_module(path).SEEN == []


def test_wave_without_vars_set_invalid_all_type_is_rejected(tmp_path):
    path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=NO_VARS_WAVE,
            exports='__all__ = "hello"',
        ),
    )
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert "has an invalid __all__" in str(excinfo.value)


def test_wave_without_vars_set_missing_wave_export_is_rejected(tmp_path):
    path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=NO_VARS_WAVE,
            exports='__all__ = ["HelloVars"]',
        ),
    )
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert "must export 'hello' in __all__" in str(excinfo.value)


def test_wave_without_vars_set_without_annotations_is_accepted(tmp_path):
    wave = (
        "def hello():\n"
        '    SEEN.append("called")\n'
        "\n"
        "    def deploy(host):\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
    )
    path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=wave,
            exports='__all__ = ["hello"]',
        ),
    )
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []
    assert loaded_module(path).SEEN == ["called"]


def test_wave_with_vars_set_allows_missing_return_and_deploy_annotations(
    tmp_path,
):
    wave = (
        "def hello(v: VarsSet[HelloVars]):\n"
        "    SEEN.append(v)\n"
        "\n"
        "    def deploy(host):\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []
    assert loaded_module(path).SEEN[-1].role == "hello"


def test_wave_without_vars_set_invalid_nested_deploy_is_rejected(
    tmp_path,
):
    wave = (
        "def hello() -> Deploy:\n"
        "    SEEN.append(\"called\")\n"
        "\n"
        "    def deploy(host: str) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
    )
    path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=wave,
            exports='__all__ = ["hello"]',
        ),
    )
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert "must annotate its parameter as Host" in str(excinfo.value)


def test_async_wave_without_vars_set_is_awaited(tmp_path):
    wave = (
        "async def hello() -> Deploy:\n"
        "    SEEN.append(\"called\")\n"
        "    return await async_deploy()\n"
        "\n"
        "\n"
        "async def async_deploy():\n"
        "    def deploy(host: Host) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
    )
    path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=wave,
            exports='__all__ = ["hello"]',
        ),
    )
    deploy = load_deploy(path)
    assert callable(deploy)
    assert loaded_module(path).SEEN == ["called"]


def test_override_is_validated_and_applied(tmp_path):
    path = write_wave(tmp_path, wave_source())
    load_deploy(
        path,
        overrides={"present": "False", "tags": ["cli-a", "cli-b"]},
    )
    seen = loaded_module(path).SEEN[-1]
    assert seen["ubuntu26"].present is False
    assert seen["ubuntu26"].tags == ("cli-a", "cli-b")


def test_inventory_roles_bind_under_wave_name(tmp_path):
    path = write_wave(tmp_path, wave_source())
    inventory = [
        {
            **VALID_ENTRY,
            "roles": {"hello": {"present": False, "tags": ["inv"]}},
        }
    ]
    load_deploy(path, inventory=inventory)
    seen = loaded_module(path).SEEN[-1]
    assert seen.role == "hello"
    assert seen["ubuntu26"].present is False
    assert seen["ubuntu26"].tags == ("inv",)


def test_inventory_roles_dotted_name_is_not_the_local_role_key(tmp_path):
    path = write_wave(tmp_path, wave_source())
    inventory = [
        {**VALID_ENTRY, "roles": {"develop.hello": {"present": False}}}
    ]
    load_deploy(path, inventory=inventory)
    seen = loaded_module(path).SEEN[-1]
    assert seen["ubuntu26"].present is True


def test_override_wins_over_inventory_roles(tmp_path):
    path = write_wave(tmp_path, wave_source())
    inventory = [{**VALID_ENTRY, "roles": {"hello": {"present": False}}}]
    load_deploy(path, inventory=inventory, overrides={"present": "True"})
    assert loaded_module(path).SEEN[-1]["ubuntu26"].present is True


def test_async_wave_factory_is_awaited(tmp_path):
    source = wave_source(
        wave="async def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "    return await async_deploy()\n"
        "\n"
        "\n"
        "async def async_deploy():\n"
        "    def deploy(host: Host) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
    )
    path = write_wave(tmp_path, source)
    deploy = load_deploy(path)
    assert callable(deploy)
    assert loaded_module(path).SEEN[-1].role == "hello"


def test_typing_generator_return_annotation_is_accepted(tmp_path):
    source = wave_source(generator_import="from typing import Generator\n")
    path = write_wave(tmp_path, source)
    deploy = load_deploy(path)
    assert callable(deploy)


def test_async_helper_built_deploy_is_rejected(tmp_path):
    wave = (
        "def make_deploy():\n"
        "    async def deploy(host: Host) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
        "\n"
        "\n"
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "    return make_deploy()\n"
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert "must be a synchronous generator function" in str(excinfo.value)


def test_same_basename_files_in_different_directories_do_not_collide(
    tmp_path,
):
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first_dir.mkdir()
    second_dir.mkdir()
    first = write_wave(first_dir, wave_source(extra='MARKER = "first"\n'))
    second = write_wave(second_dir, wave_source(extra='MARKER = "second"\n'))
    first_deploy = load_deploy(first)
    second_deploy = load_deploy(second)
    assert callable(first_deploy) and callable(second_deploy)
    assert loaded_module(first).MARKER == "first"
    assert loaded_module(second).MARKER == "second"
    assert loaded_module(first) is not loaded_module(second)


def test_nested_deploy_with_explicit_none_return_parameter_is_accepted(
    tmp_path,
):
    wave = (
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "\n"
        "    def deploy(\n"
        "        host: Host\n"
        "    ) -> Generator[StageItem, Any, None]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []


def test_pep563_callable_object_deploy_is_accepted(tmp_path):
    wave = (
        "class Deployer:\n"
        "    def __call__(\n"
        "        self, host: Host\n"
        "    ) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "\n"
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "    return Deployer()\n"
    )
    source = wave_source(
        header="from __future__ import annotations\n",
        wave=wave,
    )
    path = write_wave(tmp_path, source)
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []


def test_pep563_partial_deploy_is_accepted(tmp_path):
    wave = (
        "def base_deploy(\n"
        "    label: str, host: Host\n"
        ") -> Generator[StageItem, Any]:\n"
        "    if False:\n"
        "        yield None\n"
        "\n"
        "\n"
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        '    return functools.partial(base_deploy, "x")\n'
    )
    source = wave_source(
        header="from __future__ import annotations\nimport functools\n",
        wave=wave,
    )
    path = write_wave(tmp_path, source)
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []


def test_helper_built_deploy_is_accepted(tmp_path):
    source = wave_source(
        wave="def make_deploy():\n"
        "    def deploy(host: Host) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
        "\n"
        "\n"
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "    return make_deploy()\n"
    )
    path = write_wave(tmp_path, source)
    deploy = load_deploy(path)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []


def test_helper_built_unannotated_deploy_is_accepted(tmp_path):
    wave = (
        "def make_deploy():\n"
        "    def deploy(host):\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
        "\n"
        "\n"
        "def hello() -> Deploy:\n"
        "    return make_deploy()\n"
    )
    path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=wave,
            exports='__all__ = ["hello"]',
        ),
    )
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []


def test_helper_built_deploy_with_wrong_parameter_annotation_is_rejected(
    tmp_path,
):
    wave = (
        "def make_deploy():\n"
        "    def deploy(host: int) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
        "\n"
        "\n"
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "    return make_deploy()\n"
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert "must annotate its parameter as Host" in str(excinfo.value)


def test_unused_valid_module_deploy_does_not_mask_invalid_returned_deploy(
    tmp_path,
):
    source = wave_source(
        wave="def deploy(host: Host) -> Generator[StageItem, Any]:\n"
        "    if False:\n"
        "        yield None\n"
        "\n"
        "\n"
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "\n"
        "    def bad(host: Host) -> Generator[StageItem]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return bad\n"
    )
    path = write_wave(tmp_path, source)
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    message = str(excinfo.value)
    assert "must return Generator[StageItem, Any]" in message


def test_unused_nested_valid_deploy_does_not_mask_invalid_returned_deploy(
    tmp_path,
):
    source = wave_source(
        wave="def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "\n"
        "    def deploy(host: Host) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    def bad(host: Host) -> Generator[StageItem]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return bad\n"
    )
    path = write_wave(tmp_path, source)
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert "must return Generator[StageItem, Any]" in str(excinfo.value)


# ---------------------------------------------------------------------------
# AST validation: wave signature, variables class and deploy signature
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "wave,expected",
    [
        ("X = 1\n", "no wave function named 'hello'"),
        (
            "def hello(v: HelloVars) -> Deploy:\n    return None\n",
            "must have signature def hello(v: VarsSet[VarsClass]) -> Deploy",
        ),
        (
            "def hello(v: VarsSet[HelloVars], extra: int) -> Deploy:\n"
            "    return None\n",
            "must take exactly one positional parameter",
        ),
        (
            "def hello(v: VarsSet[HelloVars]) -> int:\n    return None\n",
            "must return Deploy",
        ),
        (
            "def hello(*, v: VarsSet[HelloVars]) -> Deploy:\n"
            "    return None\n",
            "must take exactly one positional parameter",
        ),
    ],
)
def test_invalid_wave_signature_is_rejected(tmp_path, wave, expected):
    path = write_wave(tmp_path, wave_source(wave=wave))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert expected in str(excinfo.value)


def test_missing_variables_class_is_rejected(tmp_path):
    source = wave_source(
        wave="def hello(v: VarsSet[MissingVars]) -> Deploy:\n"
        "    return None\n",
        exports='__all__ = ["MissingVars", "hello"]',
    )
    path = write_wave(tmp_path, source)
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    message = str(excinfo.value)
    assert "variables class 'MissingVars'" in message
    assert "is not defined" in message


def test_imported_variables_class_is_accepted(tmp_path, monkeypatch):
    module_name = "shared_vars_direct"
    shared = tmp_path / f"{module_name}.py"
    shared.write_text(
        "from pydantic import BaseModel, ConfigDict\n\n" + BASE_MODEL,
        encoding="utf-8",
    )
    monkeypatch.delitem(sys.modules, module_name, raising=False)
    monkeypatch.syspath_prepend(str(tmp_path))
    source = wave_source(
        header=f"from {module_name} import HelloVars\n",
        model="",
    )
    path = write_wave(tmp_path, source)
    deploy = load_deploy(path)
    assert callable(deploy)
    assert loaded_module(path).SEEN[-1].role == "hello"


def test_aliased_imported_variables_class_is_accepted(tmp_path, monkeypatch):
    module_name = "shared_vars_aliased"
    shared = tmp_path / f"{module_name}.py"
    shared.write_text(
        "from pydantic import BaseModel, ConfigDict\n\n" + BASE_MODEL,
        encoding="utf-8",
    )
    monkeypatch.delitem(sys.modules, module_name, raising=False)
    monkeypatch.syspath_prepend(str(tmp_path))
    source = wave_source(
        header=(
            f"from {module_name} import HelloVars as HelloAlias\n"
        ),
        model="",
        wave=BASE_WAVE.replace("HelloVars", "HelloAlias"),
        exports='__all__ = ["HelloAlias", "hello"]',
    )
    path = write_wave(tmp_path, source)
    deploy = load_deploy(path)
    assert callable(deploy)
    assert loaded_module(path).SEEN[-1].role == "hello"


def test_star_imported_variables_class_is_accepted(tmp_path, monkeypatch):
    module_name = "shared_vars_star"
    shared = tmp_path / f"{module_name}.py"
    shared.write_text(
        "from pydantic import BaseModel, ConfigDict\n\n" + BASE_MODEL,
        encoding="utf-8",
    )
    monkeypatch.delitem(sys.modules, module_name, raising=False)
    monkeypatch.syspath_prepend(str(tmp_path))
    source = wave_source(
        header=f"from {module_name} import *\n",
        model="",
    )
    path = write_wave(tmp_path, source)
    deploy = load_deploy(path)
    assert callable(deploy)
    assert loaded_module(path).SEEN[-1].role == "hello"


def test_non_pydantic_variables_class_is_rejected(tmp_path):
    source = wave_source(model="class HelloVars:\n    pass\n")
    path = write_wave(tmp_path, source)
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert "must use a pydantic BaseModel" in str(excinfo.value)


def test_async_nested_deploy_is_rejected(tmp_path):
    wave = (
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "\n"
        "    async def deploy(host: Host) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert "must be a synchronous generator function" in str(excinfo.value)


@pytest.mark.parametrize(
    "deploy_def,expected",
    [
        (
            "def deploy(host: str) -> Generator[StageItem, Any]:\n"
            "        if False:\n"
            "            yield None\n",
            "must annotate its parameter as Host",
        ),
        (
            "def deploy(host: Host) -> Generator[StageItem]:\n"
            "        if False:\n"
            "            yield None\n",
            "must return Generator[StageItem, Any]",
        ),
        (
            "def deploy(host: Host) -> int:\n"
            "        if False:\n"
            "            yield None\n",
            "must return Generator[StageItem, Any]",
        ),
    ],
)
def test_invalid_nested_deploy_signature_is_rejected(
    tmp_path, deploy_def, expected
):
    wave = (
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "\n"
        f"    {deploy_def}"
        "\n"
        "    return deploy\n"
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert expected in str(excinfo.value)


@pytest.mark.parametrize(
    "deploy_def",
    [
        "def deploy(host) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n",
        "def deploy(host: Host):\n"
        "        if False:\n"
        "            yield None\n",
        "def deploy(host):\n"
        "        if False:\n"
        "            yield None\n",
    ],
)
def test_nested_deploy_with_optional_annotations_is_accepted(
    tmp_path, deploy_def
):
    wave = (
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "\n"
        f"    {deploy_def}"
        "\n"
        "    return deploy\n"
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []


def test_non_generator_returned_deploy_is_rejected(tmp_path):
    wave = (
        "def make_deploy():\n"
        "    def deploy(host: Host) -> Generator[StageItem, Any]:\n"
        "        return []\n"
        "\n"
        "    return deploy\n"
        "\n"
        "\n"
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "    return make_deploy()\n"
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert "must be a synchronous generator function" in str(excinfo.value)


def test_pep563_type_checking_only_annotations_are_accepted(tmp_path):
    source = (
        "from __future__ import annotations\n"
        "from typing import TYPE_CHECKING, Any\n"
        "\n"
        "from pydantic import BaseModel, ConfigDict\n"
        "from reemote import VarsSet\n"
        "\n"
        "if TYPE_CHECKING:\n"
        "    from collections.abc import Generator\n"
        "    from reemote import Deploy, Host, StageItem\n"
        "\n"
        "class HelloVars(BaseModel):\n"
        "    model_config = ConfigDict(frozen=True, extra=\"forbid\")\n"
        "    present: bool = True\n"
        "\n"
        "SEEN = []\n"
        "\n"
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "\n"
        "    def deploy(host: Host) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
        "\n"
        '__all__ = ["HelloVars", "hello"]\n'
    )
    path = write_wave(tmp_path, source)
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []


def test_import_aliases_for_annotations_are_accepted(tmp_path):
    wave = (
        "def hello() -> D:\n"
        "\n"
        "    def deploy(host: H) -> Gen[SI, A]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
    )
    source = wave_source(
        model="",
        wave=wave,
        exports='__all__ = ["hello"]',
        generator_import="",
    ).replace(
        "from reemote import Deploy, Host, StageItem, VarsSet\n",
        "from collections.abc import Generator as Gen\n"
        "from reemote import Deploy as D, Host as H, StageItem as SI, "
        "VarsSet\n"
        "from typing import Any as A\n",
    )
    path = write_wave(tmp_path, source)
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []


def test_returned_deploy_wrong_arity_uses_stageitem_contract(tmp_path):
    wave = (
        "def make_deploy():\n"
        "    def deploy(\n"
        "        host: Host, extra: int\n"
        "    ) -> Generator[StageItem, Any]:\n"
        "        if False:\n"
        "            yield None\n"
        "\n"
        "    return deploy\n"
        "\n"
        "\n"
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    SEEN.append(v)\n"
        "    return make_deploy()\n"
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    message = str(excinfo.value)
    assert "write def deploy(host: Host) -> Generator[StageItem, Any]:" in (
        message
    )
    assert "-> Generator[OperationRequest]:" not in message


# ---------------------------------------------------------------------------
# __all__ exports
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exports,expected",
    [
        (
            '__all__ = "HelloVars"',
            "has an invalid __all__",
        ),
        (
            "__all__ = None",
            "has an invalid __all__",
        ),
        (
            '__all__ = ["HelloVars", 42]',
            "has an invalid __all__",
        ),
        (
            '__all__ = ["HelloVars"]',
            "must export 'hello' in __all__",
        ),
        (
            '__all__ = ["Other"]',
            "must export 'HelloVars' and 'hello' in __all__",
        ),
        (
            'NAMES = ["hello"]\n__all__ = NAMES',
            "must export 'HelloVars' in __all__",
        ),
    ],
)
def test_invalid_or_incomplete_all_is_rejected(tmp_path, exports, expected):
    path = write_wave(tmp_path, wave_source(exports=exports))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert expected in str(excinfo.value)


def test_wave_without_all_is_accepted(tmp_path):
    path = write_wave(tmp_path, wave_source(exports=""))
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []
    assert loaded_module(path).SEEN[-1].role == "hello"


def test_wave_without_vars_set_without_all_is_accepted(tmp_path):
    path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=NO_VARS_WAVE,
            exports="",
        ),
    )
    deploy = load_deploy(path)
    assert callable(deploy)
    assert list(deploy(SimpleNamespace(name="ubuntu26"))) == []
    assert loaded_module(path).SEEN == ["called"]


@pytest.mark.parametrize(
    "exports",
    [
        '__all__ = ["HelloVars"]\n__all__ += ["hello"]',
        '__all__ = ["HelloVars"] + ["hello"]',
        '__all__ = ("HelloVars", "hello")',
        'if True:\n    __all__ = ["HelloVars", "hello"]\n'
        'else:\n    __all__ = ["HelloVars"]',
        'NAMES = ["HelloVars", "hello"]\n__all__ = NAMES',
        '__all__ = ["HelloVars"]\n__all__.append("hello")',
    ],
)
def test_dynamic_or_combined_all_is_accepted(tmp_path, exports):
    path = write_wave(tmp_path, wave_source(exports=exports))
    deploy = load_deploy(path)
    assert callable(deploy)
    assert loaded_module(path).SEEN[-1].role == "hello"


def test_non_callable_wave_rebinding_is_rejected(tmp_path):
    path = write_wave(tmp_path, wave_source(extra="hello = 42\n"))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    message = str(excinfo.value)
    assert "wave 'hello'" in message
    assert "is not callable" in message


# ---------------------------------------------------------------------------
# Source decoding and file errors
# ---------------------------------------------------------------------------


def test_missing_file_is_a_deploy_load_error(tmp_path):
    path = tmp_path / "missing.py"
    with pytest.raises(DeployLoadError) as excinfo:
        load_deploy(path)
    assert "local wave file does not exist" in str(excinfo.value)


def test_syntax_error_is_a_deploy_load_error(tmp_path):
    path = write_wave(tmp_path, "def broken(:\n")
    with pytest.raises(DeployLoadError) as excinfo:
        load_deploy(path)
    assert "is not valid Python" in str(excinfo.value)


def test_module_level_exception_is_a_deploy_load_error(tmp_path):
    path = write_wave(
        tmp_path, wave_source(extra='raise RuntimeError("boom")\n')
    )
    with pytest.raises(DeployLoadError) as excinfo:
        load_deploy(path)
    message = str(excinfo.value)
    assert "error executing local wave file" in message
    assert "boom" in message


def test_non_utf8_source_is_a_deploy_load_error(tmp_path):
    path = tmp_path / "wave.py"
    path.write_bytes(b"\xff\xfe\x00not python")
    with pytest.raises(DeployLoadError) as excinfo:
        load_deploy(path)
    assert "is not valid Python" in str(excinfo.value)


def test_utf8_bom_source_is_accepted(tmp_path):
    path = tmp_path / "wave.py"
    path.write_bytes(codecs.BOM_UTF8 + wave_source().encode("utf-8"))
    deploy = load_deploy(path)
    assert callable(deploy)
    assert loaded_module(path).SEEN[-1].role == "hello"


def test_pep263_latin1_source_is_accepted(tmp_path):
    source = wave_source(
        header="# -*- coding: latin-1 -*-\n",
        extra='LABEL = "caf\xe9"\n',
    )
    path = tmp_path / "wave.py"
    path.write_bytes(source.encode("latin-1"))
    deploy = load_deploy(path)
    assert callable(deploy)
    assert loaded_module(path).LABEL == "café"


# ---------------------------------------------------------------------------
# Variable validation, aliases and secret redaction
# ---------------------------------------------------------------------------


def test_unknown_override_key_is_rejected(tmp_path):
    path = write_wave(tmp_path, wave_source())
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path, overrides={"bogus": "x"})
    message = str(excinfo.value)
    assert "unknown variable 'bogus' for local wave 'hello'" in message
    assert "present" in message and "tags" in message


def test_pydantic_field_alias_and_validation_alias_are_accepted(tmp_path):
    model = (
        "class HelloVars(BaseModel):\n"
        "    model_config = ConfigDict(frozen=True, extra=\"forbid\")\n"
        "    enabled: bool = Field(default=True, alias=\"switch\")\n"
        "    label: str = Field(\n"
        "        default=\"default\",\n"
        "        validation_alias=AliasChoices(\"name\", \"title\"),\n"
        "    )\n"
    )
    path = write_wave(tmp_path, wave_source(model=model))
    load_deploy(
        path,
        overrides={"switch": "false", "name": "greeting"},
    )
    seen = loaded_module(path).SEEN[-1]["ubuntu26"]
    assert seen.enabled is False
    assert seen.label == "greeting"

    # Aliases also validate when the inventory is empty.
    deploy = load_deploy(
        path,
        inventory=[],
        overrides={"switch": "true", "title": "other"},
    )
    assert callable(deploy)


def test_alias_field_name_is_rejected_without_validate_by_name(tmp_path):
    model = (
        "class HelloVars(BaseModel):\n"
        '    model_config = ConfigDict(extra="ignore")\n'
        '    enabled: bool = Field(default=True, alias="switch")\n'
    )
    path = write_wave(tmp_path, wave_source(model=model))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path, overrides={"enabled": "false"})
    message = str(excinfo.value)
    assert "unknown variable 'enabled'" in message
    assert "switch" in message
    load_deploy(path, overrides={"switch": "false"})
    assert loaded_module(path).SEEN[-1]["ubuntu26"].enabled is False


def test_alias_is_rejected_when_validation_alias_is_defined(tmp_path):
    model = (
        "class HelloVars(BaseModel):\n"
        '    model_config = ConfigDict(extra="forbid")\n'
        "    label: str = Field(\n"
        '        default="",\n'
        '        alias="bee",\n'
        '        validation_alias=AliasChoices("bname", "btitle"),\n'
        "    )\n"
    )
    path = write_wave(tmp_path, wave_source(model=model))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path, overrides={"bee": "secret"})
    assert "unknown variable 'bee'" in str(excinfo.value)
    load_deploy(path, overrides={"btitle": "ok"})
    assert loaded_module(path).SEEN[-1]["ubuntu26"].label == "ok"


def test_populate_by_name_accepts_field_name_and_alias(tmp_path):
    model = (
        "class HelloVars(BaseModel):\n"
        "    model_config = ConfigDict(populate_by_name=True)\n"
        '    enabled: bool = Field(default=True, alias="switch")\n'
    )
    path = write_wave(tmp_path, wave_source(model=model))
    load_deploy(path, overrides={"enabled": "false"})
    assert loaded_module(path).SEEN[-1]["ubuntu26"].enabled is False
    load_deploy(path, overrides={"switch": "false"})
    assert loaded_module(path).SEEN[-1]["ubuntu26"].enabled is False


def test_alias_rejected_when_validate_by_alias_disabled(tmp_path):
    model = (
        "class HelloVars(BaseModel):\n"
        "    model_config = ConfigDict(\n"
        "        validate_by_alias=False, validate_by_name=True\n"
        "    )\n"
        '    enabled: bool = Field(default=True, alias="switch")\n'
    )
    path = write_wave(tmp_path, wave_source(model=model))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path, overrides={"switch": "false"})
    assert "unknown variable 'switch'" in str(excinfo.value)
    load_deploy(path, overrides={"enabled": "false"})
    assert loaded_module(path).SEEN[-1]["ubuntu26"].enabled is False


def test_empty_inventory_still_validates_overrides(tmp_path):
    path = write_wave(tmp_path, wave_source())
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(
            path,
            inventory=[],
            overrides={"present": "super-secret-bool"},
        )
    message = str(excinfo.value)
    assert "invalid variables for local wave 'hello'" in message
    assert "present" in message
    assert "super-secret-bool" not in message
    assert "input_value" not in message
    assert "errors.pydantic.dev" not in message


def test_invalid_override_error_redacts_value(tmp_path):
    path = write_wave(tmp_path, wave_source())
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path, overrides={"present": "super-secret-bool"})
    message = str(excinfo.value)
    assert "invalid variables for local wave 'hello'" in message
    assert "present" in message
    assert "super-secret-bool" not in message
    assert "input_value" not in message
    assert "errors.pydantic.dev" not in message


@pytest.mark.parametrize("inventory", [[VALID_ENTRY], []])
def test_missing_required_field_is_rejected(tmp_path, inventory):
    model = (
        "class HelloVars(BaseModel):\n"
        "    model_config = ConfigDict(frozen=True, extra=\"forbid\")\n"
        "    token: str\n"
    )
    path = write_wave(tmp_path, wave_source(model=model))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path, inventory=inventory)
    message = str(excinfo.value)
    assert "invalid variables for local wave 'hello'" in message
    assert "token" in message
    assert "Field required" in message


def test_factory_failure_is_wrapped_one_line(tmp_path):
    wave = (
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        '    raise RuntimeError("first line\\nsecond line")\n'
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    message = str(excinfo.value)
    assert "local wave 'hello'" in message
    assert "failed to build its deploy" in message
    assert "first line second line" in message
    assert "\n" not in message


def test_factory_pydantic_error_is_redacted(tmp_path):
    wave = (
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        '    HelloVars.model_validate({"present": "super-secret-bool"})\n'
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    message = str(excinfo.value)
    assert "failed to build its deploy" in message
    assert "present" in message
    assert "super-secret-bool" not in message
    assert "input_value" not in message
    assert "errors.pydantic.dev" not in message
    assert "\n" not in message


def test_empty_factory_error_uses_exception_type(tmp_path):
    wave = (
        "def hello(v: VarsSet[HelloVars]) -> Deploy:\n"
        "    raise ValueError()\n"
    )
    path = write_wave(tmp_path, wave_source(wave=wave))
    with pytest.raises(WaveValidationError) as excinfo:
        load_deploy(path)
    assert "ValueError" in str(excinfo.value)


# ---------------------------------------------------------------------------
# CLI wiring: main local through the wave driver
# ---------------------------------------------------------------------------


def test_main_local_dry_runs_wave_driver(
    tmp_path, write_inventory, monkeypatch, capsys
):
    stub = StubWavesDriver()
    monkeypatch.setattr(main_module, "execute_waves", stub)
    inventory_path = write_inventory([VALID_ENTRY])
    wave_path = write_wave(tmp_path, wave_source())

    exit_code = main(
        [
            "local",
            str(inventory_path),
            str(wave_path),
            "hello",
            "-D",
            "present=False",
            "-D",
            "tags=cli-a,cli-b",
            "--dry",
        ]
    )
    assert exit_code == 0
    assert [call["dry"] for call in stub.calls] == [True]
    assert stub.calls[0]["inventory"] == [VALID_ENTRY]
    assert callable(stub.calls[0]["deploy"])
    seen = loaded_module(wave_path).SEEN[-1]
    assert seen.role == "hello"
    assert seen["ubuntu26"].present is False
    assert seen["ubuntu26"].tags == ("cli-a", "cli-b")
    assert stub.reports[0].show_outcomes_calls == [False]
    out = capsys.readouterr().out
    assert "--> Preview (wave driver" in out
    assert "wave-tree" in out


def test_main_local_uses_inventory_roles_under_wave_name(
    tmp_path, write_inventory, monkeypatch, capsys
):
    stub = StubWavesDriver()
    monkeypatch.setattr(main_module, "execute_waves", stub)
    inventory_path = write_inventory(
        [{**VALID_ENTRY, "roles": {"hello": {"present": False}}}]
    )
    wave_path = write_wave(tmp_path, wave_source())

    exit_code = main(
        [
            "local",
            "-v",
            str(inventory_path),
            str(wave_path),
            "hello",
            "--dry",
        ]
    )
    assert exit_code == 0
    seen = loaded_module(wave_path).SEEN[-1]
    assert seen["ubuntu26"].present is False
    assert stub.reports[0].show_outcomes_calls == [True]


def test_main_local_without_vars_set_runs_wave_driver(
    tmp_path, write_inventory, monkeypatch, capsys
):
    stub = StubWavesDriver()
    monkeypatch.setattr(main_module, "execute_waves", stub)
    inventory_path = write_inventory([VALID_ENTRY])
    wave_path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=NO_VARS_WAVE,
            exports='__all__ = ["hello"]',
        ),
    )

    exit_code = main(
        ["local", str(inventory_path), str(wave_path), "hello", "--dry"]
    )
    assert exit_code == 0
    assert [call["dry"] for call in stub.calls] == [True]
    assert callable(stub.calls[0]["deploy"])
    assert loaded_module(wave_path).SEEN == ["called"]
    out = capsys.readouterr().out
    assert "--> Preview (wave driver" in out
    assert "wave-tree" in out


def test_main_local_without_vars_set_rejects_override_before_execution(
    tmp_path, write_inventory, monkeypatch, capsys
):
    stub = StubWavesDriver()
    monkeypatch.setattr(main_module, "execute_waves", stub)
    inventory_path = write_inventory([VALID_ENTRY])
    wave_path = write_wave(
        tmp_path,
        wave_source(
            model="",
            wave=NO_VARS_WAVE,
            exports='__all__ = ["hello"]',
        ),
    )

    exit_code = main(
        [
            "local",
            str(inventory_path),
            str(wave_path),
            "hello",
            "-D",
            "present=True",
            "--dry",
        ]
    )
    assert exit_code == 1
    assert stub.calls == []
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "ERROR:" in err
    assert "does not declare VarsSet variables" in err
    assert loaded_module(wave_path).SEEN == []


def test_main_local_bad_wave_reports_one_line_before_execution(
    tmp_path, write_inventory, monkeypatch, capsys
):
    stub = StubWavesDriver()
    monkeypatch.setattr(main_module, "execute_waves", stub)
    inventory_path = write_inventory([VALID_ENTRY])
    wave_path = write_wave(tmp_path, wave_source())

    exit_code = main(
        [
            "local",
            str(inventory_path),
            str(wave_path),
            "missing",
            "--dry",
        ]
    )
    assert exit_code == 1
    assert stub.calls == []
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = [line for line in captured.err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "ERROR:" in captured.err
    assert "no wave function named 'missing'" in captured.err


def test_main_local_non_utf8_reports_error_without_traceback(
    tmp_path, write_inventory, monkeypatch, capsys
):
    stub = StubWavesDriver()
    monkeypatch.setattr(main_module, "execute_waves", stub)
    inventory_path = write_inventory([VALID_ENTRY])
    wave_path = tmp_path / "wave.py"
    wave_path.write_bytes(b"\xff\xfe\x00not python")

    exit_code = main(
        ["local", str(inventory_path), str(wave_path), "hello", "--dry"]
    )
    assert exit_code == 1
    assert stub.calls == []
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "ERROR:" in err
    assert "is not valid Python" in err
    assert "Traceback" not in err


def test_main_local_invalid_override_redacts_secret_before_execution(
    tmp_path, write_inventory, monkeypatch, capsys
):
    stub = StubWavesDriver()
    monkeypatch.setattr(main_module, "execute_waves", stub)
    inventory_path = write_inventory([VALID_ENTRY])
    wave_path = write_wave(tmp_path, wave_source())

    exit_code = main(
        [
            "local",
            str(inventory_path),
            str(wave_path),
            "hello",
            "-D",
            "present=super-secret-bool",
            "--dry",
        ]
    )
    assert exit_code == 1
    assert stub.calls == []
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "ERROR:" in err
    assert "present" in err
    assert "super-secret-bool" not in err
    assert "input_value" not in err
