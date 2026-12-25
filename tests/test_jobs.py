"""Long jobs keep going: workers are replaced, and one that dies does not take the rest with it."""
import datetime as dt
import os

from alf import jobs


def _work(n: int) -> tuple[int, int]:
    if n == 7:
        os._exit(1)                                             # the process dies, as when memory runs out
    return n, os.getpid()


def test_workers_are_replaced_and_a_dead_one_is_reported():
    """Two workers, three tasks each before a fresh process: both reach the limit together."""
    got = list(jobs.renewed(_work, [(n,) for n in range(14)], workers=2, every=3))
    done = {task[0]: value for task, value, err in got if err is None}
    assert sorted(done) == [n for n in range(14) if n != 7] and [task[0] for task, _, err in got if err] == [7]
    pids = [pid for _, pid in done.values()]
    assert len(set(pids)) >= 4 and max(pids.count(p) for p in set(pids)) <= 3


def test_the_sec_was_checked_when_its_list_was_saved(tmp_path):
    """The pages say when the SEC was last checked. Running the study again from the stored files doesn't move that day."""
    file = tmp_path / "filings_index.parquet"
    file.write_bytes(b"")
    noon = dt.datetime(2026, 12, 24, 12).timestamp()
    os.utime(file, (noon, noon))
    assert jobs.checked(file) == dt.date(2026, 12, 24)
