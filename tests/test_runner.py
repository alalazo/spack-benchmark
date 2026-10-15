# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import os
import time

from spack_solver_benchmark.runner import Task, run


def double(x):
    return 2 * x


def sleep(seconds):
    time.sleep(seconds)


def fail(message):
    raise ValueError(message)


def exit_with(code):
    os._exit(code)


def outcomes(*tasks, nprocess=1):
    return {o.key: o for o in run(tasks, nprocess=nprocess)}


def test_return_value_of_target():
    result = outcomes(Task("a", double, 21, timeout=60), Task("b", double, 2, timeout=60))
    assert {k: (o.status, o.value) for k, o in result.items()} == {
        "a": ("done", 42),
        "b": ("done", 4),
    }


def test_timeout_stops_only_the_task_exceeding_it():
    result = outcomes(
        Task("slow", sleep, 60, timeout=0.5), Task("fast", double, 1, timeout=60), nprocess=2
    )
    assert result["slow"].status == "timeout"
    assert result["slow"].elapsed < 30
    assert (result["fast"].status, result["fast"].value) == ("done", 2)


def test_exception_in_target():
    result = outcomes(Task("a", fail, "unsatisfiable", timeout=60))
    assert result["a"].status == "error"
    assert result["a"].value == "ValueError: unsatisfiable"


def test_process_exiting_without_a_result():
    result = outcomes(Task("a", exit_with, 3, timeout=60))
    assert (result["a"].status, result["a"].value) == ("crashed", 3)
