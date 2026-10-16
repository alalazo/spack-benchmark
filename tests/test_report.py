# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
from spack_solver_benchmark.report import report
from spack_solver_benchmark.results import OK, TIMEOUT, ResultWriter, sample_record

METADATA = {"suite": "compilers", "builtin": "aaaa", "arch": "linux-ubuntu24.04-alderlake"}

STATISTICS = {
    "atoms": 100,
    "rules": 200,
    "bodies": 300,
    "vars": 40,
    "constraints": 50,
    "choices": 6,
    "conflicts": 7,
    "restarts": 0,
}


def sample(k, total, *, hashes=("x",)):
    """A sample of the series mfem, with half of its time in setup and a quarter in ground."""
    timers = {"setup": total / 2, "ground": total / 4, "solve": total / 8, "total": total}
    return sample_record(
        benchmark=f"mfem [compilers={k}]",
        series="mfem",
        params={"compilers": k},
        status=OK,
        timers=[timers],
        statistics=[{name: value * k for name, value in STATISTICS.items()}],
        hashes=hashes,
    )


def write(path, samples):
    with ResultWriter(str(path), METADATA) as f:
        for s in samples:
            f.append(s)
    return str(path)


def test_report(tmp_path, capsys):
    """Time grows as k^2. One more sample with k=2 has another solution, and leaves the median
    unchanged.
    """
    samples = [sample(k, float(k * k)) for k in (16, 2, 4) for _ in range(2)]
    samples.append(sample(2, 40.0, hashes=("y",)))
    samples.append(
        sample_record(
            benchmark="mfem [compilers=8]", series="mfem", params={"compilers": 8}, status=TIMEOUT
        )
    )
    report(write(tmp_path / "a.json", samples))
    out = capsys.readouterr().out
    assert "8 samples, 1 not ok" in out

    assert (
        "| benchmark           |   samples |   total [s] |   setup |   ground |   solve |" in out
    )
    assert (
        "| mfem [compilers=2]  |         3 |        4.00 |     50% |      25% |     12% |" in out
    )
    assert out.index("compilers=2]") < out.index("compilers=4]") < out.index("compilers=16]")

    assert "| series   | parameter   |   points |   total |   setup |   ground |   solve |" in out
    assert "| mfem     | compilers   |        3 |    2.00 |    2.00 |     2.00 |    2.00 |" in out

    assert "| mfem [compilers=4]  |     400 |     800 |" in out
    assert "| mfem [compilers=2] |           2 |            3 |" in out
