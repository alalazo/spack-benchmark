# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Problems written by ``spack solve-benchmark run --dump``, and read by ``replay``.

A dump is a directory with the metadata of the run in ``dump.json``, and one numbered
subdirectory per benchmark. The sample that dumps the problems of a benchmark writes there, for
each of its solves, a gzipped JSON file with the statements of the problem in the order setup
emitted them. Once all its solves are done, it writes ``benchmark.json``: the labels of the
benchmark, the seed and timeout of the sample, and for each solve the problem file and the control
files, relative to the directory of the solver.
"""

import gzip
import json
import os
import uuid
from typing import Any, Dict, List, Optional, Tuple

#: Version of the dump format
FORMAT = 1

METADATA = "dump.json"
BENCHMARK = "benchmark.json"


class DumpError(Exception):
    pass


def make_directory(path: str) -> None:
    """Create the directory of a dump. Raises if it exists and is not empty."""
    if os.path.exists(path) and (not os.path.isdir(path) or os.listdir(path)):
        raise DumpError(f"{path} exists and is not an empty directory")
    os.makedirs(path, exist_ok=True)


def write_metadata(
    path: str, *, spack: Optional[str], spack_dirty: bool, inputs: Dict[str, Any]
) -> None:
    """Write the metadata of a dump: the state of the Spack checkout and the inputs of the
    problems of the run, with a random id that replays of the dump record.
    """
    metadata = {
        "format": FORMAT,
        "id": uuid.uuid4().hex,
        "spack": spack,
        "spack_dirty": spack_dirty,
        "inputs": inputs,
    }
    _write_json(os.path.join(path, METADATA), metadata)


def benchmark_directory(path: str, index: int) -> str:
    """Subdirectory of the dump in ``path`` for the benchmark at ``index`` in the run."""
    return os.path.join(path, f"{index:03d}")


def write_solve(
    directory: str, n: int, statements: List[str], control_files: List[str]
) -> Dict[str, Any]:
    """Write the statements of the ``n``-th solve of a benchmark, and return its entry in
    ``benchmark.json``.
    """
    os.makedirs(directory, exist_ok=True)
    problem = f"solve{n}.json.gz"
    with gzip.open(os.path.join(directory, problem), "wt", encoding="utf-8", compresslevel=6) as f:
        json.dump(statements, f)
    return {"problem": problem, "control_files": control_files}


def write_benchmark(
    directory: str, labels: Dict[str, Any], seed: int, timeout: float, solves: List[Dict[str, Any]]
) -> None:
    record = {"labels": labels, "seed": seed, "timeout": timeout, "solves": solves}
    _write_json(os.path.join(directory, BENCHMARK), record)


def _write_json(path: str, data: Dict[str, Any]) -> None:
    # Written to a temporary file and renamed, so a worker stopped at its timeout leaves no
    # truncated benchmark.json
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def read_statements(path: str) -> List[str]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def read(path: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Return the metadata of a dump, and the record of each dumped benchmark with the path of its
    subdirectory under ``"directory"``.
    """
    try:
        with open(os.path.join(path, METADATA), encoding="utf-8") as f:
            metadata = json.load(f)
    except (OSError, ValueError) as e:
        raise DumpError(f"{path} is not a dump of 'spack solve-benchmark run': {e}") from e
    if metadata.get("format") != FORMAT:
        raise DumpError(f"{path} has format {metadata.get('format')}, expected {FORMAT}")
    benchmarks = []
    for entry in sorted(os.listdir(path)):
        directory = os.path.join(path, entry)
        record = os.path.join(directory, BENCHMARK)
        if os.path.isfile(record):
            with open(record, encoding="utf-8") as f:
                benchmarks.append({**json.load(f), "directory": directory})
    return metadata, benchmarks
