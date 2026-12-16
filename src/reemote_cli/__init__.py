# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""reemote-cli: a minimal, pyinfra-style CLI for the reemote library.

The CLI loads a reemote inventory (a JSON list of host entries), loads a
deploy callable from a Python file, and executes the deploy against the
inventory with reemote's two-phase ``run`` driver -- prepare, then apply
(``--dry`` stops after the plan).
"""

__version__ = "0.1.0"
