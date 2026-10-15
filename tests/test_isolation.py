# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import pytest

import spack.util.git

from spack_solver_benchmark.isolation import checkout_dir, checkout_state
from spack_solver_benchmark.suite import SuiteError


@pytest.fixture
def checkout(tmp_path):
    """A git checkout with one committed file under ``repos/``."""
    git = spack.util.git.git(required=True)
    (tmp_path / "repos").mkdir()
    (tmp_path / "repos" / "package.py").write_text("x = 1\n")
    git("-C", str(tmp_path), "init", "-q")
    git("-C", str(tmp_path), "add", ".")
    git(
        "-C",
        str(tmp_path),
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-q",
        "-m",
        "initial",
    )
    head = git("-C", str(tmp_path), "rev-parse", "HEAD", output=str).strip()
    return tmp_path, head


def test_checkout_state(checkout):
    root, head = checkout
    repos = str(root / "repos")
    assert checkout_state(repos) == (head, False)

    # Files outside the directory do not make it dirty
    (root / "notes.md").write_text("notes\n")
    assert checkout_state(repos) == (head, False)

    (root / "repos" / "new.py").write_text("y = 1\n")
    assert checkout_state(repos) == (head, True)


def test_checkout_dir(checkout, tmp_path_factory):
    root, _ = checkout
    assert checkout_dir(str(root)) == str(root)
    not_a_checkout = tmp_path_factory.mktemp("empty")
    with pytest.raises(SuiteError, match="is not a git checkout"):
        checkout_dir(str(not_a_checkout))
