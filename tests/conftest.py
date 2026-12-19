# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Shared fixtures for the reemote-cli test suite.

The suite is offline: no test contacts a host. The only seams that would
touch the network, ``reemote_cli.runner.execute``,
``reemote_cli.runner.execute_waves`` and ``reemote_cli.runner.execute_fact``,
are stubbed in the ``main`` tests.
"""

import json
from pathlib import Path

import pytest

# The directory holding the data deploy modules loaded by path.
DATA_DIR = Path(__file__).resolve().parent / "data"

# One inventory entry in the reemote format -- the same host the repository's
# inventory.json targets.
VALID_ENTRY = {
    "host": "ubuntu26",
    "family": "Ubuntu",
    "connection": {
        "address": "192.168.0.113",
        "username": "supervisor",
        "known_hosts": None,
        "key_path": "~/.ssh/id_ed25519",
    },
}


@pytest.fixture
def write_inventory(tmp_path):
    """Factory: write an inventory document to a temp file and return its path.

    A ``str`` document is written verbatim (for invalid-JSON and encoding
    tests); anything else is serialized as indented UTF-8 JSON.
    """
    def _write(document, name: str = "inventory.json") -> Path:
        path = tmp_path / name
        if isinstance(document, str):
            path.write_text(document, encoding="utf-8")
        else:
            path.write_text(json.dumps(document, indent=2), encoding="utf-8")
        return path

    return _write


@pytest.fixture
def valid_inventory(write_inventory):
    """A single-host inventory file in the reemote format."""
    return write_inventory([VALID_ENTRY])


@pytest.fixture
def example_deploy_path():
    """Path to the data deploy module shaped like the reemote apt examples."""
    return DATA_DIR / "deploy_example.py"
