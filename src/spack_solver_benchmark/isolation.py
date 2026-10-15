# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Hermetic configuration for the processes running a suite.

The configuration of a worker is made of Spack's defaults, the suite scope and a run scope. Site,
system and user scopes are never read, so the problem solved by a benchmark does not depend on
how Spack is configured on the machine running it, except for the checkout of the builtin
repository, whose commit is recorded in the results.
"""

import os
import shutil
from typing import Any, Dict, List, Tuple

import spack.binary_distribution
import spack.caches
import spack.config
import spack.context
import spack.environment
import spack.platforms
import spack.repo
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
    if not os.path.exists(os.path.join(path, ".git")):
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


def copy_compilers(suite: Suite, run_dir: str) -> None:
    """Copy the compiler environment of the suite to the run directory, since reading an
    environment writes a lock file next to it.
    """
    shutil.copytree(
        suite.compilers_dir, _compilers_env(run_dir), ignore=shutil.ignore_patterns(".spack-env")
    )


def _compilers_env(run_dir: str) -> str:
    return os.path.join(run_dir, "compilers")


def lockfile_compilers(run_dir: str) -> List[spack.spec.Spec]:
    """Concrete compilers in the lockfile copied to the run directory, in the order of the roots
    of the environment.
    """
    return spack.environment.Environment(_compilers_env(run_dir)).concrete_roots()


def compilers_factory(compilers: List[spack.spec.Spec]) -> SpecFiltersFactory:
    """Reuse source offering the compilers passed as argument, and their dependencies."""

    def factory(is_reusable, configuration) -> List[SpecFilter]:
        return [SpecFilter(lambda: list(spack.traverse.traverse_nodes(compilers)), is_reusable)]

    return factory


def _configuration(suite: Suite, run_dir: str, builtin: str) -> spack.config.Configuration:
    config = spack.config.create_from(
        (
            ConfigScopePriority.DEFAULTS,
            InternalConfigScope("_builtin", spack.config.CONFIG_DEFAULTS),
        ),
        (
            ConfigScopePriority.DEFAULTS,
            DirectoryConfigScope(*spack.config.CONFIGURATION_DEFAULTS_PATH),
        ),
        (ConfigScopePriority.CONFIG_FILES, DirectoryConfigScope("suite", suite.config_dir)),
    )
    run_scope = {
        "config": {
            "install_tree": {"root": os.path.join(run_dir, "store")},
            "misc_cache": os.path.join(run_dir, "misc-cache"),
        },
        "repos": {"builtin": {"destination": builtin}},
        "concretizer": {
            # Only the compilers passed to the solver by the worker, and externals, are reused
            "reuse": {"from": []},
            "concretization_cache": {"enable": False},
            "timeout": 0,
        },
    }
    config.push_scope(
        InternalConfigScope("run", run_scope), priority=ConfigScopePriority.COMMAND_LINE
    )
    return config


def bind(suite: Suite, run_dir: str, builtin: str) -> spack.context.SpackContext:
    """Make the configuration of a worker, and the context derived from it, the process globals.

    The store and the misc cache are in ``run_dir``, recipes are read from the checkout of
    spack-packages in ``builtin``.
    """
    config = _configuration(suite, run_dir, builtin)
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
    compiler lockfile.
    """
    builtin_repo = context.repo.get_repo("builtin").root
    commit, dirty = checkout_state(builtin_repo)
    compilers = lockfile_compilers(run_dir)
    for compiler in compilers:
        if compiler.external:
            raise SuiteError(f"the compiler lockfile has an external root, {compiler}")

    # The host microarchitecture is in the problem even with generic target granularity
    platform = spack.platforms.host()
    return {
        "builtin": commit,
        "builtin_dirty": dirty,
        "builtin_repo": builtin_repo,
        "arch": f"{platform.name}-{platform.default_os}-{platform.default}",
        "scopes": [scope.name for scope in context.config.scopes.values()],
        "compilers": [c.format("{name}{@version}{/hash:7}") for c in compilers],
    }
