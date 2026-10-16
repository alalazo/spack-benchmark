# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
from spack_solver_benchmark.suite import Suite, no_duplicates, satisfies

SPECS = ["hdf5+mpi", "mfem", "paraview+mpi"]

SUITE = Suite(description="solves with 1 to 8 compilers offered for reuse", platforms=["linux"])
for spec in SPECS:
    for k in (1, 2, 4, 8):
        SUITE.add(
            name=spec,
            specs=[spec],
            kind="together",
            compilers=k,
            # Nodes reused from the DAG of a compiler link to the runtime of the compiler that
            # built them
            invariants=[satisfies(spec), no_duplicates(allow=["gcc-runtime"])],
        )
