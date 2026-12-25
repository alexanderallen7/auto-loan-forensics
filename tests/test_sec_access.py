"""Staying under the SEC's limit, and taking one file out of a remote zip. Nothing here goes online."""
from __future__ import annotations

import random
import re
import zipfile

import pytest

from alf import config
from alf.sec import zipread
from alf.sec.client import Client, Limiter, NotFound

from made_up import loan_xml, record, zipped


class Clock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def test_requests_are_spaced_out_even_across_two_limiters(tmp_path):
    clock = Clock()
    one = Limiter(tmp_path / "slots.db", per_second=8, clock=clock.time, sleep=clock.sleep)
    two = Limiter(tmp_path / "slots.db", per_second=8, clock=clock.time, sleep=clock.sleep)    # another process
    times = []
    for i in range(40):
        (one if i % 2 else two).wait()
        times.append(clock.now)
    for first in range(len(times) - 8):
        assert times[first + 8] - times[first] >= 1.0 - 1e-6            # never a ninth inside a second


def test_refusals_that_come_together_cause_one_pause(tmp_path):
    clock = Clock()
    limiters = [Limiter(tmp_path / "slots.db", per_second=8, clock=clock.time, sleep=clock.sleep) for _ in range(4)]
    limiters[0].wait()
    start = clock.now
    for limiter in limiters:
        limiter.pause(60)
    limiters[1].wait()
    assert clock.now - start == pytest.approx(60)
    limiters[2].wait()
    assert clock.now - start < 61


def test_the_configured_rate_is_below_eight():
    assert config.SEC_REQUESTS_PER_SECOND < 8


class Reply:
    def __init__(self, status, content=b"", headers=None):
        self.status_code, self.content, self.headers = status, content, headers or {}
        self.url, self.text = "https://www.sec.gov/x", content.decode("latin-1")

    def iter_content(self, size):
        return (self.content[i:i + size] for i in range(0, len(self.content), size))

    def close(self):
        pass


# What the SEC sent on December 25, 2026, with a 403, for the index of a quarter that had not begun.
NO_INDEX = b'<?xml version="1.0" encoding="UTF-8"?>\n<Error><Code>AccessDenied</Code><Message>Access Denied</Message><RequestId>A1</RequestId><HostId>B2</HostId></Error>'


class Server:
    """A pretend sec.gov with byte ranges, which fails the first `trouble` requests. A file is found by its whole
    address under /Archives/, or by its name alone. Like the real one, it says 404 for a filing it doesn't have and
    403 for an index it doesn't have."""

    def __init__(self, files, trouble=()):
        self.files, self.trouble, self.asked = files, list(trouble), []

    def get(self, url, headers=None, timeout=None, stream=False):
        self.asked.append((url, headers))
        if self.trouble:
            return Reply(self.trouble.pop(0))
        body = self.files.get(url.split("/Archives/")[-1], self.files.get(url.rsplit("/", 1)[1]))
        if body is None:
            return Reply(403, NO_INDEX) if "/full-index/" in url else Reply(404)
        want = re.fullmatch(r"bytes=(\d*)-(\d+)", (headers or {}).get("Range", ""))
        if not want:
            return Reply(200, body)
        first = max(0, len(body) - int(want[2])) if want[1] == "" else int(want[1])
        last = len(body) - 1 if want[1] == "" else min(int(want[2]), len(body) - 1)
        return Reply(206, body[first:last + 1], {"Content-Range": f"bytes {first}-{last}/{len(body)}"})


@pytest.fixture
def quiet(monkeypatch, tmp_path):
    monkeypatch.setattr("alf.sec.client.time.sleep", lambda s: None)
    return Limiter(tmp_path / "slots.db", per_second=1e6)


def client(server, limiter):
    return Client(contact="someone@example.com", limiter=limiter, session_factory=lambda: server)


def test_every_request_names_a_contact(quiet):
    server = Server({"a.txt": b"hello"})
    assert client(server, quiet).get("edgar/a.txt").content == b"hello"
    assert "someone@example.com" in server.asked[0][1]["User-Agent"]


def test_no_contact_means_no_request(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.delenv("SEC_CONTACT", raising=False)
    monkeypatch.setattr(config, "_saved", lambda name: None)
    with pytest.raises(RuntimeError, match="SEC_CONTACT"):
        Client()


def test_a_refusal_is_noted_and_everyone_waits(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    clock = Clock()
    monkeypatch.setattr("alf.sec.client.time.sleep", lambda s: None)
    server = Server({"a.txt": b"ok"}, trouble=[429])
    limiter = Limiter(tmp_path / "slots.db", per_second=8, clock=clock.time, sleep=clock.sleep)
    before = clock.now
    assert client(server, limiter).get("edgar/a.txt").content == b"ok"
    assert clock.now - before >= 60 and " 429 " in (tmp_path / "logs" / "sec_refusals.log").read_text(encoding="utf-8")


def test_an_index_that_is_not_there_is_not_a_refusal(tmp_path, monkeypatch):
    """Both come with a 403. Only a refusal is waited out and asked again."""
    clock, path = Clock(), "edgar/full-index/2027/QTR1/form.idx"
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr("alf.sec.client.time.sleep", lambda s: None)
    limiter = Limiter(tmp_path / "slots.db", per_second=8, clock=clock.time, sleep=clock.sleep)
    server, before = Server({}), clock.now
    with pytest.raises(NotFound):
        client(server, limiter).get(path)
    assert len(server.asked) == 1 and clock.now - before < 1
    server = Server({path: b"ok"}, trouble=[403])
    assert client(server, limiter).get(path).content == b"ok" and clock.now - before >= 60


def test_a_502_is_tried_again_and_a_404_is_not(quiet):
    server = Server({"a.txt": b"ok"}, trouble=[502, 503])
    assert client(server, quiet).get("edgar/a.txt").content == b"ok"
    assert len(server.asked) == 3
    with pytest.raises(NotFound):
        client(server, quiet).get("edgar/none.txt")


@pytest.mark.parametrize("method", [zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED])
def test_only_the_loan_file_comes_down(quiet, method):
    rng = random.Random(2)
    loans = loan_xml([record(i, rng) for i in range(300)])
    noise = bytes(rng.randrange(256) for _ in range(400_000))
    whole = zipped({"0001-26-1.txt": noise, "ex102.xml": loans, "ex103.xml": b"<comments/>"}, method)
    server = Server({"0001-26-1.zip": whole})
    [(entry, raw)], total = zipread.fetch_loans(client(server, quiet), "edgar/data/1/2/0001-26-1.zip")
    assert entry.name == "ex102.xml" and total == len(whole)
    assert b"".join(zipread.unpack(raw, entry, 5000)) == loans
    if method == zipfile.ZIP_DEFLATED:
        assert len(server.asked) <= 2 and len(raw) < len(whole) / 4


def test_damaged_bytes_are_refused(quiet):
    whole = zipped({"ex102.xml": b"<a>" + b"x" * 5000 + b"</a>"}, zipfile.ZIP_STORED)
    hurt = bytearray(whole)
    hurt[2000] ^= 1
    [(entry, raw)], _ = zipread.fetch_loans(client(Server({"z.zip": bytes(hurt)}), quiet), "z.zip")
    with pytest.raises(zipread.BadZip, match="checksum"):
        b"".join(zipread.unpack(raw, entry))


def test_a_file_list_longer_than_the_tail_is_noticed():
    whole = zipped({f"{i}.xml": b"x" for i in range(30)})
    with pytest.raises(zipread.BadZip):
        zipread.list_entries(whole[-200:], len(whole))
