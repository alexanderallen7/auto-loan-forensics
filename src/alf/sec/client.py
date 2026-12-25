"""Polite access to sec.gov.

One limiter covers every thread and every process on the machine: each request books the next free
time slot in a small database file, so two commands running side by side still stay under the limit
together.
"""
from __future__ import annotations

import re
import sqlite3
import threading
import time
from pathlib import Path

import requests

from .. import config

BASE = "https://www.sec.gov/Archives/"
RETRY_STATUS = {429, 500, 502, 503, 504}


class Limiter:
    def __init__(self, path: Path | None = None, per_second: float = config.SEC_REQUESTS_PER_SECOND,
                 clock=time.time, sleep=time.sleep):
        self.path = Path(path or config.DATA / "sec_slots.db")
        self.gap = 1.0 / per_second
        self.clock, self.sleep = clock, sleep
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._open() as db:
            db.execute("CREATE TABLE IF NOT EXISTS slot (id INTEGER PRIMARY KEY CHECK (id = 1), next_at REAL)")
            db.execute("INSERT OR IGNORE INTO slot VALUES (1, 0)")

    def _open(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=120, isolation_level=None)

    def pause(self, seconds: float) -> None:
        """Nobody asks for anything until this many seconds from now. Refusals come in groups, so a
        second one does not add to the first."""
        db = self._open()
        try:
            db.execute("UPDATE slot SET next_at = max(next_at, ?)", (self.clock() + seconds,))
        finally:
            db.close()

    def book(self) -> float:
        """Reserve the next slot and return its time."""
        db = self._open()
        try:
            db.execute("BEGIN IMMEDIATE")
            booked = db.execute("SELECT next_at FROM slot").fetchone()[0]
            at = max(self.clock(), booked)
            if booked - self.clock() > 3600:      # a clock change, not a queue
                at = self.clock()
            db.execute("UPDATE slot SET next_at = ?", (at + self.gap,))
            db.execute("COMMIT")
        finally:
            db.close()
        return at

    def wait(self) -> None:
        delay = self.book() - self.clock()
        if delay > 0:
            self.sleep(delay)


def _note(r) -> None:
    """Keep what the server said when it refused, so the cause can be looked up."""
    path = config.DATA / "logs" / "sec_refusals.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    said = " ".join(re.sub(r"<[^>]+>", " ", r.text[:3000]).split())[:300]
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {r.status_code} {r.url} {said}\n")


class NotFound(Exception):
    """The SEC has no file at this address."""


class Client:
    def __init__(self, contact: str | None = None, limiter: Limiter | None = None, session_factory=requests.Session):
        self.contact = contact or config.sec_contact()
        self.limiter = limiter or Limiter()
        self._local = threading.local()
        self._factory = session_factory

    @property
    def headers(self) -> dict[str, str]:
        return {"User-Agent": f"auto-loan-forensics {self.contact}", "Accept-Encoding": "gzip, deflate"}

    def _session(self):
        if not hasattr(self._local, "session"):
            self._local.session = self._factory()
        return self._local.session

    def head(self, path: str, stop: tuple[bytes, ...], limit: int) -> bytes:
        """The start of a file, up to the first of some markers or `limit` bytes. The rest is never
        downloaded."""
        def read(r) -> bytes:
            body = bytearray()
            for chunk in r.iter_content(1 << 16):
                start = max(0, len(body) - 64)
                body += chunk
                cut = min((i for i in (body.find(m, start) for m in stop) if i >= 0), default=-1)
                if cut >= 0 or len(body) >= limit:
                    r.close()
                    return bytes(body[:cut] if cut >= 0 else body[:limit])
            return bytes(body)
        return self.get(path, reader=read)

    def get(self, path: str, byte_range: tuple[int, int] | int | None = None, tries: int = 6,
            timeout: int = 180, reader=None):
        """GET one address under /Archives/. `byte_range` is (first, last), or a negative count of
        bytes from the end of the file. With a `reader`, the answer is streamed to it and its result
        is returned."""
        url = path if path.startswith("https://") else BASE + path.lstrip("/")
        headers = self.headers
        if isinstance(byte_range, int):
            headers["Range"] = f"bytes={byte_range}"
        elif byte_range:
            headers["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
        if byte_range is not None:
            headers["Accept-Encoding"] = "identity"
        problem: Exception | None = None
        for attempt in range(tries):
            self.limiter.wait()
            try:
                r = self._session().get(url, headers=headers, timeout=timeout, **({"stream": True} if reader else {}))
                if reader and r.status_code == 200:
                    return reader(r)
            except requests.RequestException as err:
                problem = err
                time.sleep(min(60, 2 ** attempt))
                continue
            if r.status_code in (200, 206):
                if byte_range is not None and r.status_code == 200 and len(r.content) > 50_000_000:
                    raise RuntimeError(f"the server ignored the byte range for {url}")
                return r
            if r.status_code == 404 or (r.status_code == 403 and "/full-index/" in url and b"<Code>AccessDenied</Code>" in r.content):
                raise NotFound(url)               # 404 for a filing that isn't there, and that 403 for a quarter's index
            problem = RuntimeError(f"{r.status_code} for {url}")
            if r.status_code in (403, 429):       # told to slow down: everyone pauses, longer each time
                self.limiter.pause(60.0 * (attempt + 1))
                _note(r)
            elif r.status_code not in RETRY_STATUS:
                break
            time.sleep(min(60, 2 ** attempt))
        raise problem or RuntimeError(f"no answer for {url}")
