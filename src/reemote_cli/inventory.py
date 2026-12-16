# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Inventory loading for the ``reemote`` CLI.

An inventory is a JSON file whose document is a list of dictionaries, each
carrying at least ``host``, ``family`` and ``connection`` -- the reemote
inventory format ``validate_inventory`` enforces. Only a real file is
supported: the pyinfra-style connectors (``@local``, a bare hostname, comma
separated hostnames) are not part of this CLI.

The file is read with ``encoding="utf-8"``; anything else -- a missing file, a
directory, undecodable bytes, invalid JSON, a document that fails the
inventory schema -- raises :class:`InventoryFileError` with a message naming
the path.
"""

import json
from pathlib import Path

from reemote import InventoryError, validate_inventory

from reemote_cli.errors import InventoryFileError


def load_inventory(path: str | Path) -> list[dict]:
    """Read and validate the inventory JSON file at ``path``.

    Returns the validated inventory -- a list of host dictionaries, ready for
    ``reemote.run``. Raises :class:`InventoryFileError` when the file is
    missing or unreadable, its bytes are not valid UTF-8, its text is not
    valid JSON, or the parsed document does not match the reemote inventory
    schema; every message names the path.
    """
    path = Path(path)
    try:
        # The inventory format is UTF-8 JSON, read as text -- a file in any
        # other encoding is refused here, before any host is contacted.
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise InventoryFileError(f"inventory file does not exist: {path}") from exc
    except IsADirectoryError as exc:
        raise InventoryFileError(
            f"inventory path is a directory, not a file: {path}"
        ) from exc
    except UnicodeDecodeError as exc:
        raise InventoryFileError(
            f"inventory file {path} is not valid UTF-8: {exc}"
        ) from exc
    except OSError as exc:
        raise InventoryFileError(f"cannot read inventory file {path}: {exc}") from exc

    try:
        inventory = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InventoryFileError(
            f"inventory file {path} is not valid JSON: {exc}"
        ) from exc

    try:
        # The reemote schema: a list of dictionaries, each carrying at least
        # host, family and connection. The error identifies each offending
        # entry by its list index.
        validate_inventory(inventory)
    except InventoryError as exc:
        raise InventoryFileError(f"invalid inventory in {path}: {exc}") from exc
    return inventory
