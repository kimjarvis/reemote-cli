# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.deploy``: deploy callable validation.

Covers the ABC-based signature validation: the callable check, the
one-positional-parameter rule, the Generator return annotation in its accepted
and refused spellings, and callable objects with ``__call__``.
"""

import functools

import pytest

from reemote_cli.deploy import validate_deploy_callable
from reemote_cli.errors import DeployValidationError


# ---------------------------------------------------------------------------
# validate_deploy_callable: direct signature-shape tests, no file needed.
# ---------------------------------------------------------------------------


def test_missing_annotation_is_accepted():
    def deploy(host):
        yield None

    validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_wrong_return_annotation_is_refused():
    def deploy(host) -> int:
        yield None

    with pytest.raises(DeployValidationError, match="Generator"):
        validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_string_annotation_may_not_be_an_async_generator():
    def deploy(host) -> "AsyncGenerator":
        yield None

    with pytest.raises(DeployValidationError, match="Generator"):
        validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_stage_item_annotation_is_accepted():
    from collections.abc import Generator

    from reemote import Host, StageItem

    def deploy(host: Host) -> Generator[StageItem]:
        yield None

    validate_deploy_callable(deploy, "deploy", "deploy.py")


def test_callable_object_is_accepted():
    class Deploy:
        def __call__(self, host):
            yield None

    validate_deploy_callable(Deploy(), "deploy", "deploy.py")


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
