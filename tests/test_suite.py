# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import pytest

import spack.spec

from spack_solver_benchmark.suite import SuiteError, find_suite, load_suite, satisfies, suite_names

SUITE_PY = """
from spack_solver_benchmark.suite import Suite
SUITE = Suite(description="test suite", platforms=["linux"])
for name in ("mfem", "mfem-cuda", "hypre"):
    SUITE.add(name=name, spec=name)
"""


def test_load_suite_by_path(tmp_path):
    (tmp_path / "suite.py").write_text(SUITE_PY)
    suite = load_suite(str(tmp_path))
    assert (suite.name, suite.path, suite.description) == (
        tmp_path.name,
        str(tmp_path),
        "test suite",
    )
    assert [b.name for b in suite.select()] == ["mfem", "mfem-cuda", "hypre"]
    assert [b.name for b in suite.select("^mfem")] == ["mfem", "mfem-cuda"]
    assert [b.name for b in suite.select("^mfem$")] == ["mfem"]


def test_load_suite_errors(tmp_path):
    with pytest.raises(SuiteError, match="no suite.py"):
        load_suite(str(tmp_path))
    (tmp_path / "suite.py").write_text("x = 1\n")
    with pytest.raises(SuiteError, match="does not define a SUITE"):
        load_suite(str(tmp_path))
    (tmp_path / "suite.py").write_text(SUITE_PY + "SUITE.add(name='hypre', spec='hypre')\n")
    with pytest.raises(ValueError, match="'hypre' is defined twice"):
        load_suite(str(tmp_path))


def test_satisfies():
    roots = [spack.spec.Spec("mfem@4.7+mpi")]
    assert satisfies("mfem+mpi")(roots) is None
    assert satisfies("mfem~mpi")(roots) == "mfem does not satisfy 'mfem~mpi'"


def test_shipped_suites_load():
    assert "radiuss" in suite_names()
    for name in suite_names():
        assert find_suite(name).benchmarks
