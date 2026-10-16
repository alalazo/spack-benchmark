# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import time

from spack_solver_benchmark.profiling import StackSampler, from_json, to_json


def spin(seconds):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        pass


def sleep(seconds):
    time.sleep(seconds)


def seconds_under(profile, function):
    """Seconds of the stacks with a frame of the function."""
    frame = f"{function.__name__} ("
    suffix = f":{function.__code__.co_firstlineno})"
    return sum(
        seconds
        for stack, seconds in profile.items()
        if any(f.startswith(frame) and f.endswith(suffix) for f in stack)
    )


def test_profile_has_the_time_of_python_code_and_of_c_calls_releasing_the_gil():
    with StackSampler() as sampler:
        spin(0.3)
        sleep(0.3)
    assert 0.25 < seconds_under(sampler.profile, spin) < 0.35
    assert 0.25 < seconds_under(sampler.profile, sleep) < 0.35


def test_profile_round_trips_through_json():
    profile = {("main (a.py:1)", "work (a.py:5)"): 0.5, ("main (a.py:1)",): 0.25}
    data = to_json(profile)
    assert data["frames"] == ["main (a.py:1)", "work (a.py:5)"]
    assert from_json(data) == profile
