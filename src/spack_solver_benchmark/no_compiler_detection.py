# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Importing this module turns off the detection of compilers on the host for the rest of the
process.

Concretizing an environment writes the compilers found in ``PATH`` to the configuration when it
declares none, as the configuration of a suite does, and the solver then prefers them to the
compilers of the suite lockfile. ``regenerate`` imports this module in its own process, and
preloads it in the forkserver that starts the workers of a parallel concretization.
"""

import spack.concretize


def _configured_compilers_only() -> None:
    """Replaces ``spack.concretize.ensure_compilers_in_configuration``."""


spack.concretize.ensure_compilers_in_configuration = _configured_compilers_only
