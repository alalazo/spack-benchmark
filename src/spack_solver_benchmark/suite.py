# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Suites of concretization benchmarks.

A suite is a directory containing a ``suite.py`` module, which defines a module level ``SUITE``
object, and the data files the suite needs:

- ``config/``: a Spack configuration scope, setting e.g. the target granularity, and declaring
  compilers as externals if the suite uses compilers of the host;
- ``compilers/``: optionally, an environment whose ``spack.lock`` holds the concrete compilers
  offered for reuse during every solve, in the order benchmarks take them;
- ``reuse/``: optionally, an environment whose ``spack.lock`` holds the concrete specs that
  benchmarks with a ``reuse`` parameter take their reuse set from.

Suite modules are loaded by path with :func:`load_suite`, both in the command and in every worker
process, so they do not need to be importable or picklable.
"""

import importlib.machinery
import os
import types
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence

import spack.spec
from spack.concretize_ui import SolveKind
from spack.config import InternalConfigScope

from .results import format_name, matches

#: Directory containing the suites shipped with the extension
SUITES_DIR = os.path.join(os.path.dirname(__file__), "suites")

#: Default per-sample timeout, in seconds
DEFAULT_TIMEOUT = 300.0


class Solved(NamedTuple):
    """What a sample produced, passed to the invariants of its benchmark."""

    #: Concrete roots of the solve
    roots: List[spack.spec.Spec]
    #: Specs offered for reuse from the reuse lockfile
    reuse_set: List[spack.spec.Spec]


#: An invariant gets what a sample produced, and returns an error message on failure
Invariant = Callable[[Solved], Optional[str]]


def satisfies(constraint: str) -> Invariant:
    """Invariant requiring every concrete root to satisfy a constraint."""

    def check(solved: Solved) -> Optional[str]:
        for root in solved.roots:
            if not root.satisfies(constraint):
                return f"{root.name} does not satisfy '{constraint}'"
        return None

    return check


def no_duplicates(*, allow: Sequence[str] = ()) -> Invariant:
    """Invariant requiring each package to appear at most once among the link and run
    dependencies of every concrete root, except for the packages in ``allow``.
    """

    def check(solved: Solved) -> Optional[str]:
        for root in solved.roots:
            seen = set()
            for node in root.traverse(deptype=("link", "run")):
                if node.name in seen and node.name not in allow:
                    return f"{root.name} has more than one link or run dependency on {node.name}"
                seen.add(node.name)
        return None

    return check


def reused(constraint: str) -> Invariant:
    """Invariant requiring every concrete root to be in the reuse set, when the reuse set has a
    spec satisfying a constraint.
    """
    abstract = spack.spec.Spec(constraint)

    def check(solved: Solved) -> Optional[str]:
        candidates = [
            s for s in solved.reuse_set if s.name == abstract.name and s.satisfies(abstract)
        ]
        if not candidates:
            return None
        hashes = {s.dag_hash() for s in solved.reuse_set}
        for root in solved.roots:
            if root.dag_hash() not in hashes:
                return (
                    f"{root.name} was not reused, but {len(candidates)} specs in the reuse set "
                    f"satisfy '{constraint}'"
                )
        return None

    return check


class Benchmark(NamedTuple):
    #: Name shared by the benchmarks that differ only in their parameters
    series: str
    #: Values that distinguish the benchmarks of a series, recorded in every sample
    params: Dict[str, Any]
    #: Root specs solved by the benchmark
    specs: List[str]
    #: Maximum wall time of a sample, in seconds
    timeout: float
    #: Invariants checked on the concrete roots of every sample
    invariants: Sequence[Invariant]
    #: Configuration scope of the benchmark, above the suite scope
    config: Dict[str, Any]

    @property
    def name(self) -> str:
        """Unique name of the benchmark within its suite, made of its series and parameters."""
        return format_name(self.series, self.params)

    def labels(self) -> Dict[str, Any]:
        """Fields of a sample record that identify the benchmark."""
        return {
            "benchmark": self.name,
            "series": self.series,
            "params": self.params,
            "config": self.config,
        }

    @property
    def kind(self) -> SolveKind:
        """How the roots are distributed over solves."""
        return SolveKind(self.params["kind"])

    @property
    def compilers(self) -> Optional[int]:
        """Number of compilers from the suite lockfile offered for reuse, None for all."""
        return self.params.get("compilers")

    @property
    def reuse(self) -> Optional[int]:
        """Number of specs from the reuse lockfile offered for reuse, None for no reuse set."""
        return self.params.get("reuse")


class Suite:
    """A set of benchmarks sharing one configuration scope, and the compilers of the suite."""

    def __init__(self, *, description: str, platforms: Sequence[str]) -> None:
        self.description = description
        self.platforms = list(platforms)
        self.benchmarks: Dict[str, Benchmark] = {}
        #: Set by load_suite
        self.name = ""
        self.path = ""

    def add(
        self,
        *,
        name: str,
        specs: Sequence[str],
        kind: str,
        params: Optional[Dict[str, Any]] = None,
        compilers: Optional[int] = None,
        reuse: Optional[int] = None,
        timeout: float = DEFAULT_TIMEOUT,
        invariants: Sequence[Invariant] = (),
        config: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Add a benchmark to the suite. ``name`` is the name of its series, ``params`` tell
        apart the benchmarks of a series.

        ``specs`` are solved as the roots of an environment, distributed over solves as ``kind``
        prescribes: ``together``, ``when_possible`` or ``separately``. ``compilers`` is the number
        of compilers from the compiler lockfile offered for reuse, all of them if None. ``reuse``
        is the number of specs from the reuse lockfile offered for reuse, none if None. The kind,
        the number of roots, and ``compilers`` and ``reuse`` when set, are added to the
        parameters of the benchmark.

        ``config`` is a configuration scope, e.g. ``{"concretizer": {"static_analysis": True}}``,
        that takes precedence over the suite scope. It is not added to the parameters, so
        benchmarks differing only in ``config`` must set ``params``.
        """
        if isinstance(specs, str) or not specs:
            raise ValueError(f"'specs' must be a non-empty list of specs, not {specs!r}")
        kinds = [k.value for k in SolveKind]
        if kind not in kinds:
            raise ValueError(f"'kind' must be one of {', '.join(kinds)}, not {kind!r}")
        params = params or {}
        for key in ("kind", "roots", "compilers", "reuse"):
            if key in params:
                raise ValueError(f"'{key}' is set by Suite.add, not in params")
        params = {"kind": kind, "roots": len(specs), **params}
        for key, value in (("compilers", compilers), ("reuse", reuse)):
            if value is None:
                continue
            if not isinstance(value, int) or value < 0:
                raise ValueError(f"'{key}' must be a non-negative integer, not {value!r}")
            params[key] = value
        config = config or {}
        # Raises if the scope does not match the configuration schema
        InternalConfigScope("benchmark", config)
        benchmark = Benchmark(
            series=name,
            params=params,
            specs=list(specs),
            timeout=timeout,
            invariants=list(invariants),
            config=config,
        )
        if benchmark.name in self.benchmarks:
            raise ValueError(f"benchmark '{benchmark.name}' is defined twice")
        self.benchmarks[benchmark.name] = benchmark

    def select(self, pattern: Optional[str] = None) -> List[Benchmark]:
        """Benchmarks whose name, which includes their parameters, matches the regular expression
        passed as argument.
        """
        return [b for b in self.benchmarks.values() if matches(pattern, b.name)]

    @property
    def config_dir(self) -> str:
        return os.path.join(self.path, "config")

    @property
    def compilers_dir(self) -> str:
        return os.path.join(self.path, "compilers")

    @property
    def reuse_dir(self) -> str:
        return os.path.join(self.path, "reuse")


class SuiteError(Exception):
    pass


def load_suite(path: str) -> Suite:
    """Execute the ``suite.py`` module in the directory passed as argument, and return its
    ``SUITE`` object.
    """
    path = os.path.abspath(path)
    name = os.path.basename(path)
    module_path = os.path.join(path, "suite.py")
    if not os.path.isfile(module_path):
        raise SuiteError(f"no suite.py in {path}")
    loader = importlib.machinery.SourceFileLoader(f"spack_benchmark_suite_{name}", module_path)
    module = types.ModuleType(loader.name)
    module.__file__ = module_path
    loader.exec_module(module)
    suite = getattr(module, "SUITE", None)
    if not isinstance(suite, Suite):
        raise SuiteError(f"{module_path} does not define a SUITE object")
    suite.name, suite.path = name, path
    return suite


def suite_names() -> List[str]:
    """Names of the suites shipped with the extension."""
    return sorted(
        x
        for x in os.listdir(SUITES_DIR)
        if os.path.isfile(os.path.join(SUITES_DIR, x, "suite.py"))
    )


def find_suite(name: str) -> Suite:
    """Load a suite from its directory if the argument contains a path separator, otherwise a
    suite shipped with the extension, by name.
    """
    if os.sep in name:
        return load_suite(name)
    if name not in suite_names():
        raise SuiteError(f"no suite named '{name}', available: {', '.join(suite_names())}")
    return load_suite(os.path.join(SUITES_DIR, name))
