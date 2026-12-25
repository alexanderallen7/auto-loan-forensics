"""Exhibit 102, the loan file: XML in, typed columns out.

A file runs to hundreds of megabytes and there are about twenty thousand of them, so the reader is a
small compiled scanner that walks the bytes once instead of building a tree. It works on pieces of a
file, keeps only the fields the project uses, and leaves a missing field missing.

Money is stored in cents, rates in millionths (0.2130 is 213,000), whole dates as yyyymmdd and
month-only dates as year * 12 + month - 1. A field that can hold several codes is stored as a set of
bits, one for each code, because lenders list the same codes in a different order from month to month.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Iterator

import numpy as np
import pyarrow as pa
from numba import njit

MISSING = np.iinfo(np.int64).min

# field in the file -> (column, kind). Kinds: money, rate, int, date, month, text, codes.
STATIC = {
    "originatorName": ("originator", "text"),
    "originationDate": ("made_month", "month"),
    "originalLoanAmount": ("amount", "money"),
    "originalLoanTerm": ("term", "int"),
    "loanMaturityDate": ("maturity_month", "month"),
    "originalInterestRatePercentage": ("rate", "rate"),
    "interestCalculationTypeCode": ("interest_type", "int"),
    "originalInterestRateTypeCode": ("rate_type", "int"),
    "originalFirstPaymentDate": ("first_payment_month", "month"),
    "underwritingIndicator": ("underwritten", "bool"),
    "paymentTypeCode": ("payment_type", "int"),
    "subvented": ("subvented", "codes"),
    "vehicleManufacturerName": ("make", "text"),
    "vehicleModelName": ("model", "text"),
    "vehicleNewUsedCode": ("new_used", "int"),
    "vehicleModelYear": ("model_year", "int"),
    "vehicleTypeCode": ("vehicle_type", "int"),
    "vehicleValueAmount": ("vehicle_value", "money"),
    "vehicleValueSourceCode": ("value_source", "int"),
    "obligorCreditScoreType": ("score_type", "text"),
    "obligorCreditScore": ("score", "score"),
    "obligorIncomeVerificationLevelCode": ("income_check", "int"),
    "obligorEmploymentVerificationCode": ("job_check", "int"),
    "coObligorIndicator": ("co_borrower", "bool"),
    "paymentToIncomePercentage": ("pti", "rate"),
    "obligorGeographicLocation": ("state", "text"),
}
MONTHLY = {
    "reportingPeriodBeginningDate": ("period_begin", "date"),
    "reportingPeriodEndingDate": ("period_end", "date"),
    "assetAddedIndicator": ("added", "bool"),
    "remainingTermToMaturityNumber": ("months_left", "int"),
    "reportingPeriodModificationIndicator": ("modified", "bool"),
    "reportingPeriodBeginningLoanBalanceAmount": ("begin_balance", "money"),
    "reportingPeriodInterestRatePercentage": ("current_rate", "rate"),
    "servicingFeePercentage": ("servicing_fee", "rate"),
    "scheduledInterestAmount": ("due_interest", "money"),
    "scheduledPrincipalAmount": ("due_principal", "money"),
    "otherPrincipalAdjustmentAmount": ("adjustment", "money"),
    "reportingPeriodActualEndBalanceAmount": ("end_balance", "money"),
    "reportingPeriodScheduledPaymentAmount": ("payment", "money"),
    "nextReportingPeriodPaymentAmountDue": ("next_payment", "money"),
    "totalActualAmountPaid": ("paid", "money"),
    "actualInterestCollectedAmount": ("interest", "money"),
    "actualPrincipalCollectedAmount": ("principal", "money"),
    "actualOtherCollectedAmount": ("other", "money"),
    "interestPaidThroughDate": ("paid_through", "date"),
    "zeroBalanceEffectiveDate": ("zero_month", "month"),
    "zeroBalanceCode": ("zero_code", "codes"),
    "currentDelinquencyStatus": ("days_late", "int"),
    "repurchaseAmount": ("repurchase", "money"),
    "chargedoffPrincipalAmount": ("chargeoff", "money"),
    "recoveredAmount": ("recovery", "money"),
    "modificationTypeCode": ("mod_type", "codes"),
    "paymentExtendedNumber": ("extended", "int"),
    "repossessedIndicator": ("repossessed", "bool"),
    "repossessedProceedsAmount": ("repo_proceeds", "money"),
}
KEY = "assetNumber"
RECORD = "assets"
FIELDS = {KEY: ("asset", "text"), **STATIC, **MONTHLY}
NAMES = list(FIELDS)
KINDS = {name: kind for name, (_, kind) in FIELDS.items()}
SCALE = {"money": 2, "rate": 6, "int": 0}
CODES = [name for name in NAMES if KINDS[name] == "codes"]
CODE_ROW = np.array([CODES.index(n) if n in CODES else -1 for n in NAMES], np.int32)
BIT = {0: 1, 1: 2, 2: 4, 3: 8, 4: 16, 5: 32, 98: 64, 99: 128}       # any other code is 256
TABLE = 1024                                      # slots in the name lookup, a power of two


def _hash(name: bytes) -> int:
    h = 1469598103934665603
    for b in name:
        h = ((h ^ b) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return h


def _lookup() -> tuple[np.ndarray, np.ndarray]:
    keys, slots = np.zeros(TABLE, np.uint64), np.full(TABLE, -1, np.int32)
    for i, name in enumerate(NAMES):
        h = _hash(name.encode())
        at = h & (TABLE - 1)
        while slots[at] >= 0:
            at = (at + 1) & (TABLE - 1)
        keys[at], slots[at] = np.uint64(h), i
    return keys, slots


HASHES, SLOTS = _lookup()
RECORD_HASH = np.uint64(_hash(RECORD.encode()))


@njit(nogil=True, cache=True)
def _scan(buf, keys, slots, record, start, stop, seen, code_row, bits):
    """One pass over whole records. Fills start/stop with where each field's text sits, per row,
    `seen` with how often it appeared, and `bits` with every code given. Returns the number of closed
    records."""
    n, row, pos = len(buf), 0, 0
    mask = len(keys) - 1
    cap = start.shape[1]
    while pos < n:
        while pos < n and buf[pos] != 60:                      # '<'
            pos += 1
        pos += 1
        if pos >= n:
            break
        c = buf[pos]
        if c == 33 and pos + 2 < n and buf[pos + 1] == 45 and buf[pos + 2] == 45:      # a comment
            pos += 3
            while pos + 2 < n and not (buf[pos] == 45 and buf[pos + 1] == 45 and buf[pos + 2] == 62):
                pos += 1
            pos += 3
            continue
        if c == 63 or c == 33:                                 # <?xml ...?> or <!...>
            while pos < n and buf[pos] != 62:
                pos += 1
            continue
        closing = c == 47
        if closing:
            pos += 1
        h = np.uint64(1469598103934665603)
        while pos < n:
            c = buf[pos]
            if c == 62 or c == 47 or c == 32 or c == 9 or c == 10 or c == 13:
                break
            if c == 58:                                        # a namespace prefix ends here
                h = np.uint64(1469598103934665603)
            else:
                h = (h ^ np.uint64(c)) * np.uint64(1099511628211)
            pos += 1
        if closing:
            if h == record:
                row += 1
            continue
        while pos < n and buf[pos] != 62:                      # attributes
            pos += 1
        if pos >= n:
            break
        empty = buf[pos - 1] == 47
        pos += 1
        if row >= cap or empty:
            continue
        at = np.int64(h & np.uint64(mask))
        while slots[at] >= 0 and keys[at] != h:
            at = (at + 1) & mask
        col = slots[at]
        if col < 0:
            continue
        a = pos
        while pos < n and buf[pos] != 60:
            pos += 1
        b = pos
        while a < b and buf[a] <= 32:
            a += 1
        while b > a and buf[b - 1] <= 32:
            b -= 1
        if b > a:
            if seen[col, row] == 0:
                start[col, row], stop[col, row] = a, b
            seen[col, row] += 1
            if code_row[col] >= 0:
                code, ok = 0, True
                for p in range(a, b):
                    if 48 <= buf[p] <= 57:
                        code = code * 10 + (buf[p] - 48)
                    else:
                        ok = False
                bit = 256
                if ok and code <= 5:
                    bit = 1 << code
                elif ok and code >= 98 and code <= 99:
                    bit = 64 << (code - 98)
                bits[code_row[col], row] |= bit
    return row


@njit(nogil=True, cache=True)
def _decimal(buf, start, stop, places, out, missing):
    """Text to a whole number of 10**-places, rounding half away from zero. Counts what it could not
    read."""
    bad = 0
    for i in range(len(start)):
        a, b = start[i], stop[i]
        out[i] = missing
        if b <= a:
            continue
        neg = False
        if buf[a] == 45 or buf[a] == 43:
            neg = buf[a] == 45
            a += 1
        value, digits, after, dot, ok, up, exp = 0, 0, 0, False, True, False, 0
        while a < b:
            c = buf[a]
            if 48 <= c <= 57:
                if not dot:
                    value = value * 10 + (c - 48)
                    digits += 1
                    if digits > 16:
                        ok = False
                        break
                elif after < places:
                    value = value * 10 + (c - 48)
                    after += 1
                    digits += 1
                elif after == places:
                    up = c >= 53
                    after += 1
                    digits += 1
            elif c == 46 and not dot:
                dot = True
            elif (c == 69 or c == 101) and digits > 0:         # 1.2E-4, seen in a few files
                a += 1
                eneg = False
                if a < b and (buf[a] == 45 or buf[a] == 43):
                    eneg = buf[a] == 45
                    a += 1
                while a < b and 48 <= buf[a] <= 57:
                    exp = exp * 10 + (buf[a] - 48)
                    a += 1
                if eneg:
                    exp = -exp
                ok = a == b
                break
            else:
                ok = False
                break
            a += 1
        if not ok or digits == 0:
            bad += 1
            continue
        kept = min(after, places)
        for _ in range(places - kept):
            value *= 10
        if up:
            value += 1
        if exp < 0:
            for _ in range(-exp):
                value = (value + 5) // 10
        elif exp > 0:
            for _ in range(min(exp, 12)):
                value *= 10
        out[i] = -value if neg else value
    return bad


@njit(nogil=True, cache=True)
def _fico(buf, start, stop, a, b):
    """Where the number to read sits in a credit score field. From March 2026 on, Carvana writes two scores in it,
    "VS 710, FICO 682". Its earlier files and its prospectuses use FICO, so that one is read, and a loan with only
    the other score has none."""
    for i in range(len(start)):
        a[i], b[i] = start[i], stop[i]
        for p in range(start[i], stop[i] - 3):
            if buf[p] == 70 and buf[p + 1] == 73 and buf[p + 2] == 67 and buf[p + 3] == 79:      # FICO
                a[i] = p + 4
                while a[i] < b[i] and buf[a[i]] <= 32:
                    a[i] += 1
                break
        else:
            if stop[i] - start[i] > 2 and buf[start[i]] == 86 and buf[start[i] + 1] == 83:        # VS
                b[i] = a[i]


@njit(nogil=True, cache=True)
def _date(buf, start, stop, monthly, out, missing):
    """MM-DD-YYYY, MM/DD/YYYY, YYYY-MM-DD or MM/YYYY. Month fields keep the month, date fields need
    a day."""
    bad = 0
    for i in range(len(start)):
        a, b = start[i], stop[i]
        out[i] = missing
        if b <= a:
            continue
        p0, p1, p2, part, width, first_width = 0, 0, 0, 0, 0, 0
        ok = True
        while a < b:
            c = buf[a]
            if 48 <= c <= 57:
                d = c - 48
                if part == 0:
                    p0 = p0 * 10 + d
                    first_width += 1
                elif part == 1:
                    p1 = p1 * 10 + d
                elif part == 2:
                    p2 = p2 * 10 + d
                width += 1
            elif (c == 45 or c == 47) and width > 0:
                part += 1
                width = 0
                if part > 2:
                    ok = False
                    break
            else:
                ok = False
                break
            a += 1
        year, month, day = 0, 0, 0
        if ok and part == 2:
            if first_width == 4:
                year, month, day = p0, p1, p2
            else:
                month, day, year = p0, p1, p2
        elif ok and part == 1:
            if first_width == 4:
                year, month = p0, p1
            else:
                month, year = p0, p1
        else:
            ok = False
        if not ok or month < 1 or month > 12 or year < 1900 or year > 2200 or (part == 2 and (day < 1 or day > 31)):
            bad += 1
            continue
        if monthly:
            out[i] = year * 12 + month - 1
        elif day == 0:
            bad += 1
        else:
            out[i] = year * 10000 + month * 100 + day
    return bad


@njit(nogil=True, cache=True)
def _bool(buf, start, stop, out, missing):
    bad = 0
    for i in range(len(start)):
        a, b = start[i], stop[i]
        out[i] = missing
        if b <= a:
            continue
        c = buf[a] | 32
        if c == 116 or buf[a] == 49:                           # true, 1
            out[i] = 1
        elif c == 102 or buf[a] == 48:                         # false, 0
            out[i] = 0
        else:
            bad += 1
    return bad


@njit(nogil=True, cache=True)
def _gather(buf, start, stop, offsets, data):
    at = 0
    for i in range(len(start)):
        offsets[i] = at
        for p in range(start[i], stop[i]):
            data[at] = buf[p]
            at += 1
    offsets[len(start)] = at


@njit(nogil=True, cache=True)
def _fingerprint(buf, start, stop, out):
    """64 bits that stand for the text, for matching the same loan across files."""
    for i in range(len(start)):
        h = np.uint64(1469598103934665603)
        for p in range(start[i], stop[i]):
            h = (h ^ np.uint64(buf[p])) * np.uint64(1099511628211)
        out[i] = h


def _text(buf, start, stop) -> pa.Array:
    length = int(np.maximum(stop - start, 0).sum())
    offsets, data = np.zeros(len(start) + 1, np.int32), np.zeros(max(length, 1), np.uint8)
    _gather(buf, start, stop, offsets, data)
    empty = stop <= start
    nulls = None
    if empty.any():
        nulls = pa.py_buffer(np.packbits(~empty, bitorder="little").tobytes())
    arr = pa.StringArray.from_buffers(len(start), pa.py_buffer(offsets), pa.py_buffer(data), nulls, int(empty.sum()))
    if (data == 38).any():                                     # an "&amp;" somewhere
        import html
        arr = pa.array([None if v is None else html.unescape(v) for v in arr.to_pylist()], pa.string())
    return arr


@dataclass
class Batch:
    """Columns for some rows of one file, plus how many values each field had that could not be
    read and how many rows repeated it."""
    columns: dict[str, np.ndarray | pa.Array]
    rows: int
    unread: dict[str, int]
    repeated: dict[str, int]


def scan(piece: bytes, fields: Iterable[str] | None = None) -> Batch:
    """Read whole records out of one piece of a file. The column `key` is always there: it matches a
    loan across files."""
    buf = np.frombuffer(piece, np.uint8)
    cap = piece.count(b"assets>") + 1
    start, stop = np.zeros((len(NAMES), cap), np.int64), np.zeros((len(NAMES), cap), np.int64)
    seen = np.zeros((len(NAMES), cap), np.uint8)
    bits = np.zeros((len(CODES), cap), np.int64)
    rows = _scan(buf, HASHES, SLOTS, RECORD_HASH, start, stop, seen, CODE_ROW, bits)
    key = np.empty(rows, np.uint64)
    _fingerprint(buf, start[0, :rows], stop[0, :rows], key)
    columns: dict[str, np.ndarray | pa.Array] = {"key": key}
    unread, repeated = {}, {}
    wanted = set(fields) if fields is not None else None
    for i, name in enumerate(NAMES):
        column, kind = FIELDS[name]
        if wanted is not None and name not in wanted:
            continue
        a, b = start[i, :rows], stop[i, :rows]
        if kind == "text":
            columns[column] = _text(buf, a, b)
            bad = 0
        elif kind == "codes":
            columns[column] = np.where(bits[CODE_ROW[i], :rows] > 0, bits[CODE_ROW[i], :rows], MISSING)
            bad = 0
        else:
            out = np.empty(rows, np.int64)
            if kind == "bool":
                bad = _bool(buf, a, b, out, MISSING)
            elif kind in ("date", "month"):
                bad = _date(buf, a, b, kind == "month", out, MISSING)
            else:
                if kind == "score":
                    first, last = np.empty(rows, np.int64), np.empty(rows, np.int64)
                    _fico(buf, a, b, first, last)
                    a, b = first, last
                bad = _decimal(buf, a, b, SCALE.get(kind, 0), out, MISSING)
            columns[column] = out
        if bad:
            unread[name] = bad
        many = int((seen[i, :rows] > 1).sum())
        if many:
            repeated[name] = many
    return Batch(columns, rows, unread, repeated)


def whole_records(pieces: Iterable[bytes]) -> Iterator[bytes]:
    """Regroup pieces of a file so each one ends where a record ends."""
    left = b""
    for piece in pieces:
        piece = left + piece
        cut = piece.rfind(b"assets>")
        while cut > 0 and piece.rfind(b"</", max(0, cut - 40), cut) < 0:
            cut = piece.rfind(b"assets>", 0, cut)              # that one opened a record
        if cut <= 0:
            left = piece
            continue
        cut += len(b"assets>")
        yield piece[:cut]
        left = piece[cut:]
    if left.strip():
        yield left


def read(pieces: Iterable[bytes], fields: Iterable[str] | None = None) -> Batch:
    """A whole file, from its pieces in order."""
    parts = [scan(p, fields) for p in whole_records(pieces)]
    parts = [p for p in parts if p.rows]
    if not parts:
        return Batch({FIELDS[n][0]: np.empty(0, np.int64) for n in NAMES}, 0, {}, {})
    columns = {}
    for name in parts[0].columns:
        got = [p.columns[name] for p in parts]
        columns[name] = pa.concat_arrays(got) if isinstance(got[0], pa.Array) else np.concatenate(got)
    unread, repeated = {}, {}
    for p in parts:
        for total, part in ((unread, p.unread), (repeated, p.repeated)):
            for k, v in part.items():
                total[k] = total.get(k, 0) + v
    return Batch(columns, sum(p.rows for p in parts), unread, repeated)
