# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""CLI-level error types, in one small hierarchy.

Every failure the CLI can report without a traceback is a
:class:`ReemoteCliError`: a missing or malformed inventory file
(:class:`InventoryFileError`) and a deploy file that cannot be loaded or whose
callable does not have the deploy signature (:class:`DeployLoadError` and
:class:`DeployValidationError`). ``main`` catches the base type -- plus the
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
