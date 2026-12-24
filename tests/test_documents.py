"""Pulling the monthly report out of a filing."""
from __future__ import annotations

import datetime as dt

import pytest

from alf.ingest import documents as D

HEAD = "<SEC-DOCUMENT>x.txt\n<SEC-HEADER>\n<ACCEPTANCE-DATETIME>20190325101500\nCONFORMED PERIOD OF REPORT:\t20190228\nFILED AS OF DATE:\t\t20190325\n</SEC-HEADER>\n"
part = lambda kind, name, text: f"<DOCUMENT>\n<TYPE>{kind}\n<SEQUENCE>1\n<FILENAME>{name}\n<TEXT>\n{text}\n</TEXT>\n</DOCUMENT>\n"
REPORT = "<html><body><p>Exhibit 99.1</p><table><tr><td>Defaulted Receivables</td><td>$</td><td>1,234.50</td></tr><tr><td>Net</td><td>(</td><td>10.00</td><td>)</td></tr></table></body></html>"


class Archive:
    """Stands in for sec.gov. `head` stops at the first mark, as the real client does."""

    def __init__(self, files: dict[str, str], broken: bool = False):
        self.files, self.broken, self.asked = files, broken, []

    def head(self, path, stop, limit):
        if self.broken:
            raise RuntimeError("503")
        body = self.files[path].encode()
        ends = [at for at in (body.find(s) for s in stop) if at >= 0]
        return body[:min(ends)] if ends else body

    def get(self, path):
        self.asked.append(path)
        return type("Page", (), {"text": self.files[path]})


ROW = dict(deal="toyota-2017-c", cik=7, accession="0000950131-19-000879", form="10-D", filed=dt.date(2019, 3, 25))
TEXT = "edgar/data/7/0000950131-19-000879.txt"


@pytest.mark.parametrize("kind", ["EX-99.1", "EX-99", "EX-9.1", "EX-9"])
def test_the_report_is_found_whatever_its_label_and_behind_a_picture(kind, monkeypatch):
    monkeypatch.setattr(D.ix, "text_path", lambda cik, accession: TEXT)
    body = HEAD + part("10-D", "d10d.htm", "<html><p>Form 10-D</p></html>") + part("GRAPHIC", "logo.jpg", "begin 644") + part(kind, "ex991.htm", REPORT) + part("EX-102", "loans.xml", "<assets/>")
    got = D.fetch(Archive({TEXT: body}), ROW)
    assert [g["name"] for g in got] == ["d10d.htm", "ex991.htm"]
    assert got[1]["text"].split("\n") == ["Exhibit 99.1", "Defaulted Receivables | 1,234.50", "Net | (10.00)"]
    assert got[1]["accepted"] == dt.datetime(2019, 3, 25, 10, 15) and got[1]["period"] == dt.date(2019, 2, 28)


def test_when_the_whole_text_cannot_be_sent_the_parts_are_fetched(monkeypatch):
    monkeypatch.setattr(D.ix, "text_path", lambda cik, accession: TEXT)
    folder = "edgar/data/7/000095013119000879/"
    index = (HEAD + "<DOCUMENT>\n<TYPE>10-D\n<FILENAME>d10d.htm\n</DOCUMENT>\n<DOCUMENT>\n<TYPE>EX-99.1\n<FILENAME><a href='x'>ex991.htm</a>\n</DOCUMENT>\n<DOCUMENT>\n<TYPE>EX-102\n<FILENAME>loans.xml\n</DOCUMENT>\n")
    archive = Archive({folder + "0000950131-19-000879-index-headers.html": index.replace("<TYPE>", "&lt;TYPE&gt;").replace("<FILENAME>", "&lt;FILENAME&gt;"),
                       folder + "d10d.htm": "<html><p>Form 10-D</p></html>", folder + "ex991.htm": REPORT}, broken=True)
    got = D.fetch(archive, ROW)
    assert [g["kind"] for g in got] == ["10-D", "EX-99.1"] and "1,234.50" in got[1]["text"]
    assert not any("loans.xml" in a for a in archive.asked)
