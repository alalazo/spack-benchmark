# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Run tasks in their own process, with a timeout each.

Processes are started from a forkserver, so each task starts from a fresh interpreter that has
imported only the modules passed as ``preload``. Targets are pickled by reference, so they must be
importable by name in that interpreter. The output of a task is discarded: what the parent needs
must be in the return value of its target.
"""

import collections
import multiprocessing
import multiprocessing.connection
import os
import time
import traceback
from typing import Any, Callable, Dict, Iterable, Iterator, NamedTuple, Sequence, Tuple

#: Seconds to wait for a terminated process to exit, before killing it
TERMINATE_GRACE = 5.0


class TaskError(Exception):
    """Raised when the target passed to :func:`call` fails."""


class Task(NamedTuple):
    #: Returned in the outcome, to identify the task
    key: Any
    #: Called with ``payload`` in the child process
    target: Callable[[Any], Any]
    payload: Any
    #: Seconds after which the process is stopped
    timeout: float


class Outcome(NamedTuple):
    key: Any
    #: One of "done", "error", "timeout", "crashed"
    status: str
    #: Return value of the target if done, the exception if error, the exit code if crashed
    value: Any
    #: Wall time from process start to outcome, in seconds
    elapsed: float


def _child(target: Callable[[Any], Any], payload: Any, conn) -> None:
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)
    os.close(devnull)
    try:
        message: Tuple[str, Any] = ("done", target(payload))
    except Exception as e:
        message = ("error", "".join(traceback.format_exception_only(type(e), e)).strip())
    conn.send(message)
    conn.close()


def _stop(process: multiprocessing.process.BaseProcess) -> None:
    process.terminate()
    process.join(TERMINATE_GRACE)
    if process.is_alive():
        process.kill()
        process.join()


def _start(
    context: Any, target: Callable[[Any], Any], payload: Any, *, daemon: bool
) -> Tuple[multiprocessing.connection.Connection, multiprocessing.process.BaseProcess]:
    reader, writer = context.Pipe(duplex=False)
    process = context.Process(target=_child, args=(target, payload, writer), daemon=daemon)
    process.start()
    # The reader gets EOF if the child exits without sending
    writer.close()
    return reader, process


def _receive(
    reader: multiprocessing.connection.Connection, process: multiprocessing.process.BaseProcess
) -> Tuple[str, Any]:
    """Status and value sent by a child, once it exited. A child that exits without sending
    crashed, and its value is the exit code.
    """
    try:
        message = reader.recv()
    except EOFError:
        message = None
    finally:
        reader.close()
    process.join()
    return message or ("crashed", process.exitcode)


def run(tasks: Iterable[Task], *, nprocess: int, preload: Sequence[str] = ()) -> Iterator[Outcome]:
    """Run each task in its own process, at most ``nprocess`` at a time, and yield outcomes as
    they complete.
    """
    context = multiprocessing.get_context("forkserver")
    context.set_forkserver_preload(list(preload))
    pending = collections.deque(tasks)
    running: Dict[Any, Tuple[Task, multiprocessing.process.BaseProcess, float]] = {}

    try:
        while pending or running:
            while pending and len(running) < nprocess:
                task = pending.popleft()
                reader, process = _start(context, task.target, task.payload, daemon=True)
                running[reader] = (task, process, time.monotonic())

            deadline = min(start + task.timeout for task, _, start in running.values())
            ready = multiprocessing.connection.wait(
                list(running), timeout=max(0.0, deadline - time.monotonic())
            )
            for reader in ready:
                task, process, start = running.pop(reader)
                status, value = _receive(reader, process)
                yield Outcome(task.key, status, value, time.monotonic() - start)

            now = time.monotonic()
            for reader, (task, process, start) in list(running.items()):
                if now - start >= task.timeout:
                    del running[reader]
                    _stop(process)
                    reader.close()
                    yield Outcome(task.key, "timeout", None, now - start)
    finally:
        for reader, (_, process, _) in running.items():
            _stop(process)
            reader.close()


def call(target: Callable[[Any], Any], payload: Any) -> Any:
    """Call a target in its own process with no timeout, and return its value.

    The process is not a daemon, so the target can start processes of its own. Raises
    :class:`TaskError` if the target raises, or if the process exits without a result.
    """
    reader, process = _start(
        multiprocessing.get_context("forkserver"), target, payload, daemon=False
    )
    try:
        status, value = _receive(reader, process)
    except BaseException:
        _stop(process)
        raise
    if status == "crashed":
        raise TaskError(f"the process exited with code {value}")
    if status == "error":
        raise TaskError(value)
    return value
