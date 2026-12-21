# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""Local Python-file wave loading for the ``local`` action.

``reemote local INVENTORY FILE WAVE [-D KEY=VALUE ...]`` runs a wave defined
in a local Python file through the barrier-aware wave driver. This module
only prepares the source: it confirms the file exists, reads and parses it
with :mod:`ast` before importing it, validates the file's exports, wave
signature and nested deploy with :func:`~reemote_cli.wave_loader.validate_wave_ast`
and executes it as a module. Once prepared, the module passes through the same
:func:`~reemote_cli.wave_loader.load_wave_deploy` checks shared with the
``wave`` action: ``__all__`` exports, the wave factory signature and
``VarsSet`` model, per-inventory variable resolution and the strict one-host
generator deploy requirement.

A module may declare ``__all__``; when present it must be a list or tuple of
strings containing the wave factory (and, when it declares variables, its
pydantic variables class), and a module without ``__all__`` is accepted. The
wave must have signature ``def wave() -> Deploy`` or
``def wave(v: VarsSet[Model]) -> Deploy``.

When the wave declares ``VarsSet[Model]``, the model's fields are resolved
per inventory host from the model defaults, the host's ``roles[WAVE]``
mapping -- keyed by the fourth positional wave name, not the file path -- and
the ``-D`` overrides, and the resolved variables are validated by pydantic
before any host is contacted. A wave without ``VarsSet`` takes no variables
and rejects ``-D`` overrides. Pydantic validation errors are reported without
echoing input values (which may be secrets).
"""

import ast
import hashlib
import importlib.util
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from reemote_cli.errors import DeployLoadError
from reemote_cli.wave_loader import (
    PreparedWaveSource,
    load_wave_deploy,
    validate_wave_ast,
)


def _local_module_name(path: Path) -> str:
    """Return a unique import module name for a local wave file path."""
    resolved = str(path.resolve())
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:12]
    return f"reemote_local_{path.stem}_{digest}"


def _load_local_module(path: Path):
    """Execute the wave file at ``path`` as a module and return it."""
    name = _local_module_name(path)
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise DeployLoadError(f"cannot load local wave file {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except SyntaxError as exc:
        del sys.modules[name]
        raise DeployLoadError(f"{path} is not valid Python: {exc}") from exc
    except Exception as exc:
        del sys.modules[name]
        raise DeployLoadError(
            f"error executing local wave file {path}: {exc!r}"
        ) from exc
    return module


def _prepare_local_source(path: Path, wave_name: str) -> PreparedWaveSource:
    """Read, statically validate and import a local wave file."""
    if not path.is_file():
        raise DeployLoadError(f"local wave file does not exist: {path}")
    try:
        # Bytes let ast.parse (and importlib) apply Python's own source
        # decoding: UTF-8 BOM and PEP 263 coding cookies are accepted, while
        # invalid bytes raise SyntaxError and become a one-line error.
        source = path.read_bytes()
    except OSError as exc:
        raise DeployLoadError(
            f"cannot read local wave file {path}: {exc}"
        ) from exc
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        raise DeployLoadError(f"{path} is not valid Python: {exc}") from exc
    vars_name = validate_wave_ast(tree, path, wave_name)
    module = _load_local_module(path)
    return PreparedWaveSource(
        wave_name=wave_name,
        role=wave_name,
        subject=f"local wave {wave_name!r} in {path}",
        deploy_subject=f"wave {wave_name!r} in {path}",
        location=str(path),
        module=module,
        vars_name=vars_name,
    )


async def make_local_wave_deploy(
    path: str | Path,
    wave_name: str,
    inventory: list[dict],
    overrides: Mapping[str, Any] | None = None,
) -> Callable:
    """Load a local wave file, resolve its variables and return its deploy."""
    source = _prepare_local_source(Path(path), wave_name)
    return await load_wave_deploy(source, inventory, overrides)


__all__ = ["make_local_wave_deploy"]
