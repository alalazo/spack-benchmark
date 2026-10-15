# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
from spack_solver_benchmark.suite import Suite, satisfies

SPECS = [
    "aluminum",
    "ascent",
    "axom",
    "blt",
    "caliper",
    "care",
    "chai",
    "conduit",
    "dihydrogen",
    "flux-core",
    "flux-sched",
    "flux-security",
    "glvis",
    "hiptt",
    "hydrogen",
    "hypre",
    "lbann",
    "lvarray",
    "mfem",
    "py-hatchet",
    "py-maestrowf",
    "py-merlin",
    "py-shroud",
    "raja",
    "samrai",
    "scr",
    "sundials",
    "umpire",
    "visit",
    "xbraid",
    "zfp",
    "py-cinemasci",
    "py-deephyper",
    "cairo",
]

SUITE = Suite(description="RADIUSS packages, one solve each", platforms=["linux"])
for spec in SPECS:
    SUITE.add(name=spec, spec=spec, invariants=[satisfies(spec)])
