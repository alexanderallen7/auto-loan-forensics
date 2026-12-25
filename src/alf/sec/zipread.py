"""One file out of a remote zip, without downloading the rest.

An ABS-EE filing's zip holds the loan data twice, once as the submission's .txt and once as the .xml.
The file list sits at the end of a zip, so a small request for the tail says where the .xml starts
and stops, and a second request brings back only those bytes.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import Iterator

EOCD = b"PK\x05\x06"
CENTRAL = b"PK\x01\x02"
LOCAL = b"PK\x03\x04"
TAIL = 32_768


class BadZip(Exception):
    pass


@dataclass(frozen=True)
class Entry:
    name: str
    method: int
    crc: int
    packed: int          # bytes in the zip
    size: int            # bytes once unpacked
    offset: int          # where its local header starts
    end: int             # first byte after it: the next entry or the file list


def list_entries(tail: bytes, total: int) -> list[Entry]:
    """The zip's file list, read from its last bytes. `total` is the length of the whole zip."""
    at = tail.rfind(EOCD)
    if at < 0 or len(tail) - at < 22:
        raise BadZip("no end record in the tail")
    count, size, start = struct.unpack("<HII", tail[at + 10:at + 20])
    if start == 0xFFFFFFFF or count == 0xFFFF:
        raise BadZip("zip64 archive")
    first = total - len(tail)
    if start < first:
        raise BadZip(f"file list starts at {start}, before the {len(tail)} bytes read")
    pos = start - first
    rows = []
    for _ in range(count):
        if tail[pos:pos + 4] != CENTRAL:
            raise BadZip("damaged file list")
        method, _, _, crc, packed, unpacked, n, m, k = struct.unpack("<HHHIIIHHH", tail[pos + 10:pos + 34])
        offset = struct.unpack("<I", tail[pos + 42:pos + 46])[0]
        name = tail[pos + 46:pos + 46 + n].decode("utf-8", "replace")
        rows.append((name, method, crc, packed, unpacked, offset))
        pos += 46 + n + m + k
    starts = sorted(r[5] for r in rows) + [start]
    return [Entry(*r, end=starts[starts.index(r[5]) + 1]) for r in rows]


def pick_loans(entries: list[Entry]) -> list[Entry]:
    """Exhibit 102, the loan file: the largest .xml in the zip. A big pool can come in parts, so any
    other .xml of at least a twentieth of that size counts too. The comments file is far smaller."""
    xml = [e for e in entries if e.name.lower().endswith(".xml")]
    if not xml:
        raise BadZip("no .xml in the zip")
    biggest = max(e.size for e in xml)
    return [e for e in xml if e.size >= biggest / 20]


def unpack(raw: bytes, entry: Entry, step: int = 1 << 25) -> Iterator[bytes]:
    """Yield the entry's contents in pieces of at most `step` bytes, checking length and CRC."""
    if raw[:4] != LOCAL:
        raise BadZip("the bytes do not start with a file header")
    n, m = struct.unpack("<HH", raw[26:30])
    body = memoryview(raw)[30 + n + m:30 + n + m + entry.packed]
    if len(body) != entry.packed:
        raise BadZip(f"{len(body)} bytes of {entry.packed}")
    crc, size = 0, 0
    if entry.method == 0:
        pieces = (bytes(body[i:i + step]) for i in range(0, len(body), step))
    elif entry.method == 8:
        pieces = _inflate(body, step)
    else:
        raise BadZip(f"packing method {entry.method}")
    for piece in pieces:
        crc = zlib.crc32(piece, crc)
        size += len(piece)
        yield piece
    if size != entry.size or crc != entry.crc:
        raise BadZip("contents do not match the zip's own checksum")


def _inflate(body: memoryview, step: int) -> Iterator[bytes]:
    z = zlib.decompressobj(-15)
    piece = z.decompress(body, step)
    while piece:
        yield piece
        if z.eof:
            break
        piece = z.decompress(z.unconsumed_tail, step)


def fetch_loans(client, path: str, pick=pick_loans) -> tuple[list[tuple[Entry, bytes]], int]:
    """Each loan file's entry and packed bytes from a filing's zip, and the zip's full size. `pick` can ask for other files."""
    tail = client.get(path, byte_range=-TAIL)
    if tail.status_code == 206:
        total = int(tail.headers["Content-Range"].rsplit("/", 1)[1])
    else:
        total = len(tail.content)                # a small zip can come back whole
    first = total - len(tail.content)
    out = []
    for entry in pick(list_entries(tail.content, total)):
        if entry.offset >= first:
            out.append((entry, tail.content[entry.offset - first:entry.end - first]))
            continue
        body = client.get(path, byte_range=(entry.offset, entry.end - 1)).content
        if len(body) != entry.end - entry.offset:
            raise BadZip(f"asked for {entry.end - entry.offset} bytes, got {len(body)}")
        out.append((entry, body))
    return out, total
