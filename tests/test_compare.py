# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import pytest

from spack_solver_benchmark.compare import compare
from spack_solver_benchmark.results import OK, TIMEOUT, ResultsError, ResultWriter, sample_record

METADATA = {"suite": "radiuss", "builtin": "aaaa", "arch": "linux-ubuntu24.04-alderlake"}


def ok(benchmark, total, hashes):
    timers = {"setup": total / 4, "load": total / 4, "ground": total / 4, "solve": total / 4}
    return sample_record(
        benchmark=benchmark, status=OK, timers=[{**timers, "total": total}], hashes=hashes
    )


def write(path, samples, **metadata):
    with ResultWriter(str(path), {**METADATA, **metadata}) as f:
        for s in samples:
            f.append(s)
    return str(path)


@pytest.mark.parametrize(
    "key,value,message",
    [
        ("builtin", "bbbb", "builtin ref differs: aaaa vs bbbb"),
        ("arch", "linux-ubuntu24.04-zen3", "arch differs"),
        ("suite", "other", "suite differs"),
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
    after.append(sample_record(benchmark="raja", status=TIMEOUT))
    a, b = write(tmp_path / "a.json", before), write(tmp_path / "b.json", after)
    assert compare(a, b, plot=str(tmp_path / "plot.png")) == 0
    out = capsys.readouterr().out
    assert "* `raja`: ok -> timeout" in out
    assert (tmp_path / "plot.png").exists()


def test_refuses_files_run_on_a_dirty_checkout(tmp_path):
    a = write(tmp_path / "a.json", [ok("mfem", 1.0, ["x"])])
    b = write(tmp_path / "b.json", [ok("mfem", 1.0, ["x"])], builtin_dirty=True)
    with pytest.raises(
        ResultsError, match="b.json was run on a builtin checkout with uncommitted"
    ):
        compare(a, b, plot=str(tmp_path / "plot.png"))
