# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.deploy``: loading the deploy file and validating
the deploy callable.

Covers file loading (missing file, syntax errors, module-level failures) and
the ABC-based signature validation: the callable check, the one-positional-
parameter rule, the Generator return annotation in its accepted and refused
spellings, and callable objects with ``__call__``.
"""

import functools

import pytest

from reemote_cli.deploy import load_deploy, validate_deploy_callable
from reemote_cli.errors import DeployLoadError, DeployValidationError


def test_loads_the_example_deploy(example_deploy_path):
    # The data module is shaped like the reemote apt examples and annotated
    # with the real reemote types: the strongest check of the accepted shape.
    deploy = load_deploy(example_deploy_path, "deploy")
    assert callable(deploy)


def test_deploy_file_must_exist(tmp_path):
    with pytest.raises(DeployLoadError, match="does not exist"):
        load_deploy(tmp_path / "no-such-deploy.py", "deploy")


def test_syntax_error_is_reported(tmp_path):
    path = tmp_path / "deploy.py"
    path.write_text("def deploy(host):\n    yield (unclosed\n", encoding="utf-8")
    with pytest.raises(DeployLoadError, match="not valid Python"):
        load_deploy(path, "deploy")


def test_module_level_failure_is_reported(tmp_path):
    path = tmp_path / "deploy.py"
    path.write_text("raise ValueError('boom')\n", encoding="utf-8")
    with pytest.raises(DeployLoadError, match="boom"):
        load_deploy(path, "deploy")


def test_missing_function_is_refused(example_deploy_path):
    with pytest.raises(DeployValidationError, match="no callable named"):
        load_deploy(example_deploy_path, "not_a_deploy")


def test_non_callable_attribute_is_refused(tmp_path):
    # An int is not a collections.abc.Callable instance; the CLI wants a
    # deploy callable, and the ABC check refuses anything else.
    path = tmp_path / "deploy.py"
    path.write_text("deploy = 42\n", encoding="utf-8")
    with pytest.raises(DeployValidationError, match="not callable"):
        load_deploy(path, "deploy")


def test_class_attribute_is_refused(tmp_path):
    # A class is callable() and even a collections.abc.Callable instance
    # (``type`` implements ``__call__``), but its constructor signature has
    # no single host parameter -- so the deploy shape is refused.
    path = tmp_path / "deploy.py"
    path.write_text("class Deploy:\n    pass\n\n\ndeploy = Deploy\n", encoding="utf-8")
    with pytest.raises(DeployValidationError, match="exactly one positional"):
        load_deploy(path, "deploy")


def test_missing_annotation_is_accepted(tmp_path):
    path = tmp_path / "deploy.py"
    path.write_text("def deploy(host):\n    yield None\n", encoding="utf-8")
    deploy = load_deploy(path, "deploy")
    assert callable(deploy)


def test_wrong_return_annotation_is_refused(tmp_path):
    path = tmp_path / "deploy.py"
    path.write_text("def deploy(host) -> int:\n    yield None\n", encoding="utf-8")
    with pytest.raises(DeployValidationError, match="Generator"):
        load_deploy(path, "deploy")


def test_string_annotation_may_not_be_an_async_generator(tmp_path):
    path = tmp_path / "deploy.py"
    path.write_text(
        "def deploy(host) -> 'AsyncGenerator':\n    yield None\n", encoding="utf-8"
    )
    with pytest.raises(DeployValidationError, match="Generator"):
        load_deploy(path, "deploy")


def test_future_annotations_string_is_accepted(tmp_path):
    # PEP 563: all annotations are strings, and the return annotation stays a
    # string even though OperationRequest is imported -- the name match
    # accepts the deploy.
    path = tmp_path / "deploy.py"
    path.write_text(
        "from __future__ import annotations\n"
        "from collections.abc import Generator\n"
        "from reemote import OperationRequest\n\n\n"
        "def deploy(host) -> Generator[OperationRequest]:\n    yield None\n",
        encoding="utf-8",
    )
    deploy = load_deploy(path, "deploy")
    assert callable(deploy)


def test_stage_item_annotation_is_accepted(tmp_path):
    # A barrier-aware role yields StageItem (requests and barriers), and its
    # deploy callable must pass validation just like a plain deploy.
    path = tmp_path / "role_deploy.py"
    path.write_text(
        "from collections.abc import Generator\n"
        "from reemote import Host, StageItem\n\n\n"
        "def deploy(host: Host) -> Generator[StageItem]:\n    yield None\n",
        encoding="utf-8",
    )
    deploy = load_deploy(path, "deploy")
    assert callable(deploy)


def test_configure_hook_receives_inventory(tmp_path):
    # A role deploy module defines configure(inventory) to resolve its VarsSet
    # from the CLI-loaded inventory before the deploy callable runs.
    path = tmp_path / "hooked_deploy.py"
    path.write_text(
        "ROLE_VARS = None\n\n\n"
        "def configure(inventory):\n"
        "    global ROLE_VARS\n"
        "    ROLE_VARS = [entry['host'] for entry in inventory]\n\n\n"
        "def deploy(host):\n"
        "    assert ROLE_VARS == ['ubuntu26']\n"
        "    yield None\n",
        encoding="utf-8",
    )
    deploy = load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    assert list(deploy(None)) == [None]


def test_configure_hook_receives_overrides(tmp_path):
    # A two-parameter hook receives the parsed -D/--define raw-string dict.
    path = tmp_path / "overrides_hook.py"
    path.write_text(
        "SEEN = None\n\n\n"
        "def configure(inventory, overrides):\n"
        "    global SEEN\n"
        "    SEEN = (inventory, overrides)\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    inventory = [{"host": "ubuntu26"}]
    overrides = {"listen_port": "8080", "api_key": "secretkey"}
    deploy = load_deploy(path, "deploy", inventory, overrides)
    assert deploy.__globals__["SEEN"] == (inventory, overrides)


def test_configure_hook_receives_decoded_list_and_tuple_overrides(tmp_path):
    path = tmp_path / "sequence_overrides.py"
    path.write_text(
        "SEEN = None\n\n\n"
        "def configure(inventory, overrides):\n"
        "    global SEEN\n"
        "    SEEN = overrides\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    deploy = load_deploy(
        path,
        "deploy",
        [{"host": "ubuntu26"}],
        {
            "mods_enabled": "rewrite,ssl",
            "pair": "(a,b)",
            "ports": "[80, 443]",
            "scalar": "8080",
        },
    )
    assert deploy.__globals__["SEEN"] == {
        "mods_enabled": ["rewrite", "ssl"],
        "pair": ("a", "b"),
        "ports": [80, 443],
        "scalar": "8080",
    }


def test_configure_hook_decodes_empty_sequences_escapes_and_invalid_json(tmp_path):
    path = tmp_path / "sequence_overrides.py"
    path.write_text(
        "SEEN = None\n\n\n"
        "def configure(inventory, overrides):\n"
        "    global SEEN\n"
        "    SEEN = overrides\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    deploy = load_deploy(
        path,
        "deploy",
        [{"host": "ubuntu26"}],
        {
            "empty_list": "[]",
            "empty_tuple": "()",
            "escaped": r"a\,b,c\\d",
            "invalid_json": "[not json]",
            "single_tuple": "(ssl, )",
        },
    )
    assert deploy.__globals__["SEEN"] == {
        "empty_list": [],
        "empty_tuple": (),
        "escaped": ["a,b", "c\\d"],
        "invalid_json": "[not json]",
        "single_tuple": ("ssl",),
    }


def test_configure_hook_leaves_predecoded_sequences_unchanged(tmp_path):
    path = tmp_path / "sequence_overrides.py"
    path.write_text(
        "SEEN = None\n\n\n"
        "def configure(inventory, overrides):\n"
        "    global SEEN\n"
        "    SEEN = overrides\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    overrides = {"mods_enabled": ["rewrite", "ssl"], "pair": ("a", "b")}
    deploy = load_deploy(path, "deploy", [{"host": "ubuntu26"}], overrides)
    seen = deploy.__globals__["SEEN"]
    assert seen == overrides
    assert seen is not overrides


def test_configure_hook_accepts_decoded_sequence_for_role_model(tmp_path):
    path = tmp_path / "apache_sequence.py"
    path.write_text(
        "from reemote.roles import ApacheVars\n\n"
        "SEEN = None\n\n\n"
        "def configure(inventory, overrides):\n"
        "    global SEEN\n"
        "    SEEN = ApacheVars.model_validate(overrides)\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    deploy = load_deploy(
        path,
        "deploy",
        [{"host": "ubuntu26"}],
        {"mods_enabled": "rewrite,ssl", "mods_disabled": "(autoindex,status)"},
    )
    seen = deploy.__globals__["SEEN"]
    assert seen.mods_enabled == ("rewrite", "ssl")
    assert seen.mods_disabled == ("autoindex", "status")


def test_configure_hook_gets_empty_overrides_when_none_supplied(tmp_path):
    path = tmp_path / "overrides_hook.py"
    path.write_text(
        "SEEN = None\n\n\n"
        "def configure(inventory, overrides):\n"
        "    global SEEN\n"
        "    SEEN = overrides\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    deploy = load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    assert deploy.__globals__["SEEN"] == {}


def test_configure_hook_mutating_overrides_does_not_touch_caller_dict(tmp_path):
    path = tmp_path / "mutating_hook.py"
    path.write_text(
        "def configure(inventory, overrides):\n"
        "    overrides['injected'] = '1'\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    overrides = {"listen_port": "8080"}
    load_deploy(path, "deploy", [{"host": "ubuntu26"}], overrides)
    assert overrides == {"listen_port": "8080"}


def test_configure_hook_one_parameter_refuses_overrides(tmp_path):
    path = tmp_path / "one_arg_hook.py"
    path.write_text(
        "def configure(inventory):\n"
        "    pass\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(
        DeployValidationError, match="overrides cannot be passed"
    ) as excinfo:
        load_deploy(
            path, "deploy", [{"host": "ubuntu26"}], {"listen_port": "8080"}
        )
    message = str(excinfo.value)
    assert "def configure(inventory, overrides):" in message
    assert "reserved" in message and "configure = None" in message


def test_plain_deploy_refuses_overrides(tmp_path):
    path = tmp_path / "plain_deploy.py"
    path.write_text(
        "def deploy(host):\n    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="defines no") as excinfo:
        load_deploy(
            path, "deploy", [{"host": "ubuntu26"}], {"listen_port": "8080"}
        )
    assert "def configure(inventory, overrides):" in str(excinfo.value)


def test_configure_hook_is_optional(tmp_path):
    path = tmp_path / "plain_deploy.py"
    path.write_text(
        "def deploy(host):\n    yield None\n",
        encoding="utf-8",
    )
    deploy = load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    assert list(deploy(None)) == [None]


def test_configure_hook_may_define_the_named_deploy(tmp_path):
    # The hook runs before lookup and validation, so it may define the deploy
    # callable itself (e.g. build a role deploy from resolve_vars).
    path = tmp_path / "defining_hook.py"
    path.write_text(
        "def configure(inventory):\n"
        "    global deploy\n"
        "    def deploy(host):\n"
        "        yield 'hooked'\n",
        encoding="utf-8",
    )
    deploy = load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    assert list(deploy(None)) == ["hooked"]


def test_configure_hook_may_rebind_the_named_deploy(tmp_path):
    path = tmp_path / "rebinding_hook.py"
    path.write_text(
        "def configure(inventory):\n"
        "    global deploy\n"
        "    def deploy(host):\n"
        "        yield 'hooked'\n\n\n"
        "def deploy(host):\n"
        "    yield 'original'\n",
        encoding="utf-8",
    )
    deploy = load_deploy(path, "deploy", [])
    assert list(deploy(None)) == ["hooked"]


def test_configure_hook_defined_deploy_is_still_validated(tmp_path):
    # A deploy created by the hook is validated like any other.
    path = tmp_path / "bad_hooked.py"
    path.write_text(
        "def configure(inventory):\n"
        "    global deploy\n"
        "    deploy = 42\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="not callable"):
        load_deploy(path, "deploy", [])


def test_configure_hook_non_callable_is_refused(tmp_path):
    path = tmp_path / "bad_hook.py"
    path.write_text(
        "configure = 42\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="not callable") as excinfo:
        load_deploy(path, "deploy", [])
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


@pytest.mark.parametrize(
    "definition",
    [
        "def configure():\n    pass\n",
        "def configure(inventory, overrides, extra):\n    pass\n",
        "def configure(*inventory):\n    pass\n",
        "def configure(**inventory):\n    pass\n",
        "def configure(*, inventory):\n    pass\n",
    ],
)
def test_configure_hook_bad_signature_is_refused(tmp_path, definition):
    path = tmp_path / "bad_hook.py"
    path.write_text(
        definition + "\n\ndef deploy(host):\n    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="configure") as excinfo:
        load_deploy(path, "deploy", [])
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


def test_configure_hook_requires_inventory(tmp_path):
    path = tmp_path / "hooked_deploy.py"
    path.write_text(
        "def configure(inventory):\n"
        "    pass\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="without one") as excinfo:
        load_deploy(path, "deploy")
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


def test_configure_hook_with_overrides_requires_inventory(tmp_path):
    path = tmp_path / "hooked_deploy.py"
    path.write_text(
        "def configure(inventory, overrides):\n"
        "    pass\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="without one") as excinfo:
        load_deploy(path, "deploy", overrides={"listen_port": "8080"})
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


def test_configure_none_is_treated_as_absent(tmp_path):
    path = tmp_path / "none_hook.py"
    path.write_text(
        "configure = None\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    deploy = load_deploy(path, "deploy")  # no inventory needed
    assert list(deploy(None)) == [None]


def test_configure_hook_rejects_async_function(tmp_path):
    path = tmp_path / "async_hook.py"
    path.write_text(
        "async def configure(inventory):\n"
        "    pass\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="synchronous") as excinfo:
        load_deploy(path, "deploy", [])
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


def test_configure_hook_rejects_generator_function(tmp_path):
    path = tmp_path / "gen_hook.py"
    path.write_text(
        "def configure(inventory):\n"
        "    yield inventory\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="generator") as excinfo:
        load_deploy(path, "deploy", [])
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


def test_configure_hook_callable_object_works(tmp_path):
    path = tmp_path / "callable_hook.py"
    path.write_text(
        "SEEN = None\n\n"
        "class Cfg:\n"
        "    def __call__(self, inventory, overrides):\n"
        "        global SEEN\n"
        "        SEEN = (inventory, overrides)\n\n"
        "configure = Cfg()\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    inventory = [{"host": "ubuntu26"}]
    overrides = {"listen_port": "8080"}
    deploy = load_deploy(path, "deploy", inventory, overrides)
    assert deploy.__globals__["SEEN"] == (inventory, overrides)


def test_configure_hook_async_callable_object_is_refused(tmp_path):
    path = tmp_path / "async_callable_hook.py"
    path.write_text(
        "class Cfg:\n"
        "    async def __call__(self, inventory, overrides):\n"
        "        pass\n\n"
        "configure = Cfg()\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="synchronous") as excinfo:
        load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


def test_configure_hook_generator_callable_object_is_refused(tmp_path):
    path = tmp_path / "gen_callable_hook.py"
    path.write_text(
        "class Cfg:\n"
        "    def __call__(self, inventory, overrides):\n"
        "        yield inventory\n\n"
        "configure = Cfg()\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="synchronous") as excinfo:
        load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    message = str(excinfo.value)
    assert "generator" in message and "configure = None" in message


def test_configure_hook_multiline_error_is_flattened(tmp_path):
    path = tmp_path / "multiline_hook.py"
    path.write_text(
        "def configure(inventory, overrides):\n"
        "    raise ValueError('first line\\nsecond line')\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployLoadError, match="first line second line") as excinfo:
        load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    message = str(excinfo.value)
    assert "\n" not in message
    assert "configure()" in message


def test_configure_hook_empty_message_error_uses_exception_type(tmp_path):
    path = tmp_path / "empty_hook.py"
    path.write_text(
        "def configure(inventory, overrides):\n"
        "    raise AssertionError()\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployLoadError) as excinfo:
        load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    message = str(excinfo.value)
    assert "\n" not in message
    assert message.endswith(": AssertionError")


def test_configure_hook_error_preserves_internal_spacing(tmp_path):
    path = tmp_path / "spaced_hook.py"
    path.write_text(
        "def configure(inventory, overrides):\n"
        "    raise ValueError('bad  value')\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployLoadError) as excinfo:
        load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    assert "bad  value" in str(excinfo.value)


@pytest.mark.parametrize(
    "method_source",
    [
        "    async def __call__(self, inventory, overrides):\n        pass\n",
        "    def __call__(self, inventory, overrides):\n        yield inventory\n",
    ],
)
def test_configure_hook_partial_callable_object_is_refused(
    tmp_path, method_source
):
    path = tmp_path / "partial_callable_hook.py"
    path.write_text(
        "import functools\n\n"
        "class Cfg:\n"
        + method_source
        + "\nconfigure = functools.partial(Cfg())\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="synchronous") as excinfo:
        load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


def test_configure_hook_staticmethod_async_function_is_refused(tmp_path):
    path = tmp_path / "staticmethod_async_hook.py"
    path.write_text(
        "async def _configure(inventory, overrides):\n"
        "    pass\n\n"
        "configure = staticmethod(_configure)\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="synchronous") as excinfo:
        load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


def test_configure_hook_sync_staticmethod_works(tmp_path):
    path = tmp_path / "staticmethod_sync_hook.py"
    path.write_text(
        "SEEN = None\n\n"
        "def _configure(inventory, overrides):\n"
        "    global SEEN\n"
        "    SEEN = (inventory, overrides)\n\n"
        "configure = staticmethod(_configure)\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    inventory = [{"host": "ubuntu26"}]
    overrides = {"listen_port": "8080"}
    deploy = load_deploy(path, "deploy", inventory, overrides)
    assert deploy.__globals__["SEEN"] == (inventory, overrides)


def test_configure_hook_class_with_sync_init_is_accepted(tmp_path):
    path = tmp_path / "class_hook.py"
    path.write_text(
        "SEEN = None\n\n"
        "class Cfg:\n"
        "    def __init__(self, inventory, overrides):\n"
        "        global SEEN\n"
        "        SEEN = (inventory, overrides)\n\n"
        "    async def __call__(self, inventory, overrides):\n"
        "        pass\n\n"
        "configure = Cfg\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    inventory = [{"host": "ubuntu26"}]
    overrides = {"listen_port": "8080"}
    deploy = load_deploy(path, "deploy", inventory, overrides)
    assert deploy.__globals__["SEEN"] == (inventory, overrides)


@pytest.mark.parametrize(
    "inner_source",
    [
        "async def _inner(inventory, overrides):\n    pass\n",
        "def _inner(inventory, overrides):\n    yield inventory\n",
    ],
)
def test_configure_hook_wrapped_async_or_generator_is_refused(
    tmp_path, inner_source
):
    path = tmp_path / "wrapped_hook.py"
    path.write_text(
        "import functools\n\n"
        + inner_source
        + "\n"
        "def _wrapper(func):\n"
        "    @functools.wraps(func)\n"
        "    def wrapped(*args, **kwargs):\n"
        "        return func(*args, **kwargs)\n"
        "    return wrapped\n\n"
        "configure = _wrapper(_inner)\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="synchronous") as excinfo:
        load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


def test_configure_hook_nested_callable_attribute_is_refused(tmp_path):
    path = tmp_path / "nested_callable_hook.py"
    path.write_text(
        "class AsyncCall:\n"
        "    async def __call__(self, inventory, overrides):\n"
        "        pass\n\n"
        "class Cfg:\n"
        "    __call__ = AsyncCall()\n\n"
        "configure = Cfg()\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="synchronous") as excinfo:
        load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


def test_configure_hook_classmethod_descriptor_is_not_callable(tmp_path):
    path = tmp_path / "classmethod_descriptor_hook.py"
    path.write_text(
        "class Cfg:\n"
        "    @classmethod\n"
        "    def configure(cls, inventory, overrides):\n"
        "        pass\n\n"
        "configure = Cfg.__dict__['configure']\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="not callable") as excinfo:
        load_deploy(path, "deploy", [{"host": "ubuntu26"}])
    message = str(excinfo.value)
    assert "reserved" in message and "configure = None" in message


def test_configure_hook_bound_classmethod_works(tmp_path):
    path = tmp_path / "bound_classmethod_hook.py"
    path.write_text(
        "SEEN = None\n\n"
        "class Cfg:\n"
        "    @classmethod\n"
        "    def configure(cls, inventory, overrides):\n"
        "        global SEEN\n"
        "        SEEN = (inventory, overrides)\n\n"
        "configure = Cfg.configure\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    inventory = [{"host": "ubuntu26"}]
    overrides = {"listen_port": "8080"}
    deploy = load_deploy(path, "deploy", inventory, overrides)
    assert deploy.__globals__["SEEN"] == (inventory, overrides)


def test_configure_hook_error_is_wrapped_naming_file_and_hook(tmp_path):
    path = tmp_path / "raising_hook.py"
    path.write_text(
        "def configure(inventory):\n"
        "    raise ValueError('bad role variable')\n\n\n"
        "def deploy(host):\n"
        "    yield None\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployLoadError, match="bad role variable") as excinfo:
        load_deploy(path, "deploy", [])
    assert "configure()" in str(excinfo.value)
    assert str(path) in str(excinfo.value)


def test_hooked_role_deploy_accepts_stage_item_annotation(tmp_path):
    path = tmp_path / "hooked_role.py"
    path.write_text(
        "from collections.abc import Generator\n"
        "from reemote import Host, StageItem\n\n"
        "SEEN = []\n\n\n"
        "def configure(inventory):\n"
        "    SEEN.append(inventory)\n\n\n"
        "def deploy(host: Host) -> Generator[StageItem]:\n"
        "    yield None\n",
        encoding="utf-8",
    )
    inventory = [{"host": "ubuntu26"}]
    deploy = load_deploy(path, "deploy", inventory)
    assert deploy.__globals__["SEEN"] == [inventory]
    assert list(deploy(None)) == [None]


def test_callable_object_is_accepted(tmp_path):
    path = tmp_path / "deploy.py"
    path.write_text(
        "class Deploy:\n"
        "    def __call__(self, host):\n"
        "        yield None\n\n\n"
        "deploy = Deploy()\n",
        encoding="utf-8",
    )
    deploy = load_deploy(path, "deploy")
    assert callable(deploy)


def test_partial_is_refused(tmp_path):
    # A functools.partial keeps the wrapped signature's remaining parameters
    # (bound keywords become keyword-only), so it never has exactly one
    # parameter -- the deploy shape -- and is refused.
    path = tmp_path / "deploy.py"
    path.write_text(
        "import functools\n\n\n"
        "def actual(host, extra):\n    yield None\n\n\n"
        "deploy = functools.partial(actual, extra=1)\n",
        encoding="utf-8",
    )
    with pytest.raises(DeployValidationError, match="exactly one positional"):
        load_deploy(path, "deploy")


# ---------------------------------------------------------------------------
# validate_deploy_callable: direct signature-shape tests, no file needed.
# ---------------------------------------------------------------------------


def test_zero_parameters_is_refused():
    def deploy():
        yield None

    with pytest.raises(DeployValidationError, match="exactly one positional"):
        validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_two_parameters_are_refused():
    def deploy(host, extra):
        yield None

    with pytest.raises(DeployValidationError, match="exactly one positional"):
        validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_var_args_are_refused():
    def deploy(*hosts):
        yield None

    with pytest.raises(DeployValidationError, match="exactly one positional"):
        validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_var_kwargs_are_refused():
    def deploy(**kwargs):
        yield None

    with pytest.raises(DeployValidationError, match="exactly one positional"):
        validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_keyword_only_parameter_is_refused():
    def deploy(*, host):
        yield None

    with pytest.raises(DeployValidationError, match="exactly one positional"):
        validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_extra_defaulted_parameter_is_refused():
    # The deploy shape is exactly one parameter: even a defaulted extra
    # parameter breaks the signature the CLI promises to run.
    def deploy(host, extra=True):
        yield None

    with pytest.raises(DeployValidationError, match="exactly one positional"):
        validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_unresolvable_string_annotation_is_accepted():
    # Binding does not evaluate annotations, so a TYPE_CHECKING-only Host
    # annotation (PEP 563 string) does not break validation, and a bare
    # "Generator" return annotation matches by name.
    def deploy(host: "Host") -> "Generator":
        yield None

    validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_partial_missing_its_argument_is_refused():
    # A bare partial over a two-parameter function still carries both
    # parameters.
    def actual(host, extra):
        yield None

    deploy = functools.partial(actual, extra=1)  # keyword-only extra remains
    with pytest.raises(DeployValidationError, match="one positional"):
        validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_int_is_not_a_callable_instance():
    with pytest.raises(DeployValidationError, match="not callable"):
        validate_deploy_callable(42, "deploy", "deploy.py")
