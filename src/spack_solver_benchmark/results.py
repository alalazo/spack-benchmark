# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Result files of ``spack solve-benchmark run`` and ``replay``.

A result file has one JSON record per line. The first record holds the metadata of the run, each
of the following ones a sample, appended as soon as the sample completes.
"""

import json
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

#: Version of the result file format
FORMAT = 4

#: Statuses of a sample
OK, TIMEOUT, INVARIANT_FAILED, ERROR = "ok", "timeout", "invariant-failed", "error"

#: Tools whose versions are recorded in the metadata, with their description
TOOLS = (("clingo", "clingo"), ("python", "Python"))


class ResultsError(Exception):
    pass


def format_name(series: str, params: Dict[str, Any]) -> str:
    """Name of a benchmark, or of a group of benchmarks, made of a series and parameters."""
    return f"{series} [{', '.join(f'{k}={v}' for k, v in params.items())}]" if params else series


def matches(pattern: Optional[str], name: str) -> bool:
    """Whether a benchmark name matches the pattern of ``--filter``; any name matches None."""
    return pattern is None or re.search(pattern, name) is not None


#: Checkouts whose commit, under their key, and state, under ``<key>_dirty``, are recorded in the
#: metadata, with their description
CHECKOUTS = {"spack": "Spack", "builtin": "builtin"}


def checkout_ref(key: str, commit: Optional[str], dirty: bool) -> str:
    """Label of a commit of a checkout in :data:`CHECKOUTS`. The commit is None if it was not a
    git checkout.
    """
    if commit is None:
        return f"{CHECKOUTS[key]} outside a git checkout"
    return f"{CHECKOUTS[key]}@{commit}" + (" with uncommitted changes" if dirty else "")


def recorded_state(key: str, record: Dict[str, Any]) -> Tuple[Optional[str], bool]:
    """Commit and dirty state of a checkout in :data:`CHECKOUTS` recorded in ``record``."""
    return record.get(key), record.get(f"{key}_dirty", False)


def recorded_ref(key: str, record: Dict[str, Any]) -> str:
    """Label of the commit of a checkout in :data:`CHECKOUTS` recorded in ``record``."""
    return checkout_ref(key, *recorded_state(key, record))


def checkout_refs(metadata: Dict[str, Any]) -> str:
    """Labels of the commits of the checkouts recorded in the metadata of a run."""
    return ", ".join(recorded_ref(key, metadata) for key in CHECKOUTS)


def tool_versions(metadata: Dict[str, Any]) -> str:
    """Versions of the tools recorded in the metadata of a run, e.g. ``clingo 5.8.0, Python
    3.14.0``.
    """
    return ", ".join(f"{label} {metadata[key]}" for key, label in TOOLS)


def sample_record(
    *,
    benchmark: str,
    series: str,
    params: Dict[str, Any],
    config: Dict[str, Any],
    seed: int,
    status: str,
    message: Optional[str] = None,
    timers: Sequence[Dict[str, float]] = (),
    statistics: Sequence[Dict[str, int]] = (),
    hashes: Sequence[str] = (),
    profile: Optional[Dict[str, Any]] = None,
    peak_rss: Optional[int] = None,
) -> Dict[str, Any]:
    """A sample record. ``seed`` is the seed of the shuffle of the problem. ``timers`` has the
    duration of each phase of each driver call, and its whole duration under ``"total"``.
    ``statistics`` has the clingo statistics of each driver call. ``hashes`` are the DAG hashes of
    the concrete roots. ``profile`` is the profile of a profiled sample, see
    :func:`spack_solver_benchmark.profiling.to_json`, and None otherwise. ``peak_rss`` is the peak
    resident set size of the worker in bytes, None if the worker did not return.
    """
    return {
        "kind": "sample",
        "benchmark": benchmark,
        "series": series,
        "params": params,
        "config": config,
        "seed": seed,
        "status": status,
        "message": message,
        "timers": list(timers),
        "statistics": list(statistics),
        "hashes": list(hashes),
        "profile": profile,
        "peak_rss": peak_rss,
    }


class ResultWriter:
    """Writes the metadata record on construction, and appends samples one line at a time."""

    def __init__(self, path: str, metadata: Dict[str, Any]) -> None:
        self.file = open(path, "w", encoding="utf-8")
        self.append({"kind": "metadata", "format": FORMAT, **metadata})

    def append(self, record: Dict[str, Any]) -> None:
        # Keys are written in insertion order, e.g. phases in the order the driver times them
        self.file.write(json.dumps(record) + "\n")
        self.file.flush()

    def __enter__(self) -> "ResultWriter":
        return self

    def __exit__(self, *exc) -> None:
        self.file.close()


def read(path: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Return the metadata and the samples of a result file."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = [line for line in f if line.strip()]
    except OSError as e:
        raise ResultsError(f"cannot read {path}: {e}") from e

    try:
        records = [json.loads(line) for line in lines]
    except ValueError:
        records = []
    if not records or not isinstance(records[0], dict) or records[0].get("kind") != "metadata":
        raise ResultsError(f"{path} is not a result file of 'spack solve-benchmark'")
    metadata, samples = records[0], records[1:]
    if metadata.get("format") != FORMAT:
        raise ResultsError(f"{path} has format {metadata.get('format')}, expected {FORMAT}")
    return metadata, samples
