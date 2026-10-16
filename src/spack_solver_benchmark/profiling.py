# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Profiles of the main thread, sampled by a thread of the same process.

A profile maps each sampled stack to the seconds attributed to it. A stack is a tuple of frames
from the outermost to the innermost, each formatted as ``function (file:line)``, where ``file`` is
relative to the entry of ``sys.path`` it is found in, and ``line`` is the first line of the
function.
"""

import os
import sys
import threading
import time
import types
from typing import Any, Dict, List, Optional, Tuple

#: Seconds between two readings of the stack
INTERVAL = 0.01

Profile = Dict[Tuple[str, ...], float]


class StackSampler:
    """Samples the stack of the thread entering the context, until it exits the context.

    Every ``INTERVAL`` seconds a thread reads the stack, and attributes to it the time since the
    previous reading. The thread reads the stack only when it holds the GIL, so time spent in C
    code that releases the GIL is attributed to the Python frame calling it.
    """

    def __init__(self, interval: float = INTERVAL) -> None:
        self.interval = interval
        self.profile: Profile = {}
        self._names: Dict[types.CodeType, str] = {}
        self._roots = sorted((os.path.join(p, "") for p in sys.path if p), key=len, reverse=True)

    def __enter__(self) -> "StackSampler":
        self._target = threading.get_ident()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join()

    def _run(self) -> None:
        last = time.perf_counter()
        while not self._stop.wait(self.interval):
            frame = sys._current_frames().get(self._target)
            now = time.perf_counter()
            if frame is not None:
                stack = self._stack(frame)
                self.profile[stack] = self.profile.get(stack, 0.0) + now - last
            last = now

    def _stack(self, frame: Optional[types.FrameType]) -> Tuple[str, ...]:
        names = []
        while frame is not None:
            code = frame.f_code
            name = self._names.get(code)
            if name is None:
                name = self._names[code] = (
                    f"{code.co_name} ({self._file(code)}:{code.co_firstlineno})"
                )
            names.append(name)
            frame = frame.f_back
        return tuple(reversed(names))

    def _file(self, code: types.CodeType) -> str:
        for root in self._roots:
            if code.co_filename.startswith(root):
                return os.path.relpath(code.co_filename, root)
        return code.co_filename


def to_json(profile: Profile) -> Dict[str, Any]:
    """A profile as a list of distinct frames, and each stack as indices in it with its seconds."""
    index: Dict[str, int] = {}
    stacks = [
        [[index.setdefault(frame, len(index)) for frame in stack], seconds]
        for stack, seconds in profile.items()
    ]
    return {"frames": list(index), "stacks": stacks}


def from_json(data: Dict[str, Any]) -> Profile:
    """Inverse of :func:`to_json`."""
    frames: List[str] = data["frames"]
    return {tuple(frames[i] for i in stack): seconds for stack, seconds in data["stacks"]}
