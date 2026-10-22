# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import pytest

from spack_solver_benchmark.compare import PHASES, compare, labels, series
from spack_solver_benchmark.profiling import to_json
from spack_solver_benchmark.results import OK, TIMEOUT, ResultsError, ResultWriter, sample_record

METADATA = {
    "suite": "radiuss",
    "spack": "ssss",
    "builtin": "aaaa",
    "arch": "linux-ubuntu24.04-alderlake",
    "clingo": "5.8.0",
    "python": "3.14.0",
}


def ok(benchmark, total, hashes, *, series=None, params=None, phases=PHASES):
    timers = {phase: total / len(phases) for phase in phases}
    return sample_record(
        benchmark=benchmark,
        series=series or benchmark,
        params=params or {},
        config={},
        seed=0,
        status=OK,
        timers=[{**timers, "total": total}],
        hashes=hashes,
    )


def write(path, samples, **metadata):
    with ResultWriter(str(path), {**METADATA, **metadata}) as f:
        for s in samples:
            f.append(s)
    return str(path)


@pytest.mark.parametrize(
    "key,value,message",
    [
        ("arch", "linux-ubuntu24.04-zen3", "arch differs"),
        ("suite", "other", "suite differs"),
        ("dump_id", "1", "replayed dump differs: None vs 1"),
        ("compilers", ["gcc@13.3.0/26zpexh"], "list of compilers differs"),
    ],
)
def test_refuses_files_with_different_inputs(tmp_path, key, value, message):
    a = write(tmp_path / "a.json", [ok("mfem", 1.0, ["x"])])
    b = write(tmp_path / "b.json", [ok("mfem", 1.0, ["x"])], **{key: value})
    with pytest.raises(ResultsError, match=message):
        compare(a, b, plot=str(tmp_path / "plot.png"))


def test_refuses_files_that_are_not_results(tmp_path):
    a = write(tmp_path / "a.json", [ok("mfem", 1.0, ["x"])])
    b = tmp_path / "b.csv"
    b.write_text("spec,hash\nmfem,x\n")
    with pytest.raises(ResultsError, match="not a result file"):
        compare(a, str(b), plot=str(tmp_path / "plot.png"))


def test_hash_change_fails(tmp_path, capsys):
    before = [ok("mfem", 1.0, ["x"]), ok("mfem", 1.1, ["x"]), ok("hypre", 1.0, ["y"])]
    after = [ok("mfem", 0.9, ["z"]), ok("mfem", 1.0, ["z"]), ok("hypre", 0.8, ["y"])]
    a, b = write(tmp_path / "a.json", before), write(tmp_path / "b.json", after)
    assert compare(a, b, plot=str(tmp_path / "plot.png")) == 1
    out = capsys.readouterr().out
    assert "* `mfem`: `x` -> `z`" in out
    assert "hypre`:" not in out


def test_unchanged_hashes_pass_and_report_status_changes(tmp_path, capsys):
    before = [ok(name, 1.0, [name]) for name in ("mfem", "hypre", "raja")]
    after = [ok("mfem", 0.5, ["mfem"]), ok("hypre", 0.5, ["hypre"])]
    after.append(
        sample_record(
            benchmark="raja", series="raja", params={}, config={}, seed=0, status=TIMEOUT
        )
    )
    a, b = write(tmp_path / "a.json", before), write(tmp_path / "b.json", after)
    assert compare(a, b, plot=str(tmp_path / "plot.png")) == 0
    out = capsys.readouterr().out
    assert "* `raja`: ok -> timeout" in out
    assert (tmp_path / "plot.png").exists()


def compilers(k, total):
    return ok(f"mfem [compilers={k}]", total, ["x"], series="mfem", params={"compilers": k})


def test_series(tmp_path):
    samples = [compilers(k, float(k)) for k in (1, 2, 4)] + [ok("hypre", 1.0, ["y"])]
    for name, a, b in (("raja", 1, 2), ("raja", 1, 3), ("zfp", 1, 2), ("zfp", 2, 3)):
        params = {"a": a, "b": b}
        samples.append(ok(f"{name} [a={a}, b={b}]", 1.0, ["z"], series=name, params=params))
    assert series(samples) == {
        ("mfem", "compilers"): {
            "mfem [compilers=1]": 1,
            "mfem [compilers=2]": 2,
            "mfem [compilers=4]": 4,
        },
        ("raja", "b"): {"raja [a=1, b=2]": 2, "raja [a=1, b=3]": 3},
    }

    a = write(tmp_path / "a.json", samples)
    b = write(tmp_path / "b.json", [compilers(k, 2.0 * k) for k in (1, 2, 4)])
    assert compare(a, b, plot=str(tmp_path / "plot.png")) == 0
    assert (tmp_path / "plot.png").exists()


def test_series_per_value_of_the_other_parameters():
    samples = []
    for kind in ("together", "when_possible"):
        for k in (4, 8):
            params = {"kind": kind, "roots": k}
            samples.append(
                ok(f"env [kind={kind}, roots={k}]", 1.0, ["e"], series="env", params=params)
            )
    assert series(samples) == {
        ("env [kind=together]", "roots"): {
            "env [kind=together, roots=4]": 4,
            "env [kind=together, roots=8]": 8,
        },
        ("env [kind=when_possible]", "roots"): {
            "env [kind=when_possible, roots=4]": 4,
            "env [kind=when_possible, roots=8]": 8,
        },
    }


def test_profiled_samples_are_left_out_of_the_performance_comparison(tmp_path, capsys):
    """With the profiled sample, the median setup time of mfem before would be 12.62 s."""
    before = [ok(name, 1.0, [name]) for name in ("mfem", "hypre", "raja")]
    profiled = ok("mfem", 100.0, ["mfem"])
    profiled["profile"] = to_json({("main (a.py:1)",): 100.0})
    before.append(profiled)
    after = [ok(name, 0.5, [name]) for name in ("mfem", "hypre", "raja")]
    a, b = write(tmp_path / "a.json", before), write(tmp_path / "b.json", after)
    assert compare(a, b, plot=str(tmp_path / "plot.png")) == 0
    out = capsys.readouterr().out
    assert "| mfem        |            0.25 |           0.12 |     0.5 |              -50 |" in out


def test_prints_versions_and_warns_when_tools_differ(tmp_path, capsys):
    samples = [ok("mfem", 1.0, ["x"]), ok("hypre", 1.0, ["y"])]
    a = write(tmp_path / "a.json", samples)
    b = write(tmp_path / "b.json", samples, clingo="5.7.1")
    with pytest.warns(UserWarning, match="clingo version differs: 5.8.0 vs 5.7.1"):
        compare(a, b, plot=str(tmp_path / "plot.png"))
    out = capsys.readouterr().out
    assert f"* `{a}`: Spack@ssss, builtin@aaaa, clingo 5.8.0, Python 3.14.0" in out
    assert f"* `{b}`: Spack@ssss, builtin@aaaa, clingo 5.7.1, Python 3.14.0" in out


def test_labels_keep_only_the_parameters_that_vary():
    radiuss = {"kind": "together", "roots": 1}
    samples = [
        ok(f"{name} [kind=together, roots=1]", 1.0, [name], series=name, params=radiuss)
        for name in ("mfem", "hypre")
    ]
    assert labels(samples) == {
        "mfem [kind=together, roots=1]": "mfem",
        "hypre [kind=together, roots=1]": "hypre",
    }

    params = {"kind": "together", "roots": 1, "compilers": 2}
    samples.append(
        ok("mfem [kind=together, roots=1, compilers=2]", 1.0, ["m"], series="mfem", params=params)
    )
    assert labels(samples) == {
        "mfem [kind=together, roots=1]": "mfem",
        "hypre [kind=together, roots=1]": "hypre",
        "mfem [kind=together, roots=1, compilers=2]": "mfem [compilers=2]",
    }


REPLAYED = ("load", "ground", "solve")


def test_replays_are_compared_on_the_phases_they_time(tmp_path, capsys):
    before = [ok(name, 1.0, [], phases=REPLAYED) for name in ("mfem", "hypre", "raja")]
    after = [ok(name, 0.5, [], phases=REPLAYED) for name in ("mfem", "hypre", "raja")]
    a = write(tmp_path / "a.json", before, dump_id="1")
    b = write(tmp_path / "b.json", after, dump_id="1")
    assert compare(a, b, plot=str(tmp_path / "plot.png")) == 0
    out = capsys.readouterr().out
    assert "**load**:" in out and "**solve**:" in out
    assert "**setup**" not in out
    assert "## Hash changes and ties\n\nNot recorded in either file." in out
    assert (tmp_path / "plot.png").exists()


def test_refuses_files_that_timed_other_phases(tmp_path):
    a = write(tmp_path / "a.json", [ok("mfem", 1.0, [])])
    b = write(tmp_path / "b.json", [ok("mfem", 1.0, [], phases=REPLAYED)])
    message = "timed phases differ: setup, load, ground, solve vs load, ground, solve"
    with pytest.raises(ResultsError, match=message):
        compare(a, b, plot=str(tmp_path / "plot.png"))


def test_pinned_spack_compares_other_recipes_and_lists_hash_changes(tmp_path, capsys):
    before = [ok("mfem", 1.0, ["x"]), ok("hypre", 1.0, ["y"])]
    after = [ok("mfem", 1.0, ["z"]), ok("hypre", 1.0, ["y"])]
    a = write(tmp_path / "a.json", before)
    b = write(tmp_path / "b.json", after, builtin="bbbb", builtin_dirty=True)
    assert compare(a, b, plot=str(tmp_path / "plot.png"), pinned="spack") == 0
    out = capsys.readouterr().out
    assert f"* `{b}`: Spack@ssss, builtin@bbbb with uncommitted changes" in out
    assert "* `mfem`: `x` -> `z`" in out


@pytest.mark.parametrize(
    "pinned,metadata,message",
    [
        ("builtin", {"builtin": "bbbb"}, "builtin commit differs: aaaa vs bbbb"),
        (
            "builtin",
            {"builtin_dirty": True},
            "b.json was run on a builtin checkout with uncommitted",
        ),
        ("spack", {"spack": "tttt"}, "Spack commit differs: ssss vs tttt"),
        ("spack", {"spack_dirty": True}, "b.json was run on a Spack checkout with uncommitted"),
        ("spack", {"spack": None}, "b.json records no Spack commit"),
    ],
)
def test_refuses_files_run_on_another_pinned_checkout(tmp_path, pinned, metadata, message):
    a = write(tmp_path / "a.json", [ok("mfem", 1.0, ["x"])])
    b = write(tmp_path / "b.json", [ok("mfem", 1.0, ["x"])], **metadata)
    with pytest.raises(ResultsError, match=message):
        compare(a, b, plot=str(tmp_path / "plot.png"), pinned=pinned)
