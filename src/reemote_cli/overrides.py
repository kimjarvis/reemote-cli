# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Parsing helpers for ``-D``/``--define`` override value syntax.

Both the fact parameter path (which knows each parameter's annotation) and the
deploy/waves path (which passes a mapping to the deploy module's ``configure``
hook) share the comma-separated element splitter. Deploy/waves overrides have
no signature to inspect at parse time, so their values are decoded by explicit
syntax instead: a valid JSON array becomes a list, a parenthesized Python or
bare tuple becomes a tuple, and a value with unescaped comma(s) becomes a list
of element strings. Everything else remains a scalar string for pydantic to
coerce against the role model.
"""

import ast
import json


def split_elements(raw: str) -> list[str]:
    """Split a comma-separated value, honoring ``\\,`` and ``\\\\`` escapes.

    An empty spelling denotes no elements. Other backslashes are preserved
    verbatim, and elements are not whitespace-trimmed.
    """
    if raw == "":
        return []
    elements: list[str] = []
    current: list[str] = []
    index = 0
    while index < len(raw):
        char = raw[index]
        if (
            char == "\\"
            and index + 1 < len(raw)
            and raw[index + 1] in (",", "\\")
        ):
            current.append(raw[index + 1])
            index += 2
            continue
        if char == ",":
            elements.append("".join(current))
            current = []
        else:
            current.append(char)
        index += 1
    elements.append("".join(current))
    return elements


def decode_override_value(raw: str) -> str | list | tuple:
    """Decode one raw ``-D`` value for deploy/waves into a scalar or sequence.

    Explicit sequence spellings are decoded; anything else is returned as the
    raw string unchanged (including the empty string and ``KEY=``). A valid
    JSON array yields a list with JSON-native elements; a parenthesized tuple
    literal (or bare comma-separated parenthesized tokens) yields a tuple; a
    value with at least one unescaped comma yields a list of element strings.
    """
    stripped = raw.strip()
    if stripped.startswith("[") and stripped.endswith("]"):
        try:
            decoded = json.loads(stripped)
        except json.JSONDecodeError:
            pass
        else:
            if isinstance(decoded, list):
                return decoded
    if stripped.startswith("(") and stripped.endswith(")"):
        decoded_tuple = _decode_parenthesized_tuple(stripped)
        if decoded_tuple is not None:
            return decoded_tuple
        # A valid parenthesized non-tuple literal (for example ``("a,b")``)
        # or a parenthesized scalar is not a comma-separated list; keep the
        # raw spelling rather than splitting a comma inside quotes.
        return raw
    elements = split_elements(raw)
    if len(elements) > 1:
        return elements
    return raw


def _decode_parenthesized_tuple(text: str) -> tuple | None:
    """Decode ``(...)`` as a tuple, or return ``None`` when it is not one.

    A valid Python tuple literal keeps its element types; a bare-token tuple
    such as ``(rewrite,ssl)`` or ``(rewrite,)`` becomes a tuple of strings
    using the comma splitter. A parenthesized scalar without a comma is left
    alone so ordinary scalar values containing parentheses stay strings.
    """
    try:
        value = ast.literal_eval(text)
    except (SyntaxError, ValueError):
        pass
    else:
        return value if isinstance(value, tuple) else None
    inner = text[1:-1]
    if not inner.strip():
        return ()
    end = inner.rstrip()
    if end.endswith(","):
        comma_index = len(end) - 1
        backslashes = 0
        while comma_index - backslashes - 1 >= 0 and (
            end[comma_index - backslashes - 1] == "\\"
        ):
            backslashes += 1
        if backslashes % 2 == 0:
            return tuple(split_elements(end[:comma_index]))
    elements = split_elements(inner)
    if len(elements) <= 1:
        return None
    return tuple(elements)
