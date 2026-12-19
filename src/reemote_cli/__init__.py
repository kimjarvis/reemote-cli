# Copyright (c) 2026 Kim Jarvis.
# SPDX-License-Identifier: EPL-2.0

"""reemote-cli: a minimal, pyinfra-style CLI for the reemote library.

The CLI loads a reemote inventory (a JSON list of host entries). For the
``deploy`` and ``waves`` actions it loads a deploy callable from a Python file
(calling its optional ``configure(inventory, overrides)`` hook so role
variables can be resolved from the loaded inventory and ``-D``/``--define``
overrides), and executes the deploy against the inventory with reemote's
two-phase ``run`` driver for ``deploy`` -- prepare, then apply (``--dry`` stops
after the plan) -- or with the barrier-aware ``run_waves`` driver for
``waves``. For the ``fact`` action it resolves ``MODULE.FACT`` to a reemote
fact, validates the ``-D`` parameters as its keyword arguments, gathers the
fact on every host, and prints one host-keyed JSON block. For the
``operation`` action it resolves ``MODULE.OPERATION`` to a reemote operation,
validates the ``-D`` parameters as its keyword arguments, and runs it on
every host through the two-phase ``run`` driver. The repeatable ``-v`` /
``--verbose`` flag prints reemote's command and fact trace events to stderr
cumulatively like pyinfra: ``-v`` loaded facts, ``-vv`` executed commands
(shell commands, transfers and waits) and ``-vvv`` command output; a failed
command always prints its command line and output at any verbosity.
"""

__version__ = "0.1.0"
