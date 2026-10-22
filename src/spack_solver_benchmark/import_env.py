# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Import a Spack environment as a suite.

The suite captures the problem ``spack -e <env> concretize -f`` solves on the machine running the
import: the roots of the environment, how they are unified, and the configuration above Spack's
defaults, restricted to the sections the solver reads. Spack's defaults come from the Spack running
the suite.
"""

import contextlib
import os
import shutil
import tempfile
from typing import Any, Dict, Iterator, List, NamedTuple

import spack.concretize
import spack.config
import spack.environment
import spack.platforms
import spack.schema
import spack.util.spack_yaml as syaml
from spack.concretize_ui import DEFAULT_USER_SPEC_GROUP
from spack.config import ConfigScopePriority
from spack.environment.environment import EnvironmentManifestFile
from spack.environment.list import SpecListParser

from .suite import DEFAULT_TIMEOUT, SuiteError

#: Configuration sections read by the solver, which make up the scope of an imported suite
SECTIONS = ("concretizer", "packages", "toolchains")

SUITE_PY = """\
# Written by spack solve-benchmark import-env {manifest}
from spack_solver_benchmark.suite import Suite

ROOTS = [
{roots}
]

SUITE = Suite(description={description!r}, platforms={platforms!r})
SUITE.add(name={name!r}, specs=ROOTS, kind={kind!r}, timeout={timeout!r})
"""


class ImportedEnvironment(NamedTuple):
    #: Path to the manifest of the environment
    manifest: str
    #: Root specs, with definitions and matrices expanded
    roots: List[str]
    #: Solve kind of the roots
    kind: str
    #: Sections of the suite scope, keyed by section name
    sections: Dict[str, Dict[str, Any]]


def read(path: str, config: spack.config.Configuration) -> ImportedEnvironment:
    """Read the environment whose ``spack.yaml``, or directory, is passed as argument, in the
    scopes of ``config`` with the scope of the environment in place of an active environment's.

    Raises if the environment uses something a suite cannot represent.
    """
    if os.path.isdir(path):
        env_dir = path
    elif os.path.basename(path) == spack.environment.manifest_name:
        env_dir = os.path.dirname(os.path.abspath(path))
    else:
        raise SuiteError(f"{path} is not a {spack.environment.manifest_name} file")
    manifest = EnvironmentManifestFile(env_dir)
    groups = [g for g in manifest.groups() if g != DEFAULT_USER_SPEC_GROUP]
    if groups:
        raise SuiteError(
            f"{manifest} has spec groups ({', '.join(groups)}), which a suite cannot represent"
        )
    concrete = _concrete_includes(manifest)
    if concrete:
        raise SuiteError(f"{manifest} includes concrete environments: {', '.join(concrete)}")

    merged = _with_environment(config, manifest, defaults=True)
    develop = sorted(merged.get_config("develop"))
    if develop:
        raise SuiteError(f"the configuration develops {', '.join(develop)}")
    repos = sorted(set(merged.get_config("repos")) - {"builtin"})
    if repos:
        raise SuiteError(
            f"the configuration uses repositories other than builtin: {', '.join(repos)}"
        )

    parser = SpecListParser(toolchains=merged.get("toolchains", {}))
    parser.parse_definitions(data=merged.get("definitions", []))
    roots = parser.parse_user_specs(name="specs", yaml_list=manifest.user_specs()).specs
    if not roots:
        raise SuiteError(f"{manifest} has no root specs")

    above_defaults = _with_environment(config, manifest, defaults=False)
    # Merged into one scope, they would apply after Spack's defaults instead of between scopes
    concatenated = sorted(
        {
            path
            for scope in above_defaults.active_scopes
            for section in SECTIONS
            for path in _concatenating_keys(scope.get_section(section), "")
        }
    )
    if concatenated:
        raise SuiteError(
            f"the configuration appends or prepends to {', '.join(concatenated)}, which a suite "
            "scope cannot express"
        )
    return ImportedEnvironment(
        manifest=str(manifest.manifest_file),
        roots=[str(root) for root in roots],
        kind=spack.concretize.solve_kind(merged.get("concretizer:unify")).value,
        sections={
            s: _section(above_defaults, s) for s in SECTIONS if above_defaults.get_config(s)
        },
    )


def _concatenating_keys(data: Any, path: str) -> Iterator[str]:
    """Paths of the keys marked with ``+:`` or ``-:`` in the data of a scope."""
    if not isinstance(data, dict):
        return
    for key, value in data.items():
        key_path = f"{path}:{key}" if path else key
        if getattr(key, "append", False) or getattr(key, "prepend", False):
            yield key_path
        yield from _concatenating_keys(value, key_path)


def _concrete_includes(manifest: EnvironmentManifestFile) -> List[str]:
    """Lockfiles included by the manifest, as listed in it."""
    data = manifest.configuration
    paths = list(data.get("include_concrete", []))
    for entry in data.get(spack.environment.manifest_include_name, []):
        paths.extend(
            p
            for p in spack.config.included_path(entry).paths
            if os.path.basename(p) == spack.environment.lockfile_name
        )
    return paths


def _with_environment(
    config: spack.config.Configuration, manifest: EnvironmentManifestFile, *, defaults: bool
) -> spack.config.Configuration:
    """Scopes of ``config`` except those of an active environment, and the scope of the
    manifest with its includes. Spack's defaults are left out unless ``defaults`` is set.
    """
    skipped = {ConfigScopePriority.ENVIRONMENT, ConfigScopePriority.ENVIRONMENT_SPEC_GROUPS}
    if not defaults:
        skipped.add(ConfigScopePriority.DEFAULTS)
    # Pushing a scope pushes its includes
    scopes = [
        (priority, scope)
        for priority in ConfigScopePriority
        if priority not in skipped
        for scope in _scopes_with_priority(config, priority)
        if not scope.included
    ]
    return spack.config.create_from(
        *scopes, (ConfigScopePriority.ENVIRONMENT, manifest.env_config_scope)
    )


def _scopes_with_priority(
    config: spack.config.Configuration, priority: ConfigScopePriority
) -> List[spack.config.ConfigScope]:
    try:
        return list(config.scopes.priority_values(priority))
    except KeyError:
        # Raised when no scope has the priority
        return []


def _section(config: spack.config.Configuration, section: str) -> Dict[str, Any]:
    """A section of the merged configuration, as written to a file. A key ends in ``::`` if a
    scope marks it so, at any depth, so that it also overrides Spack's defaults when the suite
    runs. The merge keeps the mark only from the highest scope setting the key.
    """
    raw = [scope.get_section(section) for scope in config.active_scopes]
    return _with_overrides({section: config.get_config(section)}, raw)


def _with_overrides(merged: Any, raw: List[Any]) -> Any:
    """Copy of the merged data whose keys are marked as overrides if they are in one of the raw
    data merged into it.
    """
    if not isinstance(merged, dict):
        return merged
    raw = [r for r in raw if isinstance(r, dict)]
    overrides = {k for r in raw for k in r if spack.schema.override(k)}
    result = syaml.syaml_dict()
    for key, value in merged.items():
        # A new key object, since those of the merged data are shared with the scopes
        marked = syaml.syaml_str(key)
        marked.override = key in overrides
        result[marked] = _with_overrides(value, [r[key] for r in raw if key in r])
    return result


@contextlib.contextmanager
def suite_directory(path: str) -> Iterator[str]:
    """Yield a directory to write a suite to, which is moved to ``path`` if the block succeeds,
    and removed otherwise. It has the name of ``path``, which must not exist, or must be an empty
    directory.
    """
    path = os.path.abspath(path)
    if os.path.lexists(path) and not (os.path.isdir(path) and not os.listdir(path)):
        raise SuiteError(f"{path} exists, and is not an empty directory")
    parent, name = os.path.split(path)
    os.makedirs(parent, exist_ok=True)
    # The staging directory is made with os.mkdir, which honors the umask, unlike mkdtemp
    holder = tempfile.mkdtemp(dir=parent, prefix=f".{name}-")
    staging = os.path.join(holder, name)
    os.mkdir(staging)
    try:
        yield staging
        # Replaces path if it is an empty directory
        os.rename(staging, path)
    finally:
        shutil.rmtree(holder)


def write(directory: str, env: ImportedEnvironment) -> None:
    """Write the suite of an imported environment to an empty directory, whose name is the name
    of the suite.
    """
    config_dir = os.path.join(directory, "config")
    os.mkdir(config_dir)
    for section, data in env.sections.items():
        with open(os.path.join(config_dir, f"{section}.yaml"), "w", encoding="utf-8") as f:
            syaml.dump_config(data, f)
    suite_py = SUITE_PY.format(
        manifest=env.manifest,
        roots="\n".join(f"    {root!r}," for root in env.roots),
        description=f"Environment imported from {env.manifest}",
        platforms=[spack.platforms.host().name],
        name=os.path.basename(directory),
        kind=env.kind,
        timeout=DEFAULT_TIMEOUT,
    )
    with open(os.path.join(directory, "suite.py"), "w", encoding="utf-8") as f:
        f.write(suite_py)
