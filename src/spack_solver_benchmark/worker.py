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
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

import spack.solver.asp as asp
import spack.solver.compat
import spack.spec
import spack.traverse
import spack.util.timer
from spack.concretize_ui import SolveKind

from . import dump, isolation, profiling
from .suite import Solved, load_suite

NO_COMPILER_DETECTION = "spack_solver_benchmark.no_compiler_detection"

#: Directory of the control files of the solver, which their dumped names are relative to
SOLVER_DIR = os.path.dirname(asp.__file__)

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

    Returns the inputs of the problem that come from the host, the builtin checkout and the suite.
    """
    suite_path, run_dir, builtin = payload
    suite = load_suite(suite_path)
    isolation.copy_environments(suite, run_dir)
    context = isolation.bind(suite, run_dir, builtin)
    # describe checks the compilers, so a bad one fails before the indexes are built
    inputs = isolation.describe(context, run_dir)
    isolation.warm_misc_cache(context)
    return inputs


def tools() -> Dict[str, str]:
    """Versions of clingo and Python in this process."""
    clingo = getattr(spack.solver.compat.clingo(), "__version__", "unknown")
    return {"clingo": clingo, "python": platform.python_version()}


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
    #: Directory to write the problems of the sample to, if any, see :mod:`dump`
    dump_dir: Optional[str] = None


def _timings(timer: spack.util.timer.Timer) -> Dict[str, float]:
    return {**{phase: timer.duration(phase) for phase in timer.phases}, "total": timer.duration()}


def _statistics(stats: Dict[str, Any]) -> Dict[str, int]:
    return {
        name: int(functools.reduce(operator.getitem, path, stats))
        for name, path in STATISTICS.items()
    }


class _LoadRecorder:
    """Stands in for a clingo control, and records the files loaded into it."""

    def __init__(self, control: Any) -> None:
        self.control = control
        self.loaded: List[str] = []

    def load(self, path: str) -> None:
        self.loaded.append(path)
        self.control.load(path)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.control, name)


def _seed_shuffle(seed: int, solve: int) -> None:
    """Seed the module-level generator of random, which the driver shuffles problems with."""
    random.seed(f"{seed}/{solve}")


class _TimedDriver:
    """Stands in for the driver of a ``Solver``, and stores the timings and clingo statistics of
    each of its solves. Each solve reseeds the shuffle of the problem, since solver performance
    depends on the order of facts. If ``dump_dir`` is a directory, the problem of each solve is
    written there, see :mod:`dump`.
    """

    def __init__(self, driver: asp.PyclingoDriver, seed: int, dump_dir: Optional[str]) -> None:
        self.driver = driver
        self.seed = seed
        self.dump_dir = dump_dir
        os.environ["SPACK_SOLVER_RANDOMIZATION"] = "1"
        self.timers: List[Dict[str, float]] = []
        self.statistics: List[Dict[str, int]] = []
        #: Problem file and control files of each dumped solve
        self.solves: List[Dict[str, Any]] = []

    def solve(self, setup: asp.SpackSolverSetup, *args, **kwargs):
        _seed_shuffle(self.seed, len(self.timers))
        control = _LoadRecorder(spack.solver.compat.default_clingo_control())
        result, timer, stats = self.driver.solve(setup, *args, control=control, **kwargs)
        if self.dump_dir:
            self._dump(setup, control.loaded)
        self.timers.append(_timings(timer))
        self.statistics.append(_statistics(stats))
        return result, timer, stats

    def _dump(self, setup: asp.SpackSolverSetup, loaded: List[str]) -> None:
        statements = asp._strip_asp_problem(setup.gen.asp_problem)
        control_files = [os.path.relpath(path, SOLVER_DIR) for path in loaded]
        entry = dump.write_solve(self.dump_dir, len(self.solves), statements, control_files)
        self.solves.append(entry)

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
        driver = solver.driver = _TimedDriver(solver.driver, request.seed, request.dump_dir)
        specs = [spack.spec.Spec(s) for s in benchmark.specs]
        roots = _concretize(solver, benchmark.kind, specs)
    if request.dump_dir:
        dump.write_benchmark(
            request.dump_dir, benchmark.labels(), request.seed, benchmark.timeout, driver.solves
        )
    solved = Solved(roots=roots, reuse_set=reuse_set)
    return {
        "timers": driver.timers,
        "statistics": driver.statistics,
        "hashes": [root.dag_hash() for root in roots],
        "failures": [msg for check in benchmark.invariants if (msg := check(solved))],
        "profile": profiling.to_json(sampler.profile) if sampler else None,
        "peak_rss": _peak_rss(),
    }


def _peak_rss() -> int:
    # ru_maxrss is in kilobytes on Linux
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024


class ReplayRequest(NamedTuple):
    #: Directory with the problems of the benchmark
    directory: str
    #: Problem file and control files of each solve, as recorded in the dump
    solves: List[Dict[str, Any]]
    #: Seed of the shuffle of the problems
    seed: int


class ReplayError(Exception):
    pass


def replay(request: ReplayRequest) -> Dict[str, Any]:
    """Load, ground and solve the dumped problems of a benchmark with the control files of this
    Spack, as the driver does. Each problem is shuffled as by :class:`_TimedDriver`, so the seed of
    the dumped sample gives clingo the same input as that sample.
    """
    timers, statistics = [], []
    for n, solve in enumerate(request.solves):
        path = os.path.join(request.directory, solve["problem"])
        control_files = [os.path.join(SOLVER_DIR, name) for name in solve["control_files"]]
        # The problem of the previous solve is released before this one is read
        timer, stats = _solve_problem(_shuffled_problem(path, request.seed, n), control_files)
        timers.append(_timings(timer))
        statistics.append(_statistics(stats))
    return {"timers": timers, "statistics": statistics, "peak_rss": _peak_rss()}


def _shuffled_problem(path: str, seed: int, solve: int) -> str:
    statements = dump.read_statements(path)
    _seed_shuffle(seed, solve)
    random.shuffle(statements)
    return "\n".join(statements)


def _solve_problem(
    problem: str, control_files: List[str]
) -> Tuple[spack.util.timer.Timer, Dict[str, Any]]:
    """Load, ground and solve a problem with Spack's clingo settings. The shown symbols of each
    model are extracted during the solve, as in a solve of the driver. Raises if there is no
    model, or if the best one has errors.
    """
    timer = spack.util.timer.Timer()
    control = spack.solver.compat.default_clingo_control()
    with timer.measure("load"):
        control.add("base", [], problem)
        for path in control_files:
            control.load(path)
    with timer.measure("ground"):
        control.ground([("base", [])])
    models = []

    def on_model(model):
        models.append((model.cost, model.symbols(shown=True, terms=True)))

    with timer.measure("solve"):
        with control.solve(on_model=on_model, async_=True) as handle:
            satisfiable = handle.get().satisfiable
    timer.stop()
    if not satisfiable:
        raise ReplayError("the problem is unsatisfiable")
    _, symbols = min(models)
    errors = asp.extract_args(symbols, "error")
    if errors:
        raise ReplayError(f"the best model has {len(errors)} errors, e.g. {errors[0]}")
    return timer, control.statistics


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


def detect_compilers(payload: Tuple[str, str, str]) -> List[str]:
    """Write the compilers in ``PATH`` to the scope of a suite declaring none, and return their
    names. The calling process must not be a daemon.
    """
    suite_path, run_dir, builtin = payload
    context = isolation.bind(load_suite(suite_path), run_dir, builtin)
    return [c.format("{name}{@version}") for c in isolation.detect_compilers(context)]
