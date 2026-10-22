# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
from spack_solver_benchmark.specs import RADIUSS
from spack_solver_benchmark.suite import Suite, satisfies

SUITE = Suite(
    description="RADIUSS packages, one solve each, with the system gcc as external compiler",
    platforms=["linux"],
)
for spec in RADIUSS:
    SUITE.add(name=spec, specs=[spec], kind="together", invariants=[satisfies(spec)])
