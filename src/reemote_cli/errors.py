# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""CLI-level error types, in one small hierarchy.

Every failure the CLI can report without a traceback is a
:class:`ReemoteCliError`: a missing or malformed inventory file
(:class:`InventoryFileError`), a deploy file that cannot be loaded or whose
callable does not have the deploy signature (:class:`DeployLoadError` and
:class:`DeployValidationError`), a named fact that does not exist or cannot
accept the supplied parameters (:class:`FactValidationError`), a named
operation that does not exist or cannot accept the supplied parameters
(:class:`OperationValidationError`), and a named wave that does not exist,
has the wrong factory shape or cannot resolve its role variables
(:class:`WaveValidationError`). ``main``
catches the base type -- plus the
typed errors reemote itself raises during execution -- prints the message on
stderr and exits non-zero, so a user-facing failure never shows a traceback
while an unexpected bug still does.
"""


class ReemoteCliError(Exception):
    """Base class for the errors the reemote CLI reports as a message."""


class InventoryFileError(ReemoteCliError):
    """The inventory file is missing, unreadable, not UTF-8, not valid JSON,
    or its document does not match the reemote inventory schema.

    The message always names the inventory path, so ``ERROR:`` plus the
    message is the whole report -- no host was contacted and there is no
    traceback worth showing.
    """


class DeployLoadError(ReemoteCliError):
    """The deploy file does not exist or cannot be loaded as Python.

    Covers a missing file, a file that is not Python (``SyntaxError``) and a
    file that raises while its module-level code runs -- the message names the
    file and, for a raised error, the original exception.
    """


class DeployValidationError(ReemoteCliError):
    """The deploy file loaded, but the named callable is not a deploy.

    A deploy is a callable taking exactly one positional parameter (the host),
    like ``def deploy(host: Host) -> Generator[OperationRequest]:`` -- anything
    else (a missing attribute, a non-callable, a wrong parameter list, a
    non-generator return annotation) is reported here with the expected
    signature spelled out.
    """


class FactValidationError(ReemoteCliError):
    """The named fact could not be resolved or its parameters are invalid.

    Covers a malformed fact name (expected ``MODULE.FACT`` such as
    ``cargo.CargoPackages``), an unknown reemote module or fact class, an
    object that is not a fact (a class with an async ``process(host, ...)``
    method), an unknown parameter, a missing required parameter, or a raw
    ``-D`` value that cannot be coerced to the parameter's annotated type.
    Validation happens before any host is contacted.
    """


class OperationValidationError(ReemoteCliError):
    """The named operation could not be resolved or its parameters are invalid.

    Covers a malformed operation name (expected ``MODULE.OPERATION`` such as
    ``cargo.Packages``), an unknown reemote module or operation, an object that
    is not an operation (an async generator function taking ``OpContext`` as its
    first parameter), an unknown parameter, a missing required parameter, or a
    raw ``-D`` value that cannot be coerced to the parameter's annotated type.
    Validation happens before any host is contacted.
    """


class WaveValidationError(ReemoteCliError):
    """The named wave could not be resolved or its role variables are invalid.

    Covers a malformed wave name (expected ``MODULE.WAVE`` such as
    ``cargo.provision``), an unknown wave namespace, module or wave factory,
    a factory whose parameter is not annotated ``VarsSet[Model]``, invalid or
    missing role variables (a ``resolve_vars`` validation error or a
    ``RoleVarsError``), a factory that fails while building its deploy, and a
    factory result that is not a valid one-host deploy. Validation happens
    before any host is contacted.
    """
