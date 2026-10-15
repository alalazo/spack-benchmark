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
compilers     solves with 1 to 8 compilers offered for reuse
propagation   variant propagation
radiuss       RADIUSS packages, one solve each
```

To run a suite, and record its samples in a result file:

```console
$ spack solve-benchmark run radiuss --repetitions 3 --nprocess 4 -o radiuss.json
==> Warming up suite radiuss...
==> suite radiuss: builtin@14d4cfe7a8195d714b09d67dd2a104c4cd2ea867, linux-ubuntu24.04-alderlake, 2 compilers from lockfile
   15.7s  [  1%]  ok                ascent
   14.2s  [  2%]  ok                mfem
   ...
```

`--filter PATTERN` runs only the benchmarks whose name matches a regular expression, e.g.
`--filter mfem`. The name of a benchmark includes its parameters, e.g. `mfem [compilers=4]` in
the `compilers` suite, so `--filter 'compilers=(1|8)'` selects by parameter.

Recipes are read from the checkout of `spack-packages` that Spack uses for its builtin repository
(see `spack repo list`). `--builtin PATH` reads them from another git checkout of
`spack-packages` instead, e.g. one at the commit recorded in an earlier result file.

Each sample runs in its own process. A sample is `ok`, `timeout` if it ran longer than the timeout
of its benchmark, `invariant-failed` if its result does not satisfy an invariant of the
benchmark, or `error` if the solve failed. The command exits with status 1 if any sample is not
`ok`.

### What a run solves

Runs are hermetic: the problem solved by a benchmark is the same on every machine with the same
platform, operating system, microarchitecture and `spack-packages` commit. Each worker reads only:

- Spack's `defaults` configuration scope;
- the configuration scope of the suite, which sets the target granularity;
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
configuration scopes, the compilers in the lockfile and the Spack commit. Each following record is
a sample, appended as soon as it completes, with its benchmark, series and parameters, its status,
the time spent in each phase of the solve, and the hashes of the concrete roots.

## Comparing two runs

```console
$ spack solve-benchmark compare before.json after.json -o plot.png
```

`compare` refuses two files whose suite, builtin commit or arch differ, and files run on a builtin
checkout with uncommitted changes. It lists the benchmarks whose statuses changed and those whose
solution changed, then runs a statistical test on the timings of the `ok` samples and generates a
plot. Series whose benchmarks differ in exactly one parameter get a panel each in the plot, with
the median time of each phase against that parameter. It exits with status 1 if any solution changed.

## Writing a suite

A suite is a directory under `src/spack_solver_benchmark/suites/`:

```
suites/radiuss/
  suite.py         defines SUITE
  config/          configuration scope of the suite
  compilers/       spack.yaml and spack.lock of the compilers offered for reuse
```

`suite.py` creates the suite and adds benchmarks to it:

```python
from spack_solver_benchmark.suite import Suite, no_duplicates, satisfies

SUITE = Suite(description="RADIUSS packages, one solve each", platforms=["linux"])
SUITE.add(name="mfem", spec="mfem", timeout=120, invariants=[satisfies("mfem ^hypre")])
```

A series is a loop adding benchmarks with the same name and different parameters. `params` are
recorded in each sample and appended to the name of the benchmark. The `compilers` parameter
offers only the first k compilers of the lockfile:

```python
for k in (1, 2, 4, 8):
    SUITE.add(name="mfem", spec="mfem", params={"compilers": k}, invariants=[no_duplicates()])
```

`satisfies(constraint)` requires every concrete root to satisfy a constraint, and
`no_duplicates(allow=[...])` requires each package to appear at most once among the link and run
dependencies of a root.

`config/` and `compilers/` can be symlinks to those of another suite, as in `propagation`, which
shares both with `radiuss`.

The compiler lockfile is concretized from `compilers/spack.yaml` with the configuration scope of
the suite. Its roots must not be externals, since the suite scope does not declare them. The specs
in it remain reusable when the builtin checkout moves, so it only needs regenerating to change the
compilers. Regenerate it from the suite directory, replacing
`<checkout>` with a git checkout of `spack-packages`:

```console
$ SPACK_DISABLE_LOCAL_CONFIG=1 spack -C config -c "repos:builtin:destination:<checkout>" \
    -e compilers concretize -f
```

This still reads the site scope of the Spack instance, so use an instance without site
configuration.

## Tests

```console
$ spack python -m pytest tests
```

The tests in `tests/test_run.py` run a small suite end to end, reading recipes from the builtin
repository of the Spack running them.
