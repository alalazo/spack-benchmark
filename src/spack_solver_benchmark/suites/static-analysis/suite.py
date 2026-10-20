# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
from spack_solver_benchmark.suite import Suite, satisfies

SPECS = ["hdf5+mpi", "mfem", "paraview+mpi", "py-scipy"]

SUITE = Suite(
    description="solves with static analysis off and on, under the requirements of E4S",
    platforms=["linux"],
)
for spec in SPECS:
    for enabled in (False, True):
        SUITE.add(
            name=spec,
            specs=[spec],
            kind="together",
            params={"static_analysis": enabled},
            config={"concretizer": {"static_analysis": enabled}},
            invariants=[satisfies(spec)],
        )
