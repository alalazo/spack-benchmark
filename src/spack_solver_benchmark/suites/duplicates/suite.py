# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
from spack_solver_benchmark.suite import Suite, satisfies

#: Recipes capping a Python build tool (py-cython, py-pip or py-setuptools), whose DAG has two
#: nodes of that tool under "minimal" and a different DAG under "none"
DUPLICATED = ["py-charm4py", "py-cylp", "py-networkit", "py-scikits-odes", "py-scs"]

#: Inputs with the same DAG under every strategy
NOT_DUPLICATED = ["hdf5+mpi", "mfem", "py-deephyper"]

#: "full" is experimental, so a failure or a changed hash under it may be a bug of the strategy
STRATEGIES = ("none", "minimal", "full")

SUITE = Suite(description="solves under each duplicates strategy", platforms=["linux"])
for spec in DUPLICATED + NOT_DUPLICATED:
    for strategy in STRATEGIES:
        SUITE.add(
            name=spec,
            specs=[spec],
            kind="together",
            params={"duplicates": strategy},
            config={"concretizer": {"duplicates": {"strategy": strategy}}},
            invariants=[satisfies(spec)],
        )
