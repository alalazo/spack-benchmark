# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Report on one result file of ``spack solve-benchmark run``: phase shares, growth per series,
clingo statistics and ties.
"""

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from tabulate import tabulate

from .compare import Samples, is_number, sample_sums, series, ties
from .results import OK, builtin_ref, read


def report(path: str, *, filter: Optional[str] = None) -> None:
    """Print a markdown report on a result file. ``filter`` selects benchmarks by name."""
    metadata, samples = read(path)
    if filter:
        samples = [s for s in samples if re.search(filter, s["benchmark"])]
    # Tables list benchmarks by series, then by parameter values
    samples.sort(key=_benchmark_order)
    measured = [s for s in samples if s["status"] == OK]
    phases = [k for k in _keys(measured, "timers") if k != "total"]
    timings = sample_sums(measured, "timers", [*phases, "total"])
    timings["other"] = timings["total"] - timings[phases].sum(axis=1)
    groups = timings.groupby("benchmark", sort=False)
    medians, counts = groups.median(), groups.size()

    print(f"# Report on {path}\n")
    ref = builtin_ref(metadata.get("builtin"), metadata.get("builtin_dirty"))
    print(
        f"Suite `{metadata.get('suite')}`, {ref}, {metadata.get('arch')}, "
        f"Spack {metadata.get('spack')}. {len(samples)} samples, "
        f"{len(samples) - len(measured)} not ok.\n"
    )

    print("## Phase shares (median)\n")
    _print_table(*_phase_shares(medians, counts, phases))

    print("## Growth per series\n")
    print("Exponent x of a least squares fit of the median time to k^x, k being the parameter.\n")
    _print_table(*_growth(series(samples), medians, phases), labels=2)

    print("## Clingo statistics (median, summed over the solves of a sample)\n")
    _print_table(*_statistics(measured))

    print("## Ties between optimal solutions\n")
    _print_table(*_ties(ties(measured), counts))


def _print_table(headers: Sequence[str], rows: List[List[Any]], *, labels: int = 1) -> None:
    """Print rows as they are formatted, the first ``labels`` columns aligned left and the others
    right.
    """
    if rows:
        align = ["left"] * labels + ["right"] * (len(headers) - labels)
        print(tabulate(rows, headers, tablefmt="pipe", colalign=align, disable_numparse=True))
    else:
        print("None.")
    print()


def _benchmark_order(sample: Dict[str, Any]) -> tuple:
    """Sort key of a sample: its series, then its parameter values, numbers before strings."""
    values = [
        (key, (0, value) if is_number(value) else (1, str(value)))
        for key, value in sample["params"].items()
    ]
    return sample["series"], values


def _keys(samples: Samples, field: str) -> List[str]:
    """Keys of ``field`` in any driver call of the samples, in the order they were recorded."""
    return list(dict.fromkeys(k for s in samples for call in s[field] for k in call))


def _phase_shares(medians: pd.DataFrame, counts: pd.Series, phases: List[str]):
    rows = []
    for name, median in medians.iterrows():
        shares = [f"{100 * median[c] / median['total']:.0f}%" for c in [*phases, "other"]]
        rows.append([name, counts[name], f"{median['total']:.2f}", *shares])
    return ["benchmark", "samples", "total [s]", *phases, "other"], rows


def _exponent(points: List[tuple]) -> str:
    """Slope of a linear fit in log-log scale of the points with positive coordinates."""
    positive = [(x, y) for x, y in points if x > 0 and y > 0]
    if len({x for x, _ in positive}) < 2:
        return "-"
    x, y = np.log(positive).T
    return f"{np.polyfit(x, y, 1)[0]:.2f}"


def _growth(
    all_series: Dict[Tuple[str, str], Dict[str, Any]], medians: pd.DataFrame, phases: List[str]
):
    columns = ["total", *phases]
    rows = []
    for (title, param), values in sorted(all_series.items()):
        members = [b for b in values if b in medians.index]
        exponents = [_exponent([(values[b], medians.at[b, c]) for b in members]) for c in columns]
        rows.append([title, param, len(members), *exponents])
    return ["series", "parameter", "points", *columns], rows


def _statistics(samples: Samples):
    columns = _keys(samples, "statistics")
    medians = sample_sums(samples, "statistics", columns).groupby("benchmark", sort=False).median()
    rows = [[name, *(int(v) for v in row)] for name, row in medians.iterrows()]
    return ["benchmark", *columns], rows


def _ties(solutions: Dict[str, int], counts: pd.Series):
    rows = [[name, solutions[name], count] for name, count in counts.items() if name in solutions]
    return ["benchmark", "solutions", "ok samples"], rows
