# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
from spack_solver_benchmark.specs import RADIUSS
from spack_solver_benchmark.suite import Suite

#: Roots that cannot be unified with each other, so that when_possible solves in two rounds
CONFLICTS = ["hypre+mpi", "hypre~mpi", "mfem+mpi", "mfem~mpi"]

#: Seconds per sample: with all the roots, shuffled samples took from 70 s to over 600 s
TIMEOUT = 1200

#: Number of roots solved by each kind
ALL = (4, 8, 16, len(RADIUSS))
ROOTS = {"together": ALL, "when_possible": ALL, "separately": (4, 8)}

SUITE = Suite(
    description="RADIUSS packages solved as one environment, per solve kind", platforms=["linux"]
)
for kind, ks in ROOTS.items():
    for k in ks:
        SUITE.add(name="radiuss", specs=RADIUSS[:k], kind=kind, timeout=TIMEOUT)
for k in (4, 8, 16):
    SUITE.add(
        name="radiuss+conflicts",
        specs=RADIUSS[:k] + CONFLICTS,
        kind="when_possible",
        timeout=TIMEOUT,
    )
