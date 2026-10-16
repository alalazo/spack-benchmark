# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
from spack_solver_benchmark.suite import Suite, satisfies

SPECS = [
    "hdf5++shared++mpi",
    "trilinos++shared++mpi",
    "paraview++mpi++shared",
    "trilinos ++mpi ^hdf5++shared",
    "trilinos ++mpi ^hdf5++shared ^openblas+pic",
    "trilinos++shared++mpi ^hdf5++shared++mpi ^openblas+pic",
]

#: Variants set on many nodes of the trilinos DAG, propagated with the values they have in the
#: compiler lockfile: a value that differs from a node of a reused compiler fails the solve with
#: an internal solver error
PROPAGATED = ["++shared", "++fortran", "~~cuda", "~~rocm", "~~openmp", "~~ipo"]

SUITE = Suite(description="variant propagation", platforms=["linux"])
for spec in SPECS:
    SUITE.add(name=spec, specs=[spec], kind="together", invariants=[satisfies(spec)])
for k in (0, 1, 2, 4, 6):
    spec = "trilinos+mpi" + "".join(PROPAGATED[:k])
    SUITE.add(
        name="trilinos+mpi",
        specs=[spec],
        kind="together",
        params={"propagated": k},
        invariants=[satisfies(spec)],
    )
