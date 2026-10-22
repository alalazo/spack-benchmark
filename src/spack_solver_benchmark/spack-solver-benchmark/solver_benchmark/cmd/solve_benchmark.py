# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import argparse
import os
import random
import tempfile
import warnings
from typing import Any, Dict, List, Optional, Tuple

import spack.config
import spack.error
import spack.platforms
from spack.spec import HASH_COLOR, VARIANT_COLOR
from spack.util import tty
from spack.util.tty.color import cescape, colorize

# Functions run in worker processes live in the importable ``spack_solver_benchmark`` package,
# since this module is loaded under a synthetic ``spack.extensions.*`` name that a fresh worker
# cannot import.
from spack_solver_benchmark import dump, import_env, isolation, runner, worker
from spack_solver_benchmark.compare import compare as compare_files
from spack_solver_benchmark.compare import ties
from spack_solver_benchmark.report import report as report_file
from spack_solver_benchmark.results import (
    ERROR,
    INVARIANT_FAILED,
    OK,
    TIMEOUT,
    ResultsError,
    ResultWriter,
    checkout_ref,
    matches,
    recorded_ref,
    recorded_state,
    sample_record,
    tool_versions,
)
from spack_solver_benchmark.suite import SuiteError, find_suite, load_suite, suite_names

level = "long"
section = "developer"
description = "benchmark concretization speed"

#: Seconds allowed for the warmup
WARMUP_TIMEOUT = 600.0

#: Modules imported once by the forkserver, instead of by every worker
PRELOAD = ["spack_solver_benchmark.worker"]

#: Help of the arguments naming a suite
SUITE_HELP = "name of a suite, or path to a suite directory (e.g., ./issue-12345)"

#: Color of each sample status in the progress lines of ``run``
STATUS_COLOR = {OK: "@g", TIMEOUT: "@y", ERROR: "@r", INVARIANT_FAILED: "@r"}


def setup_parser(subparser: argparse.ArgumentParser):
    sp = subparser.add_subparsers(metavar="SUBCOMMAND", dest="subcommand")

    sp.add_parser("list", help=list_suites.__doc__)

    run_parser = sp.add_parser("run", help=run.__doc__)
    run_parser.add_argument("suite", help=SUITE_HELP)
    _add_sample_arguments(run_parser)
    _add_builtin_argument(run_parser)
    run_parser.add_argument(
        "--profile",
        help="add one profiled sample per benchmark, left out of timing statistics",
        action="store_true",
    )
    run_parser.add_argument(
        "--dump",
        metavar="DIR",
        help="write the problems solved by the first sample of each benchmark to a new "
        "directory, for 'replay'",
    )

    replay_parser = sp.add_parser("replay", help=replay.__doc__)
    replay_parser.add_argument("dump", help="directory written by 'run --dump'")
    _add_sample_arguments(replay_parser)
    replay_parser.add_argument(
        "--dumped-seed",
        help="shuffle the problems of each benchmark with the seed of its dumped sample",
        action="store_true",
    )

    regenerate_parser = sp.add_parser("regenerate", help=regenerate.__doc__)
    regenerate_parser.add_argument("suite", help=SUITE_HELP)
    _add_builtin_argument(regenerate_parser)

    import_parser = sp.add_parser("import-env", help=import_environment.__doc__)
    import_parser.add_argument("env", help="spack.yaml of the environment, or its directory")
    import_parser.add_argument(
        "directory",
        help="new or empty directory to write the suite to, whose name is the name of the suite",
    )
    _add_builtin_argument(import_parser)

    compare_parser = sp.add_parser("compare", help=compare.__doc__)
    compare_parser.add_argument("before", help="first result file (e.g., develop.json)")
    compare_parser.add_argument("after", help="second result file (e.g., pr.json)")
    compare_parser.add_argument(
        "-o",
        "--output",
        help="output plot file (default: comparison.png)",
        default="comparison.png",
    )
    compare_parser.add_argument(
        "--no-share-y",
        help="do not share y-axis between phase plots",
        action="store_true",
    )
    compare_parser.add_argument(
        "--packages-change",
        help="the files differ in spack-packages: require the same Spack commit instead of the "
        "same builtin commit, and do not fail on hash changes",
        action="store_true",
    )

    report_parser = sp.add_parser("report", help=report.__doc__)
    report_parser.add_argument("results", help="result file")
    report_parser.add_argument(
        "--filter",
        metavar="PATTERN",
        help="report only on the benchmarks whose name matches this regular expression",
    )
    report_parser.add_argument(
        "--focus",
        metavar="PATTERN",
        help="profile only the stacks with a frame matching this regular expression",
    )


def _add_sample_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-r",
        "--repetitions",
        type=int,
        help="number of samples for each benchmark",
        default=1,
    )
    parser.add_argument("-o", "--output", help="JSON lines output file", required=True)
    parser.add_argument(
        "-n",
        "--nprocess",
        help="number of samples running at the same time",
        default=os.cpu_count(),
        type=int,
    )
    parser.add_argument(
        "--filter",
        metavar="PATTERN",
        help="sample only the benchmarks whose name matches this regular expression",
    )
    parser.add_argument(
        "--no-shuffle",
        help="run the samples in benchmark order, instead of in random order",
        action="store_true",
    )
    parser.add_argument(
        "--seed",
        type=int,
        help="shuffle the problem of every sample with this seed, e.g. one recorded in a sample "
        "(default: a random seed per sample)",
    )


def _sample_seed(args) -> int:
    return random.randrange(2**32) if args.seed is None else args.seed


def _add_builtin_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--builtin",
        metavar="PATH",
        help="git checkout of spack-packages to read recipes from "
        "(default: the builtin repository of this Spack)",
    )


def _builtin(args) -> str:
    """Checkout of spack-packages the recipes are read from."""
    return isolation.checkout_dir(args.builtin or isolation.instance_builtin(spack.config.CONFIG))


def list_suites(args):
    """list the available suites"""
    names = suite_names()
    width = max(len(name) for name in names) + 2
    for name in names:
        print(f"{name:<{width}}{find_suite(name).description}")


def _failure(outcome: runner.Outcome) -> Tuple[str, str]:
    """Status and message of an outcome that is not done."""
    if outcome.status == "timeout":
        return TIMEOUT, f"no result after {outcome.elapsed:.1f}s"
    if outcome.status == "crashed":
        return ERROR, f"worker exited with code {outcome.value}"
    return ERROR, outcome.value


def _record(outcome: runner.Outcome) -> Dict[str, Any]:
    """Sample record of an outcome, whose key holds the labels of the benchmark and the seed."""
    labels = outcome.key
    if outcome.status != "done":
        status, message = _failure(outcome)
        return sample_record(**labels, status=status, message=message)
    # The value of a sample holds keyword arguments of sample_record, and its invariant failures
    value = dict(outcome.value)
    failures = value.pop("failures", [])
    return sample_record(
        **labels,
        status=INVARIANT_FAILED if failures else OK,
        message="; ".join(failures) or None,
        **value,
    )


def _print_sample(record: Dict[str, Any], seconds: float, progress: float) -> None:
    rss = f"{record['peak_rss'] / 1e9:.1f} GB" if record["peak_rss"] else ""
    status = f"{record['status']:<16}"
    # The name of a benchmark is its series followed by its parameters, see format_name
    params = record["benchmark"][len(record["series"]) :]
    name = f"{cescape(record['series'])}{VARIANT_COLOR}{{{cescape(params)}}}"
    seed = f"seed {record['seed']}" + (", profiled" if record["profile"] else "")
    message = record["message"].splitlines()[0] if record["message"] else ""
    line = (
        f"{seconds:7.1f}s  [{progress:3.0f}%]  {rss:>7}  "
        f"{STATUS_COLOR[record['status']]}{{{status}}}  {name} {HASH_COLOR}{{({seed})}}"
        + (f": {cescape(message)}" if message else "")
    )
    tty.info(colorize(line), format="c")


def _metadata(args, **fields) -> Dict[str, Any]:
    """Metadata of a result file: the state of the Spack checkout, the sampling arguments, and
    ``fields``.
    """
    commit, dirty = isolation.spack_state()
    return {
        "spack": commit,
        "spack_dirty": dirty,
        "repetitions": args.repetitions,
        "filter": args.filter,
        **fields,
    }


def _sample(tasks: List[runner.Task], args, metadata: Dict[str, Any]) -> Optional[int]:
    """Run the tasks of the samples, write their records to the output file and print a line per
    sample. Warn about ties, and return 1 if a sample is not ok.
    """
    if not args.no_shuffle:
        random.shuffle(tasks)
    records: List[Dict[str, Any]] = []
    with ResultWriter(args.output, metadata) as results:
        outcomes = runner.run(tasks, nprocess=args.nprocess, preload=PRELOAD)
        for done, outcome in enumerate(outcomes, start=1):
            record = _record(outcome)
            results.append(record)
            seconds = sum(t["total"] for t in record["timers"]) or outcome.elapsed
            _print_sample(record, seconds, 100 * done / len(tasks))
            records.append(record)

    for name, count in ties(records).items():
        warnings.warn(
            f"{name} has {count} different root hashes across samples (ties between optimal "
            "solutions)"
        )
    not_ok = sum(r["status"] != OK for r in records)
    if not_ok:
        tty.msg(f"{not_ok} samples not ok")
        return 1
    return None


def run(args):
    """run a suite and write its samples to a result file"""
    suite = find_suite(args.suite)
    host = spack.platforms.host().name
    if host not in suite.platforms:
        raise SuiteError(
            f"suite {suite.name} supports {', '.join(suite.platforms)}, this host is {host}"
        )
    benchmarks = suite.select(args.filter)
    if not benchmarks:
        raise SuiteError(f"no benchmark of {suite.name} matches '{args.filter}'")
    takes_reuse = [b.name for b in benchmarks if b.reuse is not None]
    if takes_reuse and not os.path.isdir(suite.reuse_dir):
        raise SuiteError(
            f"benchmark '{takes_reuse[0]}' takes specs for reuse, {suite.name} has no reuse "
            "lockfile"
        )

    builtin = _builtin(args)
    if args.dump:
        dump.make_directory(args.dump)

    with tempfile.TemporaryDirectory(prefix="spack-benchmark-") as run_dir:
        tty.info(f"Warming up suite {suite.name}...")
        warmup = runner.Task(
            "warmup", worker.warmup, (suite.path, run_dir, builtin), WARMUP_TIMEOUT
        )
        (outcome,) = runner.run([warmup], nprocess=1, preload=PRELOAD)
        if outcome.status != "done":
            raise SuiteError(f"warmup of suite {suite.name} failed: {_failure(outcome)[1]}")
        inputs = outcome.value
        tools = worker.tools()
        lockfile, reuse_set = inputs["lockfile_compilers"], inputs["reuse_set"]
        for b in benchmarks:
            if b.compilers is not None and b.compilers > lockfile:
                raise SuiteError(
                    f"benchmark '{b.name}' takes {b.compilers} compilers, the lockfile of "
                    f"{suite.name} has {lockfile}"
                )
            if b.reuse is not None and b.reuse > reuse_set:
                raise SuiteError(
                    f"benchmark '{b.name}' takes {b.reuse} specs for reuse, the reuse lockfile "
                    f"of {suite.name} has {reuse_set} reusable specs"
                )
        ref = recorded_ref("builtin", inputs)
        from_config = inputs["compilers"][lockfile:]
        parts = [f"suite {suite.name}: {ref}", inputs["arch"]]
        if lockfile:
            parts.append(f"{lockfile} compilers from lockfile")
        if from_config:
            parts.append(f"compilers from suite config: {', '.join(from_config)}")
        if reuse_set is not None:
            parts.append(f"{reuse_set} specs in reuse lockfile")
        tty.msg(", ".join(parts))
        tty.msg(tool_versions(tools))
        inputs = {"suite": suite.name, **inputs}
        metadata = _metadata(args, profile=args.profile, **inputs, **tools)
        if args.dump:
            dump.write_metadata(
                args.dump,
                spack=metadata["spack"],
                spack_dirty=metadata["spack_dirty"],
                inputs=inputs,
            )

        tasks = []
        for i, b in enumerate(benchmarks):
            samples = [False] * args.repetitions + ([True] if args.profile else [])
            for j, profile in enumerate(samples):
                seed = _sample_seed(args)
                dumps = args.dump and j == 0 and not profile
                request = worker.SampleRequest(
                    suite.path,
                    run_dir,
                    builtin,
                    b.name,
                    seed,
                    profile=profile,
                    dump_dir=dump.benchmark_directory(args.dump, i) if dumps else None,
                )
                labels = {**b.labels(), "seed": seed}
                tasks.append(runner.Task(labels, worker.solve, request, b.timeout))

        status = _sample(tasks, args, metadata)

    if args.dump:
        _, dumped = dump.read(args.dump)
        names = {b["labels"]["benchmark"] for b in dumped}
        for b in benchmarks:
            if b.name not in names:
                warnings.warn(
                    f"the problems of {b.name} were not dumped, its sample did not finish"
                )
        tty.msg(f"wrote the problems of {len(dumped)} benchmarks to {args.dump}")

    if isolation.checkout_state(inputs["builtin_repo"]) != recorded_state("builtin", inputs):
        raise SuiteError(
            f"{inputs['builtin_repo']} changed during the run, so the samples in {args.output} "
            "may have solved different problems"
        )
    return status


def replay(args):
    """time load, ground and solve of the problems written by 'run --dump', with the control
    files of this Spack
    """
    if args.dumped_seed and args.seed is not None:
        raise SuiteError("--seed and --dumped-seed cannot be used together")
    dump_metadata, dumped = dump.read(args.dump)
    dumped = [b for b in dumped if matches(args.filter, b["labels"]["benchmark"])]
    if not dumped:
        raise SuiteError(f"no benchmark in {args.dump} matches '{args.filter}'")

    tasks = []
    for b in dumped:
        for _ in range(args.repetitions):
            seed = b["seed"] if args.dumped_seed else _sample_seed(args)
            request = worker.ReplayRequest(b["directory"], b["solves"], seed)
            labels = {**b["labels"], "seed": seed}
            tasks.append(runner.Task(labels, worker.replay, request, b["timeout"]))

    metadata = _metadata(
        args,
        **dump_metadata["inputs"],
        **worker.tools(),
        dump_id=dump_metadata["id"],
        replay={
            "dump": os.path.abspath(args.dump),
            "spack": dump_metadata["spack"],
            "spack_dirty": dump_metadata["spack_dirty"],
        },
    )
    ref = recorded_ref("builtin", metadata)
    spack = recorded_ref("spack", dump_metadata)
    tty.msg(
        f"replaying {len(dumped)} benchmarks of suite {metadata['suite']} ({ref}), dumped by {spack}"
    )
    tty.msg(tool_versions(metadata))
    return _sample(tasks, args, metadata)


def compare(args):
    """compare two result files: status and hash changes, and a statistical test on timings"""
    return compare_files(
        args.before,
        args.after,
        plot=args.output,
        share_y=not args.no_share_y,
        pinned="spack" if args.packages_change else "builtin",
    )


def report(args):
    """report on one result file: phase shares, growth, clingo statistics, ties and profile"""
    report_file(args.results, filter=args.filter, focus=args.focus)


def regenerate(args):
    """concretize the lockfiles of a suite again, in the configuration of the suite"""
    suite = find_suite(args.suite)
    if not os.path.isdir(suite.compilers_dir) and not os.path.isdir(suite.reuse_dir):
        raise SuiteError(f"suite {suite.name} has no lockfiles")
    builtin = _builtin(args)
    ref = checkout_ref("builtin", *isolation.checkout_state(builtin))
    tty.msg(f"Concretizing the lockfiles of suite {args.suite} with {ref}...")
    with tempfile.TemporaryDirectory(prefix="spack-benchmark-") as run_dir:
        lockfiles = runner.call(worker.regenerate, (suite.path, run_dir, builtin))
    for written in lockfiles:
        tty.msg(f"wrote {written.lockfile}, {written.roots} roots, {written.specs} specs")


def import_environment(args):
    """write a suite solving the roots of an environment, in the configuration this Spack sees"""
    builtin = _builtin(args)
    env = import_env.read(args.env, spack.config.CONFIG)
    with import_env.suite_directory(args.directory) as staging:
        import_env.write(staging, env)
        with tempfile.TemporaryDirectory(prefix="spack-benchmark-") as run_dir:
            detected = runner.call(worker.detect_compilers, (staging, run_dir, builtin))
    if detected:
        tty.msg(f"the configuration declares no compilers, detected: {', '.join(detected)}")
    tty.msg(f"wrote {args.directory}: {', '.join(load_suite(args.directory).benchmarks)}")
    ref = checkout_ref("builtin", *isolation.checkout_state(builtin))
    tty.msg(f"imported with {ref}, run it with --builtin at that commit to solve the same problem")


def solve_benchmark(parser, args):
    action = {
        "list": list_suites,
        "run": run,
        "replay": replay,
        "regenerate": regenerate,
        "import-env": import_environment,
        "compare": compare,
        "report": report,
    }
    try:
        return action[args.subcommand](args)
    except (SuiteError, ResultsError, dump.DumpError, runner.TaskError) as e:
        raise spack.error.SpackError(str(e)) from e
