# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
from spack_solver_benchmark.suite import Suite, reused, satisfies

SPECS = ["hdf5+mpi", "mfem", "paraview+mpi"]

SUITE = Suite(
    description="solves with 0 to 1900 specs of the E4S stack offered for reuse",
    platforms=["linux"],
)
for spec in SPECS:
    # The reuse lockfile has 1973 reusable specs
    for k in (0, 250, 500, 1000, 1900):
        SUITE.add(
            name=spec,
            specs=[spec],
            kind="together",
            reuse=k,
            invariants=[satisfies(spec), reused(spec)],
        )
