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
