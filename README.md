## Installation

```console
$ unset SPACK_PYTHON  # ensure Spack uses the Python from the virtual environment
$ python3 -m venv .venv
$ source .venv/bin/activate
$ pip install "git+https://github.com/spack/spack-benchmark#egg=spack_solver_benchmark"
```

## Usage

Benchmarks are grouped in suites. To list the available suites:

```console
$ spack solve-benchmark list
compilers        solves with 1 to 8 compilers offered for reuse
duplicates       solves under each duplicates strategy
env-roots        RADIUSS packages solved as one environment, per solve kind
propagation      variant propagation
radiuss          RADIUSS packages, one solve each
reuse            solves with 0 to 1900 specs of the E4S stack offered for reuse
static-analysis  solves with static analysis off and on, under the requirements of E4S
```

To run a suite, and record its samples in a result file:

```console
$ spack solve-benchmark run radiuss --repetitions 3 --nprocess 4 -o radiuss.json
==> Warming up suite radiuss...
==> suite radiuss: builtin@14d4cfe7a8195d714b09d67dd2a104c4cd2ea867, linux-ubuntu24.04-alderlake, 2 compilers from lockfile
==> clingo 5.5.0, Python 3.14.5
==>    14.9s  [  1%]   2.0 GB  ok                ascent [kind=together, roots=1] (seed 2820513866)
==>    13.9s  [  2%]   2.0 GB  ok                mfem [kind=together, roots=1] (seed 3231483282)
...
```

Each line has the time of the sample, the peak resident memory of its process, its status and
the seed of its shuffle (below).

`--filter PATTERN` runs only the benchmarks whose name matches a regular expression, e.g.
`--filter mfem`. The name of a benchmark includes its parameters, e.g.
`mfem [kind=together, roots=1, compilers=4]` in the `compilers` suite, so
`--filter 'compilers=(1|8)'` selects by parameter.

Recipes are read from the checkout of `spack-packages` that Spack uses for its builtin repository
(see `spack repo list`). `--builtin PATH` reads them from another git checkout of
`spack-packages` instead, e.g. one at the commit recorded in an earlier result file.

Each sample runs in its own process. A sample is `ok`, `timeout` if it ran longer than the timeout
of its benchmark, `invariant-failed` if its result does not satisfy an invariant of the
benchmark, or `error` if the solve failed. The command exits with status 1 if any sample is not
`ok`. At the end, `run` warns about each benchmark whose `ok` samples have more than one solution:
they are ties between optimal solutions.

Each sample shuffles the facts of its problem, since the time clingo takes depends on their
order. The seed of the shuffle is random and recorded in the sample. `--seed N` shuffles every
sample with the seed `N`, so a slow sample can be rerun with the same order of facts:

```console
$ spack solve-benchmark run radiuss --filter '^mfem ' --seed 3231483282 -o again.json
```

### What a run solves

Runs are hermetic: the problem solved by a benchmark is the same on every machine with the same
platform, operating system, microarchitecture and `spack-packages` commit. Each worker reads only:

- Spack's `defaults` configuration scope;
- the configuration scope of the suite, which sets the target granularity;
- the configuration scope of the benchmark, if it has one;
- a scope of the run, with the builtin checkout, an empty store and a misc cache shared by the
  workers of the run.

The site, system and user configuration of the machine are ignored. The compilers come from a
lockfile shipped with the suite, and are offered for reuse in every solve.

The commit of the builtin checkout is recorded in the result file, together with whether files
in the repository differ from it. `run` fails if the commit changes while it runs, or if a clean
checkout gets uncommitted changes.

### Result files

A result file has one JSON record per line. The first record holds the metadata of the run: the
suite, the builtin commit and whether the checkout had uncommitted changes, the host arch, the
configuration scopes, the compilers in the lockfile, the Spack commit and the versions of clingo
and Python. Each following record is a sample, appended as soon as it completes, with its
benchmark, series, parameters and configuration scope, its seed, its status, the time spent in
each phase of each solve, the clingo statistics of each solve (atoms, rules, bodies, vars,
constraints, choices, conflicts and restarts), the hashes of the concrete roots, its profile if it
was profiled, and the peak resident memory of its process in bytes. A sample has one solve per
round for `when_possible`, and one per root for `separately`.

### Profiling

`--profile` adds one profiled sample per benchmark. A thread of the worker reads the Python stack
of the solve every 10 ms, and attributes to it the time since the previous reading. Time spent in
clingo shows up as `_run_clingo`. Profiled samples are left out of the timings of `compare` and
`report`.

## Comparing two runs

```console
$ spack solve-benchmark compare before.json after.json -o plot.png
```

`compare` refuses two files whose suite, builtin commit or arch differ, files run on a builtin
checkout with uncommitted changes, two files that timed different phases, such as a replay (below)
and a run, and two replays of different dumps. It prints the Spack and builtin commits and the
versions of clingo and Python of each file, and warns if the versions of clingo or Python
differ. It lists the benchmarks whose statuses changed and those whose solution changed, then runs
a statistical test on the timings of the `ok` samples and generates a plot. Benchmarks of a series
that differ only in one numeric parameter get a panel in the plot, with the median time of each
phase against that parameter: the `env-roots` suite has one panel per kind, with time against the
number of roots. It exits with status 1 if any solution changed.

To benchmark a change to spack-packages, run the suite with the same Spack on both checkouts:

```console
$ spack solve-benchmark run radiuss --builtin ~/spack-packages -o before.json
$ spack solve-benchmark run radiuss --builtin ~/pr-checkout -o after.json
$ spack solve-benchmark compare before.json after.json --packages-change
```

With `--packages-change`, `compare` refuses files whose Spack commits differ, files run by a Spack
checkout with uncommitted changes or outside a git checkout, and accepts files whose builtin
commits differ, or whose builtin checkout had uncommitted changes. Changed recipes change the
hashes of the specs that use them, so hash changes do not make `compare` exit with status 1.

## Reporting on one run

```console
$ spack solve-benchmark report radiuss.json
```

`report` prints a markdown report on one result file:

- the median share of each phase in the time of each benchmark, with the time outside the
  phases as `other`;
- for each series, the exponent x of a fit of the median time of each phase to k^x, k being
  the parameter of the series;
- the median clingo statistics of each benchmark;
- the benchmarks whose ok samples have more than one solution;
- if the file has profiled samples, the functions with the most own time in their profiles: the
  share of the sampled time in which a function is the innermost frame (own), or anywhere in the
  stack (inclusive).

`--filter PATTERN` restricts the report to the benchmarks whose name matches a regular expression,
and `--focus PATTERN` restricts the profile to the stacks with a frame matching one. Frames are
written as `function (file:line)`, with the path of the file in its `sys.path` entry and the first
line of the function, e.g. `reorder_flags (spack/solver/asp.py:3182)`, so
`--focus '^reorder_flags '` selects the post-processing of the flags of a solve.

## Replaying dumped problems

To time a change to the `.lp` files of the solver without running setup again, dump the problems
of a suite once, then replay them before and after the change:

```console
$ spack solve-benchmark run radiuss --dump problems -o dump.json
...
==> wrote the problems of 34 benchmarks to problems
$ spack solve-benchmark replay problems -r 5 -o before.json
$ $EDITOR lib/spack/spack/solver/concretize.lp
$ spack solve-benchmark replay problems -r 5 -o after.json
$ spack solve-benchmark compare before.json after.json
```

`--dump DIR` writes to a new directory, for the first sample of each benchmark, the problem of each
of its solves and the names of the control files clingo loaded. The statements of a problem are
stored in the order setup emitted them. `replay` loads, grounds and solves each problem with the
control files of the Spack running it, and writes a result file with the time of each of those
phases for each solve. A replayed sample shuffles the problems with its seed as a sample of `run`
does. `--dumped-seed` gives each replayed sample the seed of the dumped sample of its benchmark,
so clingo gets the same input as in that sample: a slow sample of the run is reproduced with
`replay --dumped-seed --filter NAME`. `replay` takes `-r`, `-n`, `--filter`, `--seed` and
`--no-shuffle` as `run` does, and has the timeouts of the dumped benchmarks.

A replayed sample is `error` if its problem is unsatisfiable or its best model has errors.
Invariants are not checked, and no hashes are recorded, since the specs are not built from the
models, so `compare` reports no hash changes or ties for replays. A control file added to the
solver after the dump is not loaded, unless an `#include` in a loaded file names it.

## Writing a suite

A suite is a directory under `src/spack_solver_benchmark/suites/`:

```
suites/radiuss/
  suite.py         defines SUITE
  config/          configuration scope of the suite
  compilers/       spack.yaml and spack.lock of the compilers offered for reuse
  reuse/           optional, spack.yaml and spack.lock of the specs a benchmark can reuse
```

`suite.py` creates the suite and adds benchmarks to it:

```python
from spack_solver_benchmark.suite import Suite, no_duplicates, satisfies

SUITE = Suite(description="RADIUSS packages, one solve each", platforms=["linux"])
SUITE.add(
    name="mfem",
    specs=["mfem"],
    kind="together",
    timeout=120,
    invariants=[satisfies("mfem ^hypre")],
)
```

The specs of a benchmark are solved as the roots of an environment, as `kind` prescribes:
`together` solves them all at once, as `unify: true` does, `when_possible` in rounds, as
`unify: when_possible` does, and `separately` one at a time, as `unify: false` does, but without
running solves in parallel. The kind and the number of roots are parameters of every benchmark.

A series is a loop adding benchmarks with the same name and different parameters. Parameters
are recorded in each sample and appended to the name of the benchmark. `compilers=k` offers only
the first k compilers of the lockfile, and `reuse=k` offers the first k reusable specs of the
reuse lockfile, dependencies first, so that the specs offered include their dependencies. Other
parameters go in `params`:

```python
for k in (1, 2, 4, 8):
    SUITE.add(
        name="mfem", specs=["mfem"], kind="together", compilers=k, invariants=[no_duplicates()]
    )
```

`config` is a configuration scope of the benchmark, which takes precedence over the scope of the
suite. It is recorded in each sample but is not a parameter, so a series varying it names the
value in `params`:

```python
for strategy in ("none", "minimal", "full"):
    SUITE.add(
        name="mfem",
        specs=["mfem"],
        kind="together",
        params={"duplicates": strategy},
        config={"concretizer": {"duplicates": {"strategy": strategy}}},
    )
```

`satisfies(constraint)` requires every concrete root to satisfy a constraint,
`no_duplicates(allow=[...])` requires each package to appear at most once among the link and run
dependencies of a root, and `reused(constraint)` requires every root to be reused when a spec
offered from the reuse lockfile satisfies the constraint. An invariant is a function taking a
`Solved` tuple, whose `roots` are the concrete roots and whose `reuse_set` holds the specs offered
from the reuse lockfile, and returning an error message or None.

`config/` and `compilers/` can be symlinks to those of another suite, as in `propagation`, which
shares both with `radiuss`.

`regenerate` concretizes the lockfiles of a suite again, with the configuration of the suite and
the recipes of the builtin checkout (or of `--builtin PATH`):

```console
$ spack solve-benchmark regenerate reuse
==> Concretizing the lockfiles of suite reuse with builtin@14d4cfe7a8195d714b09d67dd2a104c4cd2ea867...
==> wrote compilers/spack.lock, 2 roots, 38 specs
==> wrote reuse/spack.lock, 279 roots, 1975 specs
```

The reuse environment is concretized with the compilers of the new compiler lockfile offered for
reuse. Compilers on the host are never detected, so the compiler environment has to declare the
compiler that builds the others as an external. Its roots must not be externals, since the suite
scope does not declare them. The lockfiles are written only if every environment concretizes,
through the symlinks of the suite if there are any. The specs in them remain reusable when the
builtin checkout moves, so they only need regenerating to change their content.

## Tests

```console
$ spack python -m pytest tests
```

The tests in `tests/test_run.py` run a small suite end to end, reading recipes from the builtin
repository of the Spack running them.
