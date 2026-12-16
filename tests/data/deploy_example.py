# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Example deploy module for the test suite.

Shaped like the reemote apt examples (a ``when`` guard and a generator of
``OperationRequest`` objects), it is loaded by path in the deploy tests --
never executed against a host -- so the suite stays offline.
"""

from collections.abc import Generator

from reemote import Host, OperationRequest, apt, op


def is_ubuntu(host: Host) -> bool:
    """``when`` guard: the host belongs to the ``"Ubuntu"`` OS family."""
    return host.family == "Ubuntu"


def deploy(host: Host) -> Generator[OperationRequest]:
    """Update apt repositories on every Ubuntu host, elevated via sudo."""
    yield op(
        apt.update,
        name="Update apt repositories",
        sudo=True,
        when=is_ubuntu,
    )
