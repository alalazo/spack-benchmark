# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Hermetic configuration for the processes running a suite.

The configuration of a worker is made of Spack's defaults, the suite scope, the scope of the
benchmark if it has one, and a run scope. Site, system and user scopes are never read, so the
problem solved by a benchmark does not depend on how Spack is configured on the machine running
it, except for the checkout of the builtin repository, whose commit is recorded in the results.
"""

import os
import shutil
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

import spack.binary_distribution
import spack.caches
import spack.cmd
import spack.compilers.config
import spack.config
import spack.context
import spack.environment
import spack.paths
import spack.platforms
import spack.repo
import spack.solver.asp
import spack.spec
import spack.store
import spack.traverse
import spack.util.git
from spack.config import ConfigScopePriority, DirectoryConfigScope, InternalConfigScope
from spack.solver.reuse import SpecFiltersFactory
from spack.spec_filter import SpecFilter

from .suite import Suite, SuiteError


def instance_builtin(config: spack.config.Configuration) -> str:
    """Checkout of the builtin repository used by a Spack configuration."""
    descriptor = spack.repo.RepoDescriptors.from_config(config).get("builtin")
    if not isinstance(descriptor, spack.repo.RemoteRepoDescriptor):
        raise SuiteError("the builtin repository of this Spack is not a git checkout")
    return descriptor.destination


def checkout_dir(path: str) -> str:
    """Absolute path of a git checkout of spack-packages.

    Raises if the path is not a git checkout, since Spack would clone the repository there.
    """
    path = os.path.abspath(path)
    if not spack.cmd.is_git_repo(path):
        raise SuiteError(f"{path} is not a git checkout of spack-packages")
    return path


def checkout_state(path: str) -> Tuple[str, bool]:
    """HEAD commit of the git checkout containing a directory, and whether files under that
    directory differ from it.
    """
    git = spack.util.git.git(required=True)
    commit = git("-C", path, "rev-parse", "HEAD", output=str).strip()
    status = git("-C", path, "status", "--porcelain", "--", ".", output=str)
    return commit, bool(status.strip())


def spack_state() -> Tuple[Optional[str], bool]:
    """State of the Spack checkout running this, as in :func:`checkout_state`. The commit is None
    if Spack is not in a git checkout.
    """
    if not spack.cmd.spack_is_git_repo():
        return None, False
    return checkout_state(spack.paths.prefix)


def copy_environments(suite: Suite, run_dir: str) -> None:
    """Copy the compiler and reuse environments of the suite, those it has, to the run directory,
    since reading an environment writes a lock file next to it.
    """
    for source, destination in (
        (suite.compilers_dir, _compilers_env(run_dir)),
        (suite.reuse_dir, _reuse_env(run_dir)),
    ):
        if os.path.isdir(source):
            shutil.copytree(source, destination, ignore=shutil.ignore_patterns(".spack-env"))


def _compilers_env(run_dir: str) -> str:
    return os.path.join(run_dir, "compilers")


def _reuse_env(run_dir: str) -> str:
    return os.path.join(run_dir, "reuse")


def lockfile_compilers(run_dir: str) -> List[spack.spec.Spec]:
    """Concrete compilers in the lockfile copied to the run directory, in the order of the roots
    of the environment. Empty if the suite has no compiler lockfile.
    """
    if not os.path.isdir(_compilers_env(run_dir)):
        return []
    return spack.environment.Environment(_compilers_env(run_dir)).concrete_roots()


def config_compilers(context: spack.context.SpackContext) -> List[spack.spec.Spec]:
    """Compilers declared as externals in the configuration. The solver runs each of them, which
    writes their output to the misc cache. Raises if the solver leaves one out.
    """
    _, rejected = spack.solver.asp.possible_compilers(context=context)
    if rejected:
        names = ", ".join(sorted(c.format("{name}{@version}") for c in rejected))
        raise SuiteError(
            "compilers in the suite configuration do not run on this host, or have no "
            f"detectable libc: {names}"
        )
    return spack.compilers.config.all_compilers_from(context.config, repo=context.repo)


def detect_compilers(context: spack.context.SpackContext) -> List[spack.spec.Spec]:
    """Detect the compilers in ``PATH`` and write them as externals to the suite scope, if the
    configuration declares none, as concretization does. Returns the detected compilers.
    """
    if spack.compilers.config.all_compilers_from(context.config, repo=context.repo):
        return []
    return spack.compilers.config.find_compilers(
        config=context.config, repo=context.repo, scope="suite"
    )


def lockfile_reuse_set(
    context: spack.context.SpackContext, run_dir: str
) -> Optional[List[spack.spec.Spec]]:
    """Nodes of the reuse lockfile copied to the run directory that the solver can reuse,
    dependencies first, so that the first k nodes are a reuse set closed under dependencies.
    None if the suite has no reuse lockfile.
    """
    if not os.path.isdir(_reuse_env(run_dir)):
        return None
    roots = spack.environment.Environment(_reuse_env(run_dir)).concrete_roots()
    nodes = spack.traverse.traverse_nodes(roots, order="post", key=spack.traverse.by_dag_hash)
    return _reusable(context, list(nodes))


def _reusable(
    context: spack.context.SpackContext, specs: List[spack.spec.Spec]
) -> List[spack.spec.Spec]:
    """Specs that the solver accepts for reuse, among those passed as argument."""
    solver = spack.solver.asp.Solver(context=context, specs_factory=reuse_factory(specs))
    accepted = {s.dag_hash() for s in solver.selector.reusable_specs([])}
    return [s for s in specs if s.dag_hash() in accepted]


def reuse_factory(specs: List[spack.spec.Spec]) -> SpecFiltersFactory:
    """Reuse source offering the specs passed as argument, which must include their own
    dependencies.
    """

    def factory(is_reusable, configuration) -> List[SpecFilter]:
        return [SpecFilter(lambda: specs, is_reusable)]

    return factory


def default_scopes() -> List[Tuple[ConfigScopePriority, spack.config.ConfigScope]]:
    """Scopes of Spack's defaults, with their priority."""
    return [
        (
            ConfigScopePriority.DEFAULTS,
            InternalConfigScope("_builtin", spack.config.CONFIG_DEFAULTS),
        ),
        (
            ConfigScopePriority.DEFAULTS,
            DirectoryConfigScope(*spack.config.CONFIGURATION_DEFAULTS_PATH),
        ),
    ]


def _configuration(
    suite: Suite, run_dir: str, builtin: str, benchmark_scope: Optional[Dict[str, Any]]
) -> spack.config.Configuration:
    config = spack.config.create_from(
        *default_scopes(),
        (ConfigScopePriority.CONFIG_FILES, DirectoryConfigScope("suite", suite.config_dir)),
    )
    if benchmark_scope:
        config.push_scope(
            InternalConfigScope("benchmark", benchmark_scope),
            priority=ConfigScopePriority.CONFIG_FILES,
        )
    run_scope = {
        "config": {
            "install_tree": {"root": os.path.join(run_dir, "store")},
            "misc_cache": os.path.join(run_dir, "misc-cache"),
        },
        "repos": {"builtin": {"destination": builtin}},
        "concretizer": {
            # Only the compilers passed to the solver by the worker, and externals, are reused.
            # The trailing colon replaces the sources of the suite scope instead of adding to them.
            "reuse": {"from:": []},
            "concretization_cache": {"enable": False},
            "timeout": 0,
        },
    }
    config.push_scope(
        InternalConfigScope("run", run_scope), priority=ConfigScopePriority.COMMAND_LINE
    )
    return config


def bind(
    suite: Suite, run_dir: str, builtin: str, benchmark_scope: Optional[Dict[str, Any]] = None
) -> spack.context.SpackContext:
    """Make the configuration of a worker, and the context derived from it, the process globals.

    The store and the misc cache are in ``run_dir``, recipes are read from the checkout of
    spack-packages in ``builtin``.
    """
    config = _configuration(suite, run_dir, builtin, benchmark_scope)
    spack.config.CONFIG = config
    context = spack.context.from_config(config)
    # Solver code that still reads process globals sees the same objects as the context
    spack.store.STORE = context.store
    spack.repo.PATH = context.repo
    spack.caches.MISC_CACHE = context.misc_cache
    spack.binary_distribution.BINARY_INDEX = context.binary_index
    return context


def warm_misc_cache(context: spack.context.SpackContext) -> None:
    """Write the repository indexes to the misc cache, so that samples only read them."""
    _ = context.repo.provider_index, context.repo.tag_index
    context.repo.get_patch_index()


def describe(context: spack.context.SpackContext, run_dir: str) -> Dict[str, Any]:
    """Inputs of the problem that come from the host, the checkout of the builtin repo and the
    suite. Raises if the compilers of the suite are not usable.
    """
    lockfile, config = lockfile_compilers(run_dir), config_compilers(context)
    for compiler in lockfile:
        if compiler.external:
            raise SuiteError(f"the compiler lockfile has an external root, {compiler}")
    if not lockfile and not config:
        raise SuiteError("the suite has no compiler lockfile and declares no compilers")
    builtin_repo = context.repo.get_repo("builtin").root
    commit, dirty = checkout_state(builtin_repo)
    reuse_set = lockfile_reuse_set(context, run_dir)

    # The host microarchitecture is in the problem even with generic target granularity
    platform = spack.platforms.host()
    return {
        "builtin": commit,
        "builtin_dirty": dirty,
        "builtin_repo": builtin_repo,
        "arch": f"{platform.name}-{platform.default_os}-{platform.default}",
        "scopes": [scope.name for scope in context.config.scopes.values()],
        "compilers": [c.format("{name}{@version}{/hash:7}") for c in lockfile + config],
        "lockfile_compilers": len(lockfile),
        "reuse_set": None if reuse_set is None else len(reuse_set),
    }


class Regenerated(NamedTuple):
    #: Lockfile written in the suite, relative to the suite directory
    lockfile: str
    roots: int
    specs: int


def regenerate(suite: Suite, run_dir: str, builtin: str) -> List[Regenerated]:
    """Concretize the environments of a suite in its configuration, reading recipes from the
    checkout passed as argument, and write their lockfiles in the suite once all are concretized.

    The compiler environment is concretized first, then the reuse environment with the compilers
    of the new lockfile offered for reuse. Binds the process globals like :func:`bind`.
    """
    copy_environments(suite, run_dir)
    context = bind(suite, run_dir, builtin)
    envs = []
    if os.path.isdir(suite.compilers_dir):
        envs.append((_concretize_env(_compilers_env(run_dir)), suite.compilers_dir))
        compilers = {"type": "environment", "path": _compilers_env(run_dir)}
        context.config.push_scope(
            InternalConfigScope("regenerate", {"concretizer": {"reuse": {"from": [compilers]}}}),
            priority=ConfigScopePriority.COMMAND_LINE,
        )
    if os.path.isdir(suite.reuse_dir):
        envs.append((_concretize_env(_reuse_env(run_dir)), suite.reuse_dir))

    result = []
    for env, destination in envs:
        lockfile = os.path.join(destination, "spack.lock")
        shutil.copyfile(env.lock_path, lockfile)
        result.append(
            Regenerated(
                os.path.relpath(lockfile, suite.path),
                len(env.concrete_roots()),
                len(env.all_specs()),
            )
        )
    return result


def _concretize_env(env_dir: str) -> spack.environment.Environment:
    env = spack.environment.Environment(env_dir)
    with env.manifest.use_config():
        env.concretize(force=True)
        env.write()
    return env
