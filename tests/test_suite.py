# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import pytest

import spack.deptypes as dt
import spack.spec

from spack_solver_benchmark.suite import (
    Suite,
    SuiteError,
    find_suite,
    load_suite,
    no_duplicates,
    satisfies,
    suite_names,
)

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


def test_parameters_name_benchmarks():
    suite = Suite(description="series", platforms=["linux"])
    for k in (1, 2):
        suite.add(name="hdf5", spec="hdf5", params={"mpi": True, "compilers": k})
    suite.add(name="hdf5", spec="hdf5")
    assert [(b.name, b.series, b.params, b.compilers) for b in suite.select()] == [
        ("hdf5 [mpi=True, compilers=1]", "hdf5", {"mpi": True, "compilers": 1}, 1),
        ("hdf5 [mpi=True, compilers=2]", "hdf5", {"mpi": True, "compilers": 2}, 2),
        ("hdf5", "hdf5", {}, None),
    ]
    assert [b.name for b in suite.select("compilers=2")] == ["hdf5 [mpi=True, compilers=2]"]
    with pytest.raises(ValueError, match="'hdf5 \\[mpi=True, compilers=1\\]' is defined twice"):
        suite.add(name="hdf5", spec="hdf5", params={"mpi": True, "compilers": 1})


def test_no_duplicates():
    root, mpi, zlib, other_zlib = (spack.spec.Spec(x) for x in ("hdf5", "mpich", "zlib", "zlib"))
    root.add_dependency_edge(mpi, depflag=dt.LINK, virtuals=())
    mpi.add_dependency_edge(zlib, depflag=dt.LINK, virtuals=())
    root.add_dependency_edge(other_zlib, depflag=dt.BUILD, virtuals=())
    assert no_duplicates()([root]) is None

    root.add_dependency_edge(other_zlib, depflag=dt.LINK, virtuals=())
    message = "hdf5 has more than one link or run dependency on zlib"
    assert no_duplicates()([root]) == message
    assert no_duplicates(allow=["zlib"])([root]) is None
