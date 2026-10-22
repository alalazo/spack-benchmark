# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Comparison of two result files of ``spack solve-benchmark``."""

import warnings
from typing import Any, Dict, List, Set, Tuple

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

from .results import (
    CHECKOUTS,
    OK,
    TOOLS,
    ResultsError,
    checkout_refs,
    format_name,
    read,
    recorded_state,
    tool_versions,
)

#: Phases that ``compare`` tests and plots, among those the samples time
PHASES = ("setup", "load", "ground", "solve")
ALPHA = 0.05

#: Metadata that must be equal for two result files to be comparable, with its description. Runs
#: have no dump id.
COMPARABLE = (
    ("suite", "suite"),
    ("arch", "arch"),
    ("compilers", "list of compilers"),
    ("dump_id", "replayed dump"),
)

Samples = List[Dict[str, Any]]


def check_comparable(before: Dict[str, Any], after: Dict[str, Any], *, pinned: str) -> None:
    """Raise if the two result files did not solve the same problems, or differ in the commit of
    ``pinned``.
    """
    for key, description in (*COMPARABLE, (pinned, f"{CHECKOUTS[pinned]} commit")):
        if before.get(key) != after.get(key):
            raise ResultsError(f"{description} differs: {before.get(key)} vs {after.get(key)}")


def sample_sums(samples: Samples, field: str, columns: List[str]) -> pd.DataFrame:
    """One row per ok sample that was not profiled, with each column of ``field`` summed over the
    driver calls of the sample. A column missing from a driver call counts as 0.
    """
    rows = [
        {
            "benchmark": s["benchmark"],
            **{c: sum(call.get(c, 0) for call in s[field]) for c in columns},
        }
        for s in samples
        if s["status"] == OK and s["profile"] is None
    ]
    return pd.DataFrame(rows, columns=["benchmark", *columns])


def keys(samples: Samples, field: str) -> List[str]:
    """Keys of ``field`` in any driver call of the samples, in the order they were recorded."""
    return list(dict.fromkeys(k for s in samples for call in s[field] for k in call))


def phases(samples: Samples) -> List[str]:
    """Phases in :data:`PHASES` timed in the samples."""
    timed = keys(samples, "timers")
    return [p for p in PHASES if p in timed]


def series(samples: Samples) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Benchmarks to plot against a numeric parameter, keyed by title and parameter name, with
    the parameter value of each benchmark. Benchmarks of a series that differ only in that
    parameter share a title, made of the series and the other parameters that vary in it.
    """
    members: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for s in samples:
        members.setdefault(s["series"], {})[s["benchmark"]] = s["params"]
    result: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for name, params in members.items():
        names = set().union(*params.values())
        varying = sorted(k for k in names if len({repr(p.get(k)) for p in params.values()}) > 1)
        for x in varying:
            if not all(is_number(p.get(x)) for p in params.values()):
                continue
            others = [k for k in varying if k != x]
            lines: Dict[str, Dict[str, Any]] = {}
            for benchmark, p in params.items():
                title = format_name(name, {k: p.get(k) for k in others})
                lines.setdefault(title, {})[benchmark] = p[x]
            result.update(
                ((title, x), values) for title, values in lines.items() if len(values) > 1
            )
    return result


def labels(samples: Samples) -> Dict[str, str]:
    """Short name of each benchmark, made of its series and the parameters that do not have the
    same value in every benchmark.
    """
    params = {s["benchmark"]: (s["series"], s["params"]) for s in samples}
    names = set().union(*(p for _, p in params.values()))
    varying = [k for k in names if len({repr(p.get(k)) for _, p in params.values()}) > 1]
    return {
        benchmark: format_name(name, {k: v for k, v in p.items() if k in varying})
        for benchmark, (name, p) in params.items()
    }


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _statuses(samples: Samples) -> Dict[str, Set[str]]:
    result: Dict[str, Set[str]] = {}
    for s in samples:
        result.setdefault(s["benchmark"], set()).add(s["status"])
    return result


def _solutions(samples: Samples) -> Dict[str, Set[Tuple[str, ...]]]:
    result: Dict[str, Set[Tuple[str, ...]]] = {}
    for s in samples:
        if s["status"] == OK:
            result.setdefault(s["benchmark"], set()).add(tuple(s["hashes"]))
    return result


def status_changes(before: Samples, after: Samples) -> List[str]:
    """Benchmarks whose set of sample statuses differs between the two files."""
    b, a = _statuses(before), _statuses(after)
    return [
        f"`{name}`: {', '.join(sorted(b.get(name, {'missing'})))} -> "
        f"{', '.join(sorted(a.get(name, {'missing'})))}"
        for name in sorted(b.keys() | a.keys())
        if b.get(name) != a.get(name)
    ]


def ties(samples: Samples) -> Dict[str, int]:
    """Benchmarks with more than one solution among their ok samples, and how many they have."""
    return {
        name: len(hashes)
        for name, hashes in sorted(_solutions(samples).items())
        if len(hashes) > 1
    }


def hash_changes(before: Samples, after: Samples) -> List[str]:
    """Benchmarks whose ok samples share no solution between the two files."""
    b, a = _solutions(before), _solutions(after)
    return [
        f"`{name}`: {_hashes_str(b[name])} -> {_hashes_str(a[name])}"
        for name in sorted(b.keys() & a.keys())
        if b[name].isdisjoint(a[name])
    ]


def _hashes_str(solutions: Set[Tuple[str, ...]]) -> str:
    return ", ".join(sorted(" ".join(f"`{h[:7]}`" for h in hashes) for hashes in solutions))


def compare(
    before_path: str,
    after_path: str,
    *,
    plot: str,
    share_y: bool = True,
    pinned: str = "builtin",
) -> int:
    """Print a markdown report comparing two result files, and write a plot. Both files must be
    run on the same commit of the checkout ``pinned``, a key of :data:`CHECKOUTS`, with no
    uncommitted changes.

    Returns 1 if a benchmark changed solution with the builtin checkout pinned, 0 otherwise.
    """
    before_meta, before_samples = read(before_path)
    after_meta, after_samples = read(after_path)
    files = ((before_path, before_meta), (after_path, after_meta))
    checkout = CHECKOUTS[pinned]
    for path, metadata in files:
        commit, dirty = recorded_state(pinned, metadata)
        if commit is None:
            raise ResultsError(f"{path} records no {checkout} commit")
        if dirty:
            raise ResultsError(f"{path} was run on a {checkout} checkout with uncommitted changes")
    check_comparable(before_meta, after_meta, pinned=pinned)
    before_phases, after_phases = phases(before_samples), phases(after_samples)
    if before_phases and after_phases and before_phases != after_phases:
        raise ResultsError(
            f"timed phases differ: {', '.join(before_phases)} vs {', '.join(after_phases)}"
        )

    print("## Versions\n")
    _print_items([f"`{p}`: {checkout_refs(m)}, {tool_versions(m)}" for p, m in files])
    for key, label in TOOLS:
        if before_meta[key] != after_meta[key]:
            warnings.warn(f"{label} version differs: {before_meta[key]} vs {after_meta[key]}")

    print("## Status changes\n")
    _print_items(status_changes(before_samples, after_samples))

    fail_on_hashes = pinned == "builtin"
    changed = hash_changes(before_samples, after_samples)
    if any(s["hashes"] for s in before_samples) or any(s["hashes"] for s in after_samples):
        print("## Hash changes\n")
        if not fail_on_hashes:
            print("Hash changes do not fail the comparison.\n")
        _print_items(changed)
        print("## Ties between optimal solutions\n")
        _print_items(
            [f"`{name}` in `{before_path}`" for name in ties(before_samples)]
            + [f"`{name}` in `{after_path}`" for name in ties(after_samples)]
        )
    else:
        print("## Hash changes and ties\n\nNot recorded in either file.\n")

    columns = [*(before_phases or after_phases), "total"]
    before_df = sample_sums(before_samples, "timers", columns)
    after_df = sample_sums(after_samples, "timers", columns)
    common = sorted(set(before_df["benchmark"]) & set(after_df["benchmark"]))
    print("## Performance comparison\n")
    if common:
        before_df = before_df[before_df["benchmark"].isin(common)]
        after_df = after_df[after_df["benchmark"].isin(common)]
        medians = (_medians(before_df), _medians(after_df))
        significant = _performance(*medians)
        print(f"\n<!-- generating plot: {plot} -->")
        _plot(
            before_df,
            after_df,
            medians,
            significant,
            series(before_samples + after_samples),
            labels(before_samples + after_samples),
            plot=plot,
            share_y=share_y,
        )
    else:
        print("No benchmark has ok samples in both files.")
    return 1 if changed and fail_on_hashes else 0


def _print_items(items: List[str]) -> None:
    for item in items:
        print(f"* {item}")
    if not items:
        print("None.")
    print()


def _medians(df: pd.DataFrame) -> pd.DataFrame:
    return df.groupby("benchmark").median()


def _performance(before: pd.DataFrame, after: pd.DataFrame) -> Dict[str, Tuple[str, float]]:
    """Print a statistical test on the median timings of each benchmark, and return the
    significant changes.
    """
    significant: Dict[str, Tuple[str, float]] = {}

    for field in before.columns:
        comparison = pd.DataFrame({"median_before": before[field], "median_after": after[field]})
        comparison["ratio"] = comparison["median_after"] / comparison["median_before"]
        comparison["change_percent"] = (comparison["ratio"] - 1) * 100

        # Null hypothesis: the median of the log of ratios is 0, i.e. no change
        log_ratios = np.log(comparison["ratio"].to_numpy())
        test_improvement = wilcoxon(log_ratios, alternative="less")
        test_regression = wilcoxon(log_ratios, alternative="greater")

        if test_improvement.pvalue < ALPHA:
            result = "improvement"
            significant[field] = (result, test_improvement.pvalue)
        elif test_regression.pvalue < ALPHA:
            result = "regression"
            significant[field] = (result, test_regression.pvalue)
        else:
            result = "not significant"

        print(
            f"**{field}**: {result} (p_improvement = {test_improvement.pvalue:.4f}, "
            f"p_regression = {test_regression.pvalue:.4f})"
        )
        print(comparison.round(2).to_markdown())
        print()

    print("## Summary\n" f"Statistically significant ({len(significant)} fields):")
    for field, (result, p_value) in significant.items():
        print(f"* {field}: {result} (p = {p_value:.4f})")
    return significant


def _plot(
    before_df: pd.DataFrame,
    after_df: pd.DataFrame,
    medians: Tuple[pd.DataFrame, pd.DataFrame],
    significant: Dict[str, Tuple[str, float]],
    all_series: Dict[Tuple[str, str], Dict[str, Any]],
    names: Dict[str, str],
    *,
    plot: str,
    share_y: bool,
) -> None:
    fig = plt.figure(figsize=(20, 15 if all_series else 10), layout="constrained")
    if all_series:
        bars_fig, series_fig = fig.subfigures(2, 1, height_ratios=[2, 1])
        _plot_series(medians, all_series, series_fig)
    else:
        bars_fig = fig
    _plot_bars(before_df, after_df, significant, names, bars_fig, share_y=share_y)
    fig.savefig(plot)


def _plot_bars(
    before_df: pd.DataFrame,
    after_df: pd.DataFrame,
    significant: Dict[str, Tuple[str, float]],
    names: Dict[str, str],
    fig,
    *,
    share_y: bool,
) -> None:
    """The total on top, and below it each phase but load."""
    columns = [c for c in before_df.columns if c != "benchmark"]
    combined = pd.concat([before_df.assign(source=0), after_df.assign(source=1)])
    combined["benchmark"] = combined["benchmark"].map(names)
    df = combined.groupby(["benchmark", "source"])[columns].describe()

    below = [c for c in columns if c not in ("load", "total")]
    grid = fig.add_gridspec(2, 1)
    axes = {"total": fig.add_subplot(grid[0])}
    row = grid[1].subgridspec(1, len(below)).subplots(sharey=share_y, squeeze=False)[0]
    axes.update(zip(below, row))

    for col, ax in axes.items():
        col_stats = df.xs(col, level=0, axis=1)
        medians = col_stats["50%"].unstack(level="source")
        mins = col_stats["min"].unstack(level="source")
        maxs = col_stats["max"].unstack(level="source")
        error_bars = np.stack(((medians - mins).T, (maxs - medians).T), axis=1)
        details = significant.get(col, None)
        if details is not None:
            title = f"**{col.capitalize()} ({details[0]})**"
        else:
            title = f"{col.capitalize()} (not significant)"

        medians.plot(
            ax=ax,
            kind="bar",
            width=0.9,
            title=title,
            yerr=error_bars,
            capsize=3 if col == "total" else 1,
            error_kw={"capthick": 1, "elinewidth": 0.5},
            alpha=0.7,
        )

        ax.set(xlabel=None, ylabel="Time [s]")
        ax.legend(["before", "after"])
        ax.grid(True, axis="y")
        plt.setp(ax.get_xticklabels(), rotation=90)


def _plot_series(
    medians: Tuple[pd.DataFrame, pd.DataFrame],
    all_series: Dict[Tuple[str, str], Dict[str, Any]],
    fig,
) -> None:
    """One panel per series, with the median time of each phase against the parameter."""
    axes = fig.subplots(1, len(all_series), squeeze=False)[0]
    for ax, ((name, param), values) in zip(axes, sorted(all_series.items())):
        for median, style, legend in zip(medians, ("-", "--"), (True, False)):
            points = sorted((values[b], b) for b in median.index if b in values)
            x = [value for value, _ in points]
            for i, col in enumerate(median.columns):
                y = [median.loc[b, col] for _, b in points]
                label = col if legend else None
                ax.plot(x, y, style, color=f"C{i}", marker="o", label=label)
        ax.set(title=f"{name} (solid: before, dashed: after)", xlabel=param, ylabel="Time [s]")
        ax.grid(True)
        ax.legend(fontsize="small")
