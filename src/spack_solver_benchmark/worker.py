# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Functions run in the worker processes of ``spack solve-benchmark``.

This lives in the importable ``spack_solver_benchmark`` package (rather than in the
Spack extension command module) so it can be re-imported by name in worker
processes. ``multiprocessing`` pickles the target by reference, and under the
``forkserver`` start method each worker must import the target's module from scratch.
The command module is loaded by Spack under a synthetic ``spack.extensions.*`` name
that no fresh interpreter can import, so the target cannot live there.
"""

import importlib
import multiprocessing
from typing import Any, Dict, List, NamedTuple, Tuple

import spack.solver.asp as asp
import spack.spec
import spack.traverse

from . import isolation
from .results import PHASES
from .suite import Solved, load_suite

NO_COMPILER_DETECTION = "spack_solver_benchmark.no_compiler_detection"


def warmup(payload: Tuple[str, str, str]) -> Dict[str, Any]:
    """Prepare the run directory, and warm its misc cache.

    Returns the inputs of the problem that come from the host and the builtin checkout.
    """
    suite_path, run_dir, builtin = payload
    suite = load_suite(suite_path)
    isolation.copy_environments(suite, run_dir)
    context = isolation.bind(suite, run_dir, builtin)
    # describe checks the lockfile, so a bad one fails before the indexes are built
    inputs = isolation.describe(context, run_dir)
    isolation.warm_misc_cache(context)
    return inputs


class SampleRequest(NamedTuple):
    #: Path to the suite directory
    suite: str
    #: Directory with the store and misc cache of the run
    run_dir: str
    #: Checkout of spack-packages the recipes are read from
    builtin: str
    #: Name of the benchmark
    benchmark: str


def solve(request: SampleRequest) -> Dict[str, Any]:
    """Solve a benchmark once, and check its invariants."""
    suite = load_suite(request.suite)
    benchmark = suite.benchmarks[request.benchmark]
    context = isolation.bind(suite, request.run_dir, request.builtin)
    compilers = isolation.lockfile_compilers(request.run_dir)[: benchmark.compilers]
    reuse_set = []
    if benchmark.reuse:
        reuse_set = isolation.lockfile_reuse_set(context, request.run_dir)[: benchmark.reuse]
    offered = [*spack.traverse.traverse_nodes(compilers), *reuse_set]
    solver = asp.Solver(context=context, specs_factory=isolation.reuse_factory(offered))
    result, timer, _ = solver.solve_with_stats([spack.spec.Spec(benchmark.spec)])
    solved = Solved(roots=result.specs, reuse_set=reuse_set)
    timers = {phase: timer.duration(phase) for phase in PHASES}
    timers["total"] = timer.duration()
    return {
        "timers": [timers],
        "hashes": [root.dag_hash() for root in solved.roots],
        "failures": [msg for check in benchmark.invariants if (msg := check(solved))],
    }


def regenerate(payload: Tuple[str, str, str]) -> List[isolation.Regenerated]:
    """Concretize the environments of a suite again, and write their lockfiles in the suite.

    Compilers on the host are not detected, see :mod:`no_compiler_detection`. The calling process
    must not be a daemon.
    """
    multiprocessing.set_start_method("forkserver", force=True)
    multiprocessing.set_forkserver_preload([NO_COMPILER_DETECTION])
    importlib.import_module(NO_COMPILER_DETECTION)
    suite_path, run_dir, builtin = payload
    return isolation.regenerate(load_suite(suite_path), run_dir, builtin)
