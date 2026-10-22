# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""End-to-end tests of ``spack solve-benchmark import-env``, in a configuration made of Spack's
defaults and a user scope in a temporary directory.
"""

import pathlib
import shutil

import pytest

import spack.config
import spack.environment
import spack.main
import spack.util.spack_yaml as syaml
from spack.config import ConfigScopePriority, DirectoryConfigScope, InternalConfigScope

import spack_solver_benchmark.suite
from spack_solver_benchmark.isolation import default_scopes, instance_builtin
from spack_solver_benchmark.results import read

solve_benchmark = spack.main.SpackCommand("solve-benchmark")

#: Checkout of spack-packages of the Spack running the tests
BUILTIN = instance_builtin(spack.config.CONFIG)

#: Declares the gcc of the host
EXTERNAL_GCC = pathlib.Path(
    spack_solver_benchmark.suite.find_suite("radiuss-externals").config_dir, "packages.yaml"
).read_text()


@pytest.fixture
def user_scope(tmp_path):
    """Directory of the user scope of the configuration this Spack sees, which has no other
    scope above Spack's defaults.
    """
    user = tmp_path / "user"
    user.mkdir()
    user_scope = (ConfigScopePriority.CONFIG_FILES, DirectoryConfigScope("user", str(user)))
    with spack.config.use_configuration(*default_scopes(), user_scope):
        yield user


def write_env(tmp_path, spack_yaml):
    env = tmp_path / "env"
    env.mkdir()
    (env / "spack.yaml").write_text(spack_yaml)
    return env / "spack.yaml"


def import_env(env, suite, **kwargs):
    return solve_benchmark("import-env", str(env), str(suite), "--builtin", BUILTIN, **kwargs)


def suite_config(suite):
    """Configuration of Spack's defaults and the scope of a suite."""
    suite_scope = DirectoryConfigScope("suite", str(suite / "config"))
    return spack.config.create_from(
        *default_scopes(), (ConfigScopePriority.CONFIG_FILES, suite_scope)
    )


def read_config(suite, section):
    with open(suite / "config" / f"{section}.yaml", encoding="utf-8") as f:
        return syaml.load_config(f)[section]


def test_import_writes_the_roots_and_the_solve_kind_of_the_environment(user_scope, tmp_path):
    (user_scope / "packages.yaml").write_text(EXTERNAL_GCC)
    env = write_env(
        tmp_path,
        """\
spack:
  definitions:
  - libs: [zlib-ng, libpng]
  specs:
  - matrix:
    - [$libs]
    - ["%c=gcc"]
  - bzip2
  concretizer:
    unify: when_possible
""",
    )
    suite_dir = tmp_path / "issue-12345"
    out = import_env(env, suite_dir)
    assert f"wrote {suite_dir}: issue-12345 [kind=when_possible, roots=3]" in out
    assert "detected" not in out

    suite = spack_solver_benchmark.suite.load_suite(str(suite_dir))
    assert suite.name == "issue-12345"
    assert suite.platforms == ["linux"]
    (benchmark,) = suite.benchmarks.values()
    assert benchmark.series == "issue-12345"
    assert benchmark.kind.value == "when_possible"
    assert benchmark.specs == ["zlib-ng %c=gcc", "libpng %c=gcc", "bzip2"]


def test_import_merges_the_scopes_above_the_defaults_into_the_solver_sections(
    user_scope, tmp_path
):
    (user_scope / "packages.yaml").write_text(EXTERNAL_GCC)
    (user_scope / "mirrors.yaml").write_text("mirrors:\n  mine: https://example.com\n")
    env = write_env(
        tmp_path,
        """\
spack:
  specs: [zlib-ng]
  include: [./extra.yaml]
  view: false
  concretizer:
    unify: when_possible
  packages:
    zlib-ng:
      require: "@2.2:"
""",
    )
    (env.parent / "extra.yaml").write_text("packages:\n  bzip2:\n    variants: ~debug\n")
    suite = tmp_path / "suite"
    import_env(env, suite)
    assert sorted(p.name for p in (suite / "config").iterdir()) == [
        "concretizer.yaml",
        "packages.yaml",
    ]
    assert read_config(suite, "concretizer") == {"unify": "when_possible"}
    packages = read_config(suite, "packages")
    assert sorted(packages) == ["bzip2", "gcc", "zlib-ng"]
    assert packages["zlib-ng"] == {"require": "@2.2:"}
    assert packages["bzip2"] == {"variants": "~debug"}


def test_import_keeps_a_scope_overriding_the_defaults(user_scope, tmp_path):
    """The user scope replaces the packages section of Spack's defaults, so the suite scope must
    replace it as well when the suite runs.
    """
    (user_scope / "packages.yaml").write_text(EXTERNAL_GCC.replace("packages:", "packages::"))
    env = write_env(tmp_path, "spack:\n  specs: [zlib-ng]\n")
    suite = tmp_path / "suite"
    import_env(env, suite)
    assert "all" in spack.config.CONFIG.get_config("packages", scope="defaults:base")
    assert sorted(suite_config(suite).get_config("packages")) == ["gcc"]


def test_import_ignores_the_scope_of_an_active_environment(user_scope, tmp_path):
    (user_scope / "packages.yaml").write_text(EXTERNAL_GCC)
    active = InternalConfigScope("env:active", {"packages": {"bzip2": {"variants": "~debug"}}})
    spack.config.CONFIG.push_scope(active, priority=ConfigScopePriority.ENVIRONMENT)
    env = write_env(tmp_path, "spack:\n  specs: [zlib-ng]\n")
    suite = tmp_path / "suite"
    import_env(env, suite)
    assert sorted(read_config(suite, "packages")) == ["gcc"]


@pytest.mark.parametrize(
    "spack_yaml,message",
    [
        (
            "spack:\n  specs:\n  - group: apps\n    specs: [zlib-ng]\n",
            "has spec groups (apps), which a suite cannot represent",
        ),
        (
            "spack:\n  specs: [zlib-ng]\n  include_concrete: [/other/env]\n",
            "includes concrete environments: /other/env",
        ),
        (
            "spack:\n  specs: [zlib-ng]\n  develop:\n    zlib-ng:\n      spec: zlib-ng@2.2.4\n",
            "the configuration develops zlib-ng",
        ),
        (
            "spack:\n  specs: [zlib-ng]\n  repos:\n    myorg: /other/repo\n",
            "the configuration uses repositories other than builtin: myorg",
        ),
        ("spack:\n  specs: []\n", "has no root specs"),
    ],
)
def test_import_refuses_what_a_suite_cannot_represent(user_scope, tmp_path, spack_yaml, message):
    env = write_env(tmp_path, spack_yaml)
    suite = tmp_path / "suite"
    import_env(env, suite, fail_on_error=False)
    assert message in str(solve_benchmark.error)
    assert not suite.exists()


def test_import_refuses_a_directory_that_is_not_empty(user_scope, tmp_path):
    env = write_env(tmp_path, "spack:\n  specs: [zlib-ng]\n")
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "file").write_text("")
    import_env(env, suite, fail_on_error=False)
    assert f"{suite} exists, and is not an empty directory" in str(solve_benchmark.error)
    assert [p.name for p in suite.iterdir()] == ["file"]


def test_import_detects_the_compilers_when_the_configuration_declares_none(user_scope, tmp_path):
    env = write_env(tmp_path, "spack:\n  specs: [zlib-ng]\n")
    suite = tmp_path / "suite"
    suite.mkdir()
    out = import_env(env, suite)
    assert "the configuration declares no compilers, detected: " in out
    assert "gcc@13.3.0" in out
    gcc = read_config(suite, "packages")["gcc"]
    assert any(e["spec"].startswith("gcc@13.3.0") for e in gcc["externals"])


def test_run_solves_an_imported_suite_given_its_path(user_scope, tmp_path):
    """The configuration offers zlib-ng from an environment for reuse. Only the specs of the
    reuse lockfile of a suite are reused when it runs.
    """
    (user_scope / "packages.yaml").write_text(EXTERNAL_GCC)
    compilers = tmp_path / "compilers"
    radiuss = spack_solver_benchmark.suite.find_suite("radiuss")
    shutil.copytree(radiuss.compilers_dir, compilers)
    env = write_env(
        tmp_path,
        "spack:\n  specs: [zlib-ng]\n  concretizer:\n    reuse:\n      from:\n"
        f"      - type: environment\n        path: {compilers}\n",
    )
    suite = tmp_path / "issue-12345"
    import_env(env, suite)
    output = str(tmp_path / "a.json")
    out = solve_benchmark("run", str(suite), "--builtin", BUILTIN, "-o", output)
    assert "compilers from suite config: gcc@13.3.0/" in out
    metadata, (sample,) = read(output)
    assert metadata["suite"] == "issue-12345"
    assert sample["benchmark"] == "issue-12345 [kind=together, roots=1]"
    assert sample["status"] == "ok"
    offered = spack.environment.Environment(str(compilers)).all_specs()
    assert [s.dag_hash() for s in offered if s.name == "zlib-ng"]
    assert sample["hashes"][0] not in {s.dag_hash() for s in offered}


def test_import_keeps_a_nested_override_merged_with_a_higher_scope(user_scope, tmp_path):
    """The user scope replaces the providers of Spack's defaults, and the environment adds one.
    The suite must replace the providers of Spack's defaults as well.
    """
    providers = "  all:\n    providers::\n      mpi: [mpich]\n"
    (user_scope / "packages.yaml").write_text(EXTERNAL_GCC + providers)
    env = write_env(
        tmp_path,
        "spack:\n  specs: [zlib-ng]\n  packages:\n    all:\n      providers:\n"
        "        blas: [openblas]\n",
    )
    suite = tmp_path / "suite"
    import_env(env, suite)
    defaults_packages = spack.config.CONFIG.get_config("packages", scope="defaults:base")
    assert "awk" in defaults_packages["all"]["providers"]
    assert suite_config(suite).get("packages:all:providers") == {
        "blas": ["openblas"],
        "mpi": ["mpich"],
    }


def test_import_refuses_a_key_appending_to_lower_scopes(user_scope, tmp_path):
    """A list appended to Spack's defaults by one scope and extended by a higher one has an order
    that no single suite scope can give.
    """
    command_line = InternalConfigScope(
        "command_line", {"packages": {"all": {"require-": ["%gcc"]}}}
    )
    spack.config.CONFIG.push_scope(command_line, priority=ConfigScopePriority.COMMAND_LINE)
    env = write_env(tmp_path, "spack:\n  specs: [zlib-ng]\n")
    suite = tmp_path / "suite"
    import_env(env, suite, fail_on_error=False)
    message = (
        "the configuration appends or prepends to packages:all:require, which a suite scope "
        "cannot express"
    )
    assert message in str(solve_benchmark.error)
    assert not suite.exists()
