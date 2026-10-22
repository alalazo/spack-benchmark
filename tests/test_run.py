# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""End-to-end tests of ``spack solve-benchmark run``, ``replay`` and ``regenerate``, reading
recipes from the builtin repository of the Spack running the tests.
"""

import pathlib
import shutil

import pytest

import spack
import spack.environment
import spack.main
import spack.repo
import spack.util.git

import spack_solver_benchmark.suite
from spack_solver_benchmark.compare import PHASES
from spack_solver_benchmark.profiling import from_json
from spack_solver_benchmark.results import read
from spack_solver_benchmark.worker import STATISTICS

SUITE_PY = """
from spack_solver_benchmark.suite import Suite, satisfies
SUITE = Suite(description="statuses", platforms=["linux"])
SUITE.add(
    name="ok",
    specs=["libpng"],
    kind="together",
    invariants=[satisfies("libpng %c=gcc@14.4.0")],
)
SUITE.add(name="timeout", specs=["zlib-ng"], kind="together", timeout=0.1)
SUITE.add(
    name="wrong", specs=["zlib-ng"], kind="together", invariants=[satisfies("zlib-ng@:0.1")]
)
SUITE.add(name="unsat", specs=["zlib-ng@99999"], kind="together")
SUITE.add(
    name="first",
    specs=["libpng"],
    kind="together",
    compilers=1,
    invariants=[satisfies("libpng %c=gcc@13.5.0")],
)
"""

solve_benchmark = spack.main.SpackCommand("solve-benchmark")


@pytest.fixture
def statuses_suite(tmp_path, monkeypatch):
    """A suite with one benchmark per sample status, using the config of radiuss."""
    radiuss = spack_solver_benchmark.suite.find_suite("radiuss")
    suites = tmp_path / "suites"
    shutil.copytree(radiuss.path, suites / "statuses", ignore=shutil.ignore_patterns("*.py"))
    (suites / "statuses" / "suite.py").write_text(SUITE_PY)
    monkeypatch.setattr(spack_solver_benchmark.suite, "SUITES_DIR", str(suites))
    return "statuses"


def test_run_records_each_status(statuses_suite, tmp_path):
    output = str(tmp_path / "a.json")
    out = solve_benchmark("run", statuses_suite, "-n", "2", "-o", output, fail_on_error=False)
    assert solve_benchmark.returncode == 1
    assert "3 samples not ok" in out
    assert "wrong [kind=together, roots=1] (seed " in out
    assert "): zlib-ng does not satisfy 'zlib-ng@:0.1'" in out

    metadata, samples = read(output)
    assert metadata["suite"] == "statuses"
    assert metadata["scopes"] == [
        "_builtin",
        "defaults:base",
        "defaults:linux",
        "defaults",
        "suite",
        "run",
    ]
    builtin_repo = spack.repo.PATH.get_repo("builtin").root
    git = spack.util.git.git(required=True)
    assert metadata["builtin_repo"] == builtin_repo
    assert metadata["builtin"] == git("-C", builtin_repo, "rev-parse", "HEAD", output=str).strip()
    assert metadata["spack"] == spack.get_spack_commit()
    assert [c.split("/")[0] for c in metadata["compilers"]] == ["gcc@13.5.0", "gcc@14.4.0"]

    by_name = {s["benchmark"]: s for s in samples}
    assert {name: s["status"] for name, s in by_name.items()} == {
        "ok [kind=together, roots=1]": "ok",
        "timeout [kind=together, roots=1]": "timeout",
        "wrong [kind=together, roots=1]": "invariant-failed",
        "unsat [kind=together, roots=1]": "error",
        "first [kind=together, roots=1, compilers=1]": "ok",
    }
    wrong = by_name["wrong [kind=together, roots=1]"]
    assert wrong["message"] == "zlib-ng does not satisfy 'zlib-ng@:0.1'"
    first = by_name["first [kind=together, roots=1, compilers=1]"]
    assert first["series"] == "first"
    assert first["params"] == {"kind": "together", "roots": 1, "compilers": 1}
    ok = by_name["ok [kind=together, roots=1]"]
    assert len(ok["hashes"]) == 1
    assert ok["timers"][0]["total"] > 0


def test_run_filter(statuses_suite, tmp_path):
    output = str(tmp_path / "a.json")
    solve_benchmark("run", statuses_suite, "--filter", "^ok ", "-r", "2", "-o", output)
    _, samples = read(output)
    assert [s["benchmark"] for s in samples] == ["ok [kind=together, roots=1]"] * 2
    assert len({tuple(s["hashes"]) for s in samples}) == 1
    for s in samples:
        (timer,) = s["timers"]
        assert set(PHASES) < set(timer) - {"total"}
        (stats,) = s["statistics"]
        assert set(stats) == set(STATISTICS) and stats["atoms"] > 0

    out = solve_benchmark("report", output)
    assert "| ok [kind=together, roots=1] |         2 |" in out


def test_run_refuses_unsupported_platform(statuses_suite, tmp_path):
    suite_py = tmp_path / "suites" / statuses_suite / "suite.py"
    suite_py.write_text(SUITE_PY.replace('platforms=["linux"]', 'platforms=["darwin"]'))
    solve_benchmark("run", statuses_suite, "-o", str(tmp_path / "a.json"), fail_on_error=False)
    assert "suite statuses supports darwin, this host is linux" in str(solve_benchmark.error)
    assert not (tmp_path / "a.json").exists()


def test_run_refuses_builtin_that_is_not_a_checkout(statuses_suite, tmp_path):
    output = tmp_path / "a.json"
    solve_benchmark(
        "run", statuses_suite, "--builtin", str(tmp_path), "-o", str(output), fail_on_error=False
    )
    assert f"{tmp_path} is not a git checkout of spack-packages" in str(solve_benchmark.error)
    assert not output.exists()


def test_run_refuses_more_compilers_than_the_lockfile_has(statuses_suite, tmp_path):
    suite_py = tmp_path / "suites" / statuses_suite / "suite.py"
    suite_py.write_text(
        SUITE_PY + 'SUITE.add(name="many", specs=["zlib-ng"], kind="together", compilers=3)\n'
    )
    output = tmp_path / "a.json"
    solve_benchmark("run", statuses_suite, "-o", str(output), fail_on_error=False)
    message = (
        "benchmark 'many [kind=together, roots=1, compilers=3]' takes 3 compilers, the lockfile "
        "of statuses has 2"
    )
    assert message in str(solve_benchmark.error)
    assert not output.exists()


def test_run_offers_the_first_k_reusable_specs_of_the_reuse_lockfile(statuses_suite, tmp_path):
    """The compiler environment of radiuss is used as reuse environment. Two of its 38 specs are
    not reusable in the suite: compiler-wrapper, and the external gcc bootstrapping the compilers,
    which the suite configuration does not declare.
    """
    suite_dir = tmp_path / "suites" / statuses_suite
    shutil.copytree(suite_dir / "compilers", suite_dir / "reuse")
    (suite_dir / "suite.py").write_text(
        SUITE_PY.replace("import Suite,", "import Suite, reused,")
        + 'SUITE.add(name="reused", specs=["zlib-ng"], kind="together", reuse=36,'
        + ' invariants=[reused("zlib-ng")])\n'
    )
    output = str(tmp_path / "a.json")
    solve_benchmark("run", statuses_suite, "--filter", "reused", "-o", output)
    metadata, samples = read(output)
    assert metadata["reuse_set"] == 36
    assert [(s["benchmark"], s["status"]) for s in samples] == [
        ("reused [kind=together, roots=1, reuse=36]", "ok")
    ]


def test_run_refuses_more_specs_than_the_reuse_lockfile_has(statuses_suite, tmp_path):
    suite_dir = tmp_path / "suites" / statuses_suite
    (suite_dir / "suite.py").write_text(
        SUITE_PY + 'SUITE.add(name="many", specs=["zlib-ng"], kind="together", reuse=37)\n'
    )
    output = tmp_path / "a.json"
    solve_benchmark("run", statuses_suite, "-o", str(output), fail_on_error=False)
    message = (
        "benchmark 'many [kind=together, roots=1, reuse=37]' takes specs for reuse, statuses has "
        "no reuse lockfile"
    )
    assert message in str(solve_benchmark.error)

    shutil.copytree(suite_dir / "compilers", suite_dir / "reuse")
    solve_benchmark("run", statuses_suite, "-o", str(output), fail_on_error=False)
    message = (
        "benchmark 'many [kind=together, roots=1, reuse=37]' takes 37 specs for reuse, the reuse "
        "lockfile of statuses has 36 reusable specs"
    )
    assert message in str(solve_benchmark.error)
    assert not output.exists()


REUSE_YAML = """
spack:
  specs: [libpng, lz4]
  view: false
  concretizer:
    unify: false
"""


def test_regenerate_writes_the_lockfiles_of_the_suite(statuses_suite, tmp_path):
    """The two roots are solved in parallel by workers that would detect the compilers of the
    host, and prefer them to the compilers in the lockfile.
    """
    suite_dir = tmp_path / "suites" / statuses_suite
    (suite_dir / "reuse").mkdir()
    (suite_dir / "reuse" / "spack.yaml").write_text(REUSE_YAML)
    out = solve_benchmark("regenerate", statuses_suite)
    assert "wrote compilers/spack.lock, 2 roots" in out
    assert "wrote reuse/spack.lock, 2 roots" in out

    compilers = spack.environment.Environment(str(suite_dir / "compilers")).concrete_roots()
    assert [c.format("{name}@{version.up_to_2}") for c in compilers] == ["gcc@13.5", "gcc@14.4"]
    for root in spack.environment.Environment(str(suite_dir / "reuse")).concrete_roots():
        assert root["c"].dag_hash() == compilers[1].dag_hash()


def test_regenerate_writes_no_lockfile_if_one_fails(statuses_suite, tmp_path):
    suite_dir = tmp_path / "suites" / statuses_suite
    (suite_dir / "compilers" / "spack.lock").unlink()
    # A cheaper compiler environment, since only the reuse environment has to fail
    manifest = suite_dir / "compilers" / "spack.yaml"
    manifest.write_text(
        manifest.read_text().replace("  - gcc@13.5\n  - gcc@14\n", "  - zlib-ng\n")
    )
    (suite_dir / "reuse").mkdir()
    (suite_dir / "reuse" / "spack.yaml").write_text(REUSE_YAML.replace("lz4", "no-such-package"))
    solve_benchmark("regenerate", statuses_suite, fail_on_error=False)
    assert "no-such-package" in str(solve_benchmark.error)
    assert not (suite_dir / "compilers" / "spack.lock").exists()
    assert not (suite_dir / "reuse" / "spack.lock").exists()


KINDS_PY = """
from spack_solver_benchmark.suite import Suite
SUITE = Suite(description="kinds", platforms=["linux"])
SUITE.add(name="together", specs=["lz4", "zlib-ng"], kind="together")
SUITE.add(name="separately", specs=["lz4", "zlib-ng"], kind="separately")
SUITE.add(name="when_possible", specs=["lz4@1.10", "lz4@1.9.4"], kind="when_possible")
"""


def test_run_records_one_timer_per_solve_of_each_kind(statuses_suite, tmp_path):
    """The two versions of lz4 cannot be unified, so when_possible solves them in two rounds."""
    (tmp_path / "suites" / statuses_suite / "suite.py").write_text(KINDS_PY)
    output = str(tmp_path / "a.json")
    solve_benchmark("run", statuses_suite, "-n", "3", "-o", output)
    _, samples = read(output)
    assert {s["series"]: (len(s["timers"]), len(s["hashes"])) for s in samples} == {
        "together": (1, 2),
        "separately": (2, 2),
        "when_possible": (2, 2),
    }


def test_run_profile_matches_the_timers(statuses_suite, tmp_path):
    """The profile has the time of setup within a few points of the share the timer gives it."""
    output = str(tmp_path / "a.json")
    solve_benchmark("run", statuses_suite, "--filter", "^ok ", "--profile", "-o", output)
    metadata, samples = read(output)
    assert metadata["profile"] is True
    assert [s["profile"] is None for s in samples].count(True) == 1
    (sample,) = [s for s in samples if s["profile"] is not None]
    assert sample["status"] == "ok"

    profile = from_json(sample["profile"])
    setup = sum(
        seconds
        for stack, seconds in profile.items()
        if any(frame.startswith("setup (spack/solver/asp.py:") for frame in stack)
    )
    (timer,) = sample["timers"]
    assert abs(setup / sum(profile.values()) - timer["setup"] / timer["total"]) < 0.05

    out = solve_benchmark("report", output)
    assert "| ok [kind=together, roots=1] |         1 |" in out
    assert "| _run_clingo (spack/solver/asp.py:" in out


def test_run_records_the_seed_of_a_sample_and_reruns_it(statuses_suite, tmp_path):
    """Rerun with its seed, a sample solves the same problem in the same order, so clingo makes
    the same choices. Another seed gives another order, and other statistics.
    """

    def run(seed, name):
        output = str(tmp_path / f"{name}.json")
        out = solve_benchmark(
            "run", statuses_suite, "--filter", "^ok ", "--seed", str(seed), "-o", output
        )
        metadata, (sample,) = read(output)
        return out, metadata, sample

    out, metadata, first = run(1, "first")
    assert f"clingo {metadata['clingo']}, Python {metadata['python']}" in out
    assert "ok [kind=together, roots=1] (seed 1)" in out
    assert first["seed"] == 1 and first["peak_rss"] > 0

    _, _, again = run(1, "again")
    _, _, other = run(2, "other")
    assert again["statistics"] == first["statistics"]
    assert other["statistics"] != first["statistics"]


CONFIG_PY = """
import spack.platforms
from spack_solver_benchmark.suite import Suite, satisfies
SUITE = Suite(description="config", platforms=["linux"])
TARGET = spack.platforms.host().default
SUITE.add(
    name="zlib-ng",
    specs=["zlib-ng"],
    kind="together",
    params={"version": "2.0.7"},
    config={
        "packages": {"zlib-ng": {"require": "@2.0.7"}},
        "concretizer": {"targets": {"granularity": "microarchitectures"}},
    },
    invariants=[satisfies(f"zlib-ng@2.0.7 target={TARGET}")],
)
"""


def test_run_solves_in_the_config_scope_of_a_benchmark(statuses_suite, tmp_path):
    """The scope of the benchmark requires an old version, and takes precedence over the generic
    target granularity of the suite scope.
    """
    (tmp_path / "suites" / statuses_suite / "suite.py").write_text(CONFIG_PY)
    output = str(tmp_path / "a.json")
    solve_benchmark("run", statuses_suite, "-o", output)
    _, (sample,) = read(output)
    assert (sample["benchmark"], sample["status"]) == (
        "zlib-ng [kind=together, roots=1, version=2.0.7]",
        "ok",
    )
    assert sample["config"]["packages"] == {"zlib-ng": {"require": "@2.0.7"}}


def test_replay_with_the_seed_of_the_dumped_sample_solves_the_same_problems(
    statuses_suite, tmp_path
):
    """Replayed with the seed of the dumped sample, each problem is passed to clingo in the same
    order as in the sample, so clingo makes the same choices. The samples of the run have random
    seeds. when_possible solves the two versions of lz4 in two rounds, so it has two problems.
    """
    (tmp_path / "suites" / statuses_suite / "suite.py").write_text(KINDS_PY)
    problems = str(tmp_path / "problems")
    output = str(tmp_path / "run.json")
    out = solve_benchmark("run", statuses_suite, "-n", "3", "--dump", problems, "-o", output)
    assert f"wrote the problems of 3 benchmarks to {problems}" in out
    run_metadata, samples = read(output)

    replayed = str(tmp_path / "replay.json")
    out = solve_benchmark("replay", problems, "--dumped-seed", "-n", "3", "-o", replayed)
    assert f"dumped by Spack@{run_metadata['spack']}" in out
    metadata, replays = read(replayed)
    assert metadata["replay"]["dump"] == problems
    assert {k: metadata[k] for k in ("suite", "builtin", "arch")} == {
        k: run_metadata[k] for k in ("suite", "builtin", "arch")
    }

    by_name = {s["benchmark"]: s for s in samples}
    for replay in replays:
        sample = by_name[replay["benchmark"]]
        assert (replay["seed"], replay["status"]) == (sample["seed"], "ok")
        assert replay["statistics"] == sample["statistics"]
        for timer in replay["timers"]:
            assert set(timer) == {"load", "ground", "solve", "total"}
    assert {r["series"]: len(r["timers"]) for r in replays} == {
        "together": 1,
        "separately": 2,
        "when_possible": 2,
    }

    out = solve_benchmark("report", replayed)
    assert f"Replay of the dump in {problems}" in out


def test_run_refuses_to_dump_into_a_directory_that_is_not_empty(statuses_suite, tmp_path):
    (tmp_path / "problems").mkdir()
    (tmp_path / "problems" / "dump.json").write_text("")
    output = tmp_path / "a.json"
    solve_benchmark(
        "run",
        statuses_suite,
        "--dump",
        str(tmp_path / "problems"),
        "-o",
        str(output),
        fail_on_error=False,
    )
    assert "problems exists and is not an empty directory" in str(solve_benchmark.error)
    assert not output.exists()


def test_replay_refuses_a_seed_and_the_dumped_seed(tmp_path):
    solve_benchmark(
        "replay",
        str(tmp_path),
        "--seed",
        "1",
        "--dumped-seed",
        "-o",
        str(tmp_path / "a.json"),
        fail_on_error=False,
    )
    assert "--seed and --dumped-seed cannot be used together" in str(solve_benchmark.error)


#: Declares the gcc of the host, read before statuses_suite patches the directory of the suites
EXTERNAL_GCC = pathlib.Path(
    spack_solver_benchmark.suite.find_suite("radiuss-externals").config_dir, "packages.yaml"
).read_text()


def declare_gcc(suite_dir, prefix="/usr"):
    """Declare the gcc of radiuss-externals, with its prefix replaced, in the configuration of a
    suite, in place of its glibc external.
    """
    (suite_dir / "config" / "packages.yaml").write_text(EXTERNAL_GCC.replace("/usr", prefix))


def test_run_takes_the_compilers_declared_in_the_suite_config(statuses_suite, tmp_path):
    """Without a compiler lockfile, the samples solve with the gcc of the host declared in the
    suite configuration.
    """
    suite_dir = tmp_path / "suites" / statuses_suite
    shutil.rmtree(suite_dir / "compilers")
    declare_gcc(suite_dir)
    (suite_dir / "suite.py").write_text(
        SUITE_PY + 'SUITE.add(name="external", specs=["libpng"], kind="together",'
        ' invariants=[satisfies("libpng %c=gcc@13.3.0")])\n'
    )
    output = str(tmp_path / "a.json")
    out = solve_benchmark("run", statuses_suite, "--filter", "^external ", "-o", output)
    metadata, (sample,) = read(output)
    (compiler,) = metadata["compilers"]
    assert compiler.startswith("gcc@13.3.0/")
    assert f"compilers from suite config: {compiler}" in out
    assert "from lockfile" not in out
    assert sample["status"] == "ok"


def test_run_records_the_compilers_of_the_lockfile_first(statuses_suite, tmp_path):
    suite_dir = tmp_path / "suites" / statuses_suite
    declare_gcc(suite_dir)
    (suite_dir / "suite.py").write_text(
        SUITE_PY + 'SUITE.add(name="any", specs=["zlib-ng"], kind="together")\n'
    )
    output = str(tmp_path / "a.json")
    out = solve_benchmark("run", statuses_suite, "--filter", "^any ", "-o", output)
    metadata, _ = read(output)
    assert [c.split("/")[0] for c in metadata["compilers"]] == [
        "gcc@13.5.0",
        "gcc@14.4.0",
        "gcc@13.3.0",
    ]
    assert (
        f"2 compilers from lockfile, compilers from suite config: {metadata['compilers'][2]}"
        in out
    )


def test_run_refuses_a_compiler_in_the_suite_config_that_does_not_run(statuses_suite, tmp_path):
    declare_gcc(tmp_path / "suites" / statuses_suite, prefix=str(tmp_path / "nowhere"))
    output = tmp_path / "a.json"
    solve_benchmark("run", statuses_suite, "-o", str(output), fail_on_error=False)
    error = str(solve_benchmark.error)
    assert "warmup of suite statuses failed" in error
    message = (
        "compilers in the suite configuration do not run on this host, or have no detectable "
        "libc: gcc@13.3.0"
    )
    assert message in error
    assert not output.exists()


def test_regenerate_concretizes_the_reuse_lockfile_with_the_compilers_in_the_suite_config(
    statuses_suite, tmp_path
):
    suite_dir = tmp_path / "suites" / statuses_suite
    shutil.rmtree(suite_dir / "compilers")
    declare_gcc(suite_dir)
    (suite_dir / "reuse").mkdir()
    (suite_dir / "reuse" / "spack.yaml").write_text(REUSE_YAML)
    out = solve_benchmark("regenerate", statuses_suite)
    assert "wrote reuse/spack.lock, 2 roots" in out
    assert "compilers/spack.lock" not in out
    for root in spack.environment.Environment(str(suite_dir / "reuse")).concrete_roots():
        assert root["c"].satisfies("gcc@13.3.0") and root["c"].external
