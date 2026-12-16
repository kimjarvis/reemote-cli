# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Tests for ``reemote_cli.inventory``: loading and validating the inventory file.

Every way the CLI refuses a bad inventory -- missing file, directory, bytes
that are not UTF-8, text that is not JSON, a document that fails the reemote
inventory schema -- plus the happy paths (a valid file, a file with optional
and unknown keys, non-ASCII UTF-8 content).
"""

import pytest

from reemote_cli.errors import InventoryFileError
from reemote_cli.inventory import load_inventory

from .conftest import VALID_ENTRY


def test_loads_a_valid_inventory(valid_inventory):
    inventory = load_inventory(valid_inventory)
    assert isinstance(inventory, list)
    assert inventory[0]["host"] == "ubuntu26"
    assert inventory[0]["family"] == "Ubuntu"
    assert inventory[0]["connection"]["address"] == "192.168.0.113"


def test_reads_utf8_content(tmp_path):
    # A non-ASCII host name is fine: the file is read with encoding="utf-8".
    path = tmp_path / "inventory.json"
    path.write_text(
        '[{"host": "høst-ünicode", "family": "Ubuntu", "connection": {}}]',
        encoding="utf-8",
    )
    inventory = load_inventory(path)
    assert inventory[0]["host"] == "høst-ünicode"


def test_accepts_optional_and_unknown_keys(write_inventory):
    entry = {
        **VALID_ENTRY,
        "tags": ["web"],
        "privilege": {"sudo_user": "root"},
        "custom": "kept",
    }
    inventory = load_inventory(write_inventory([entry]))
    assert inventory[0]["custom"] == "kept"


def test_missing_file_is_refused(tmp_path):
    with pytest.raises(InventoryFileError, match="does not exist"):
        load_inventory(tmp_path / "no-such-inventory.json")


def test_directory_path_is_refused(tmp_path):
    with pytest.raises(InventoryFileError, match="directory"):
        load_inventory(tmp_path)


def test_non_utf8_bytes_are_refused(tmp_path):
    path = tmp_path / "inventory.json"
    path.write_bytes(b'[{"host": "\xff\xfe"}]')
    with pytest.raises(InventoryFileError, match="UTF-8"):
        load_inventory(path)


def test_invalid_json_is_refused(write_inventory):
    path = write_inventory("{ not json !!!")
    with pytest.raises(InventoryFileError, match="not valid JSON"):
        load_inventory(path)


def test_document_that_is_not_a_list_is_refused(write_inventory):
    # A bare dictionary is not the reemote inventory format (a list of dicts).
    path = write_inventory(VALID_ENTRY)
    with pytest.raises(InventoryFileError, match="must be a list"):
        load_inventory(path)


def entry_without(*keys: str) -> dict:
    """A copy of the valid entry with the named keys removed."""
    entry = dict(VALID_ENTRY)
    for key in keys:
        entry.pop(key)
    return entry


@pytest.mark.parametrize("entry, match", [
    (entry_without("host"), "host"),  # missing "host"
    (entry_without("family"), "family"),  # missing "family"
    (entry_without("connection"), "connection"),  # missing "connection"
    ({**VALID_ENTRY, "family": "WarpOS"}, "family"),  # unknown family
    ({**VALID_ENTRY, "group": "x"}, "group"),  # removed key
])
def test_schema_violations_are_refused(write_inventory, entry, match):
    path = write_inventory([entry])
    with pytest.raises(InventoryFileError, match=match):
        load_inventory(path)


def test_entry_that_is_not_a_dictionary_is_refused(write_inventory):
    path = write_inventory(["ubuntu26"])
    with pytest.raises(InventoryFileError, match="invalid inventory"):
        load_inventory(path)


def test_error_message_names_the_file(tmp_path):
    missing = tmp_path / "somewhere.json"
    with pytest.raises(InventoryFileError) as excinfo:
        load_inventory(missing)
    assert str(missing) in str(excinfo.value)
