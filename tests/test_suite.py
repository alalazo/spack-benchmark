# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import pytest

import spack.config
import spack.deptypes as dt
import spack.spec
from spack.concretize_ui import SolveKind

from spack_solver_benchmark.suite import (
    Solved,
    Suite,
    SuiteError,
    find_suite,
    load_suite,
    no_duplicates,
    reused,
    satisfies,
    suite_names,
)

SUITE_PY = """
from spack_solver_benchmark.suite import Suite
SUITE = Suite(description="test suite", platforms=["linux"])
for name in ("mfem", "mfem-cuda", "hypre"):
    SUITE.add(name=name, specs=[name], kind="together")
"""


def test_load_suite_by_path(tmp_path):
    (tmp_path / "suite.py").write_text(SUITE_PY)
    suite = load_suite(str(tmp_path))
    assert (suite.name, suite.path, suite.description) == (
        tmp_path.name,
        str(tmp_path),
        "test suite",
    )
    assert [b.series for b in suite.select()] == ["mfem", "mfem-cuda", "hypre"]
    assert [b.series for b in suite.select("^mfem")] == ["mfem", "mfem-cuda"]
    assert [b.name for b in suite.select("^mfem ")] == ["mfem [kind=together, roots=1]"]


def test_load_suite_errors(tmp_path):
    with pytest.raises(SuiteError, match="no suite.py"):
        load_suite(str(tmp_path))
    (tmp_path / "suite.py").write_text("x = 1\n")
    with pytest.raises(SuiteError, match="does not define a SUITE"):
        load_suite(str(tmp_path))
    (tmp_path / "suite.py").write_text(
        SUITE_PY + "SUITE.add(name='hypre', specs=['hypre'], kind='together')\n"
    )
    with pytest.raises(ValueError, match="'hypre \\[kind=together, roots=1\\]' is defined twice"):
        load_suite(str(tmp_path))


def test_satisfies():
    roots = [spack.spec.Spec("mfem@4.7+mpi")]
    assert satisfies("mfem+mpi")(Solved(roots, [])) is None
    assert satisfies("mfem~mpi")(Solved(roots, [])) == "mfem does not satisfy 'mfem~mpi'"


def test_shipped_suites_load():
    assert "radiuss" in suite_names()
    for name in suite_names():
        assert find_suite(name).benchmarks


def test_parameters_name_benchmarks():
    suite = Suite(description="series", platforms=["linux"])
    for k in (1, 2):
        suite.add(name="hdf5", specs=["hdf5"], kind="together", params={"mpi": True}, compilers=k)
    suite.add(name="hdf5", specs=["hdf5"], kind="together")
    together = {"kind": "together", "roots": 1}
    assert [(b.name, b.series, b.params, b.compilers) for b in suite.select()] == [
        (
            "hdf5 [kind=together, roots=1, mpi=True, compilers=1]",
            "hdf5",
            {**together, "mpi": True, "compilers": 1},
            1,
        ),
        (
            "hdf5 [kind=together, roots=1, mpi=True, compilers=2]",
            "hdf5",
            {**together, "mpi": True, "compilers": 2},
            2,
        ),
        ("hdf5 [kind=together, roots=1]", "hdf5", together, None),
    ]
    assert [b.name for b in suite.select("compilers=2")] == [
        "hdf5 [kind=together, roots=1, mpi=True, compilers=2]"
    ]
    with pytest.raises(ValueError, match="mpi=True, compilers=1\\]' is defined twice"):
        suite.add(name="hdf5", specs=["hdf5"], kind="together", params={"mpi": True}, compilers=1)


def test_no_duplicates():
    root, mpi, zlib, other_zlib = (spack.spec.Spec(x) for x in ("hdf5", "mpich", "zlib", "zlib"))
    root.add_dependency_edge(mpi, depflag=dt.LINK, virtuals=())
    mpi.add_dependency_edge(zlib, depflag=dt.LINK, virtuals=())
    root.add_dependency_edge(other_zlib, depflag=dt.BUILD, virtuals=())
    assert no_duplicates()(Solved([root], [])) is None

    root.add_dependency_edge(other_zlib, depflag=dt.LINK, virtuals=())
    message = "hdf5 has more than one link or run dependency on zlib"
    assert no_duplicates()(Solved([root], [])) == message
    assert no_duplicates(allow=["zlib"])(Solved([root], [])) is None


def test_runner_parameters_are_keywords():
    suite = Suite(description="series", platforms=["linux"])
    suite.add(
        name="hdf5", specs=["hdf5"], kind="together", params={"mpi": True}, compilers=2, reuse=0
    )
    (benchmark,) = suite.select()
    assert (benchmark.name, benchmark.compilers, benchmark.reuse) == (
        "hdf5 [kind=together, roots=1, mpi=True, compilers=2, reuse=0]",
        2,
        0,
    )
    with pytest.raises(ValueError, match="'reuse' is set by Suite.add, not in params"):
        suite.add(name="hdf5", specs=["hdf5"], kind="together", params={"reuse": 1})
    with pytest.raises(ValueError, match="'compilers' must be a non-negative integer, not '2'"):
        suite.add(name="hdf5", specs=["hdf5"], kind="together", compilers="2")


def concrete(text):
    spec = spack.spec.Spec(text)
    spec._mark_concrete()
    return spec


def test_reused():
    old, new, root = concrete("zlib@1.2"), concrete("zlib@1.3"), concrete("zlib@1.3+pic")
    check = reused("zlib@1.3")
    assert check(Solved([new], [old, new])) is None
    assert check(Solved([root], [old])) is None
    message = "zlib was not reused, but 1 specs in the reuse set satisfy 'zlib@1.3'"
    assert check(Solved([root], [old, new])) == message


def test_roots_and_kind():
    suite = Suite(description="environments", platforms=["linux"])
    suite.add(name="env", specs=["hdf5", "mfem"], kind="when_possible")
    (benchmark,) = suite.select()
    assert (benchmark.name, benchmark.specs, benchmark.kind) == (
        "env [kind=when_possible, roots=2]",
        ["hdf5", "mfem"],
        SolveKind.WHEN_POSSIBLE,
    )
    with pytest.raises(ValueError, match="'specs' must be a non-empty list of specs, not 'hdf5'"):
        suite.add(name="env", specs="hdf5", kind="together")
    with pytest.raises(ValueError, match="'specs' must be a non-empty list of specs, not \\[\\]"):
        suite.add(name="env", specs=[], kind="together")
    message = "'kind' must be one of together, when_possible, separately, not 'unify'"
    with pytest.raises(ValueError, match=message):
        suite.add(name="env", specs=["hdf5"], kind="unify")
    with pytest.raises(ValueError, match="'roots' is set by Suite.add, not in params"):
        suite.add(name="env", specs=["hdf5"], kind="together", params={"roots": 3})


def test_config_scope_of_a_benchmark():
    suite = Suite(description="config", platforms=["linux"])
    for enabled in (False, True):
        suite.add(
            name="hdf5",
            specs=["hdf5"],
            kind="together",
            params={"static_analysis": enabled},
            config={"concretizer": {"static_analysis": enabled}},
        )
    suite.add(name="zlib", specs=["zlib"], kind="together")
    assert [(b.name, b.config) for b in suite.select()] == [
        (
            "hdf5 [kind=together, roots=1, static_analysis=False]",
            {"concretizer": {"static_analysis": False}},
        ),
        (
            "hdf5 [kind=together, roots=1, static_analysis=True]",
            {"concretizer": {"static_analysis": True}},
        ),
        ("zlib [kind=together, roots=1]", {}),
    ]
    with pytest.raises(spack.config.ConfigFormatError, match="is not of type 'boolean'"):
        suite.add(
            name="bad",
            specs=["zlib"],
            kind="together",
            config={"concretizer": {"static_analysis": "yes"}},
        )
