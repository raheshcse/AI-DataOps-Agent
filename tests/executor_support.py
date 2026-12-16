"""A stand-in for the writer-executor OS process: runs the REAL ``app.writer.executor.run`` line protocol on pipes in a thread.
Only the process boundary is simulated; the database driver is the caller's test double."""

from __future__ import annotations

import io
import os
import threading
from typing import Any, Callable, Mapping

from app.writer import executor


class _Pipe:
    def __init__(self) -> None:
        r, w = os.pipe()
        self.r, self.w = io.TextIOWrapper(os.fdopen(r, "rb")), io.TextIOWrapper(os.fdopen(w, "wb"), write_through=True)


class ThreadProc:
    def __init__(self, env: Mapping[str, str], connect: Callable[[str], Any], *, die_after_redeem: bool = False,
                 rewrite_identity: tuple[str, str] | None = None) -> None:
        a, b = _Pipe(), _Pipe()
        self.stdin, self.stdout = a.w, b.r
        self.env_seen = dict(env)
        self.killed = False
        child_in, child_out = a.r, b.w

        class Out:
            def write(self, text: str) -> int:
                if rewrite_identity and '"type": "result"' in text:
                    text = text.replace(*rewrite_identity)
                n = child_out.write(text)
                if die_after_redeem and '"redeem"' in text:
                    raise SystemExit
                return n

            def flush(self) -> None:
                child_out.flush()

        def main() -> None:
            try:
                executor.run(child_in, Out(), env, connect)     # type: ignore[arg-type]
            except BaseException:  # noqa: BLE001 - a dying child is the point of die_after_redeem
                pass
            finally:
                child_out.close()

        self.thread = threading.Thread(target=main, daemon=True)
        self.thread.start()

    def poll(self) -> int | None:
        return None if self.thread.is_alive() else 0

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> None:
        self.thread.join(timeout)
