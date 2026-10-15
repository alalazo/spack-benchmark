# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Suites of concretization benchmarks.

A suite is a directory containing a ``suite.py`` module, which defines a module level ``SUITE``
object, and the data files the suite needs:

- ``config/``: a Spack configuration scope, setting e.g. the target granularity;
- ``compilers/``: an environment whose ``spack.lock`` holds the concrete compilers offered for
  reuse during every solve.

Suite modules are loaded by path with :func:`load_suite`, both in the command and in every worker
process, so they do not need to be importable or picklable.
"""

import importlib.machinery
import os
import re
import types
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence

import spack.spec

#: Directory containing the suites shipped with the extension
SUITES_DIR = os.path.join(os.path.dirname(__file__), "suites")

#: Default per-sample timeout, in seconds
DEFAULT_TIMEOUT = 300.0

#: An invariant gets the concrete roots of a solve, and returns an error message on failure
Invariant = Callable[[List[spack.spec.Spec]], Optional[str]]


def satisfies(constraint: str) -> Invariant:
    """Invariant requiring every concrete root to satisfy a constraint."""

    def check(roots: List[spack.spec.Spec]) -> Optional[str]:
        for root in roots:
            if not root.satisfies(constraint):
                return f"{root.name} does not satisfy '{constraint}'"
        return None

    return check


class Benchmark(NamedTuple):
    #: Unique name of the benchmark within its suite
    name: str
    #: Spec solved by the benchmark
    spec: str
    #: Maximum wall time of a sample, in seconds
    timeout: float
    #: Invariants checked on the concrete roots of every sample
    invariants: Sequence[Invariant]


class Suite:
    """A set of benchmarks sharing one configuration scope and one compiler lockfile."""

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
        spec: str,
        timeout: float = DEFAULT_TIMEOUT,
        invariants: Sequence[Invariant] = (),
    ) -> None:
        if name in self.benchmarks:
            raise ValueError(f"benchmark '{name}' is defined twice")
        self.benchmarks[name] = Benchmark(
            name=name, spec=spec, timeout=timeout, invariants=list(invariants)
        )

    def select(self, pattern: Optional[str] = None) -> List[Benchmark]:
        """Benchmarks whose name matches the regular expression passed as argument."""
        if pattern is None:
            return list(self.benchmarks.values())
        regex = re.compile(pattern)
        return [b for b in self.benchmarks.values() if regex.search(b.name)]

    @property
    def config_dir(self) -> str:
        return os.path.join(self.path, "config")

    @property
    def compilers_dir(self) -> str:
        return os.path.join(self.path, "compilers")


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
    """Load a suite shipped with the extension, by name."""
    if name not in suite_names():
        raise SuiteError(f"no suite named '{name}', available: {', '.join(suite_names())}")
    return load_suite(os.path.join(SUITES_DIR, name))
