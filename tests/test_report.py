# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
from spack_solver_benchmark.profiling import to_json
from spack_solver_benchmark.report import report
from spack_solver_benchmark.results import OK, TIMEOUT, ResultWriter, sample_record

METADATA = {
    "suite": "compilers",
    "builtin": "aaaa",
    "arch": "linux-ubuntu24.04-alderlake",
    "clingo": "5.8.0",
    "python": "3.14.0",
}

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
        config={},
        seed=0,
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
            benchmark="mfem [compilers=8]",
            series="mfem",
            params={"compilers": 8},
            config={},
            seed=0,
            status=TIMEOUT,
        )
    )
    report(write(tmp_path / "a.json", samples))
    out = capsys.readouterr().out
    assert "clingo 5.8.0, Python 3.14.0. 8 samples, 1 not ok" in out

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


def profiled(total, profile):
    record = sample(2, total)
    record["profile"] = to_json(profile)
    return record


def test_report_profile(tmp_path, capsys):
    """The profiled sample is left out of the phase shares, whose total stays 4 s."""
    samples = [sample(2, 4.0), sample(2, 4.0)]
    samples.append(
        profiled(
            40.0,
            {
                ("main (a.py:1)", "setup (b.py:1)", "rules (b.py:9)"): 3.0,
                ("main (a.py:1)", "setup (b.py:1)"): 1.0,
                ("main (a.py:1)", "solve (c.py:1)"): 4.0,
            },
        )
    )
    path = write(tmp_path / "a.json", samples)
    report(path)
    out = capsys.readouterr().out
    assert "3 samples, 0 not ok, 1 profiled" in out
    assert "| mfem [compilers=2] |         2 |        4.00 |" in out
    assert "8.00 s sampled in 1 profiled samples. Top 20 functions" in out
    assert "| solve (c.py:1) |    50.0 |          50.0 |" in out
    assert "| rules (b.py:9) |    37.5 |          37.5 |" in out
    assert "| setup (b.py:1) |    12.5 |          50.0 |" in out
    assert "| main (a.py:1)" not in out

    report(path, focus="^setup ")
    out = capsys.readouterr().out
    assert "4.00 s sampled in 1 profiled samples, in stacks with a frame matching `^setup `" in out
    assert "| rules (b.py:9) |    75.0 |          75.0 |" in out
    assert "| setup (b.py:1) |    25.0 |         100.0 |" in out
    assert "solve (c.py:1)" not in out
