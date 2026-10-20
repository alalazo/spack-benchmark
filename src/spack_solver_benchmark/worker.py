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

import contextlib
import functools
import importlib
import multiprocessing
import operator
import os
import platform
import random
import resource
from typing import Any, Dict, List, NamedTuple, Tuple

import spack.solver.asp as asp
import spack.solver.compat
import spack.spec
import spack.traverse
import spack.util.timer
from spack.concretize_ui import SolveKind

from . import isolation, profiling
from .suite import Solved, load_suite

NO_COMPILER_DETECTION = "spack_solver_benchmark.no_compiler_detection"

#: Clingo statistics recorded for each driver call, with their path in the statistics of clingo
STATISTICS = {
    "atoms": ("problem", "lp", "atoms"),
    "rules": ("problem", "lp", "rules"),
    "bodies": ("problem", "lp", "bodies"),
    "vars": ("problem", "generator", "vars"),
    "constraints": ("problem", "generator", "constraints"),
    "choices": ("solving", "solvers", "choices"),
    "conflicts": ("solving", "solvers", "conflicts"),
    "restarts": ("solving", "solvers", "restarts"),
}


def warmup(payload: Tuple[str, str, str]) -> Dict[str, Any]:
    """Prepare the run directory, and warm its misc cache.

    Returns the inputs of the problem that come from the host and the builtin checkout, and the
    versions of clingo and Python that solve it.
    """
    suite_path, run_dir, builtin = payload
    suite = load_suite(suite_path)
    isolation.copy_environments(suite, run_dir)
    context = isolation.bind(suite, run_dir, builtin)
    # describe checks the lockfile, so a bad one fails before the indexes are built
    inputs = isolation.describe(context, run_dir)
    isolation.warm_misc_cache(context)
    clingo = getattr(spack.solver.compat.clingo(), "__version__", "unknown")
    return {**inputs, "clingo": clingo, "python": platform.python_version()}


class SampleRequest(NamedTuple):
    #: Path to the suite directory
    suite: str
    #: Directory with the store and misc cache of the run
    run_dir: str
    #: Checkout of spack-packages the recipes are read from
    builtin: str
    #: Name of the benchmark
    benchmark: str
    #: Seed of the shuffle of the problem
    seed: int
    #: Whether to profile the solve
    profile: bool = False


def _timings(timer: spack.util.timer.Timer) -> Dict[str, float]:
    return {**{phase: timer.duration(phase) for phase in timer.phases}, "total": timer.duration()}


def _statistics(stats: Dict[str, Any]) -> Dict[str, int]:
    return {
        name: int(functools.reduce(operator.getitem, path, stats))
        for name, path in STATISTICS.items()
    }


class _TimedDriver:
    """Stands in for the driver of a ``Solver``, and stores the timings and clingo statistics of
    each of its solves. Each solve reseeds the shuffle of the problem, since solver performance
    depends on the order of facts.
    """

    def __init__(self, driver: asp.PyclingoDriver, seed: int) -> None:
        self.driver = driver
        self.seed = seed
        # The driver shuffles the problem with the module-level generator of random
        os.environ["SPACK_SOLVER_RANDOMIZATION"] = "1"
        self.timers: List[Dict[str, float]] = []
        self.statistics: List[Dict[str, int]] = []

    def solve(self, *args, **kwargs):
        random.seed(f"{self.seed}/{len(self.timers)}")
        result, timer, stats = self.driver.solve(*args, **kwargs)
        self.timers.append(_timings(timer))
        self.statistics.append(_statistics(stats))
        return result, timer, stats

    def __getattr__(self, name: str) -> Any:
        return getattr(self.driver, name)


def _concretize(
    solver: asp.Solver, kind: SolveKind, specs: List[spack.spec.Spec]
) -> List[spack.spec.Spec]:
    """Concrete roots of the specs, solved with the methods of ``Solver`` that Spack uses for
    each kind.
    """
    if kind == SolveKind.WHEN_POSSIBLE:
        return [root for result in solver.solve_in_rounds(specs) for root in result.specs]
    if kind == SolveKind.SEPARATELY:
        return [root for spec in specs for root in solver.solve([spec]).specs]
    return solver.solve(specs).specs


def solve(request: SampleRequest) -> Dict[str, Any]:
    """Solve a benchmark once, and check its invariants. If requested, profile the solve."""
    suite = load_suite(request.suite)
    benchmark = suite.benchmarks[request.benchmark]
    context = isolation.bind(suite, request.run_dir, request.builtin, benchmark.config)
    compilers = isolation.lockfile_compilers(request.run_dir)[: benchmark.compilers]
    reuse_set = []
    if benchmark.reuse:
        reuse_set = isolation.lockfile_reuse_set(context, request.run_dir)[: benchmark.reuse]
    offered = [*spack.traverse.traverse_nodes(compilers), *reuse_set]
    sampler = profiling.StackSampler() if request.profile else None
    with sampler or contextlib.nullcontext():
        solver = asp.Solver(context=context, specs_factory=isolation.reuse_factory(offered))
        driver = solver.driver = _TimedDriver(solver.driver, request.seed)
        specs = [spack.spec.Spec(s) for s in benchmark.specs]
        roots = _concretize(solver, benchmark.kind, specs)
    solved = Solved(roots=roots, reuse_set=reuse_set)
    return {
        "timers": driver.timers,
        "statistics": driver.statistics,
        "hashes": [root.dag_hash() for root in roots],
        "failures": [msg for check in benchmark.invariants if (msg := check(solved))],
        "profile": profiling.to_json(sampler.profile) if sampler else None,
        # ru_maxrss is in kilobytes on Linux
        "peak_rss": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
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
