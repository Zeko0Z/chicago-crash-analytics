"""LAB-ONLY stand-in for the psycopg 3 driver (NOT part of the project).

The build sandbox cannot install psycopg (no access to PyPI) or pull Docker
images. This module talks to a REAL PostgreSQL 16 server through libpq (the
official C client library) with ctypes and implements only the subset of the
psycopg 3 API that the project's scripts use, so the project's own Python code,
SQL, COPY and transactions can be executed unchanged against a real database.
The Docker images use the real psycopg[binary] package from requirements.txt.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import re
from contextlib import contextmanager
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal

__version__ = "0.0-lab-shim"

_pq = ctypes.CDLL(ctypes.util.find_library("pq") or "libpq.so.5")
_sig = {
    "PQconnectdb": (ctypes.c_void_p, [ctypes.c_char_p]),
    "PQstatus": (ctypes.c_int, [ctypes.c_void_p]),
    "PQerrorMessage": (ctypes.c_char_p, [ctypes.c_void_p]),
    "PQfinish": (None, [ctypes.c_void_p]),
    "PQexec": (ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_char_p]),
    "PQexecParams": (ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p,
                                       ctypes.POINTER(ctypes.c_char_p), ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_int]),
    "PQresultStatus": (ctypes.c_int, [ctypes.c_void_p]),
    "PQresultErrorMessage": (ctypes.c_char_p, [ctypes.c_void_p]),
    "PQntuples": (ctypes.c_int, [ctypes.c_void_p]),
    "PQnfields": (ctypes.c_int, [ctypes.c_void_p]),
    "PQfname": (ctypes.c_char_p, [ctypes.c_void_p, ctypes.c_int]),
    "PQftype": (ctypes.c_uint, [ctypes.c_void_p, ctypes.c_int]),
    "PQgetisnull": (ctypes.c_int, [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]),
    "PQgetvalue": (ctypes.c_char_p, [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]),
    "PQcmdTuples": (ctypes.c_char_p, [ctypes.c_void_p]),
    "PQclear": (None, [ctypes.c_void_p]),
    "PQputCopyData": (ctypes.c_int, [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]),
    "PQputCopyEnd": (ctypes.c_int, [ctypes.c_void_p, ctypes.c_char_p]),
    "PQgetResult": (ctypes.c_void_p, [ctypes.c_void_p]),
}
for _name, (_res, _args) in _sig.items():
    getattr(_pq, _name).restype = _res
    getattr(_pq, _name).argtypes = _args

_NOTICE_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_char_p)
_silent_notices = _NOTICE_CB(lambda arg, msg: None)  # psycopg does not print server NOTICEs either
_pq.PQsetNoticeProcessor.restype = ctypes.c_void_p
_pq.PQsetNoticeProcessor.argtypes = [ctypes.c_void_p, _NOTICE_CB, ctypes.c_void_p]

_OK = {1, 2}          # PGRES_COMMAND_OK, PGRES_TUPLES_OK
_COPY_IN = 4
_EMPTY = 0


class Error(Exception):
    pass


class DatabaseError(Error):
    pass


class OperationalError(DatabaseError):
    pass


class errors:  # noqa: N801 - mimics the psycopg.errors module namespace
    Error = Error
    DatabaseError = DatabaseError
    OperationalError = OperationalError


def _ts(text: str) -> datetime:
    text = text.replace(" ", "T", 1)
    if re.search(r"[+-]\d\d$", text):
        text += ":00"
    return datetime.fromisoformat(text)


def _convert(oid: int, raw: bytes):
    t = raw.decode("utf-8")
    if oid in (20, 21, 23, 26):
        return int(t)
    if oid == 1700:
        return Decimal(t)
    if oid in (700, 701):
        return float(t)
    if oid == 16:
        return t == "t"
    if oid == 1082:
        return date.fromisoformat(t)
    if oid in (1114, 1184):
        dt = _ts(t)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt
    if oid == 1083:
        return dtime.fromisoformat(t)
    if oid in (114, 3802):
        return json.loads(t)
    if oid == 1186:
        return t
    return t


def _param(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return b"true" if value else b"false"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ").encode()
    if isinstance(value, (date, dtime)):
        return value.isoformat().encode()
    if isinstance(value, timedelta):
        return f"{value.total_seconds()} seconds".encode()
    if isinstance(value, (dict, list)):
        return json.dumps(value).encode()
    return str(value).encode("utf-8")


class _Column:
    def __init__(self, name: str, oid: int) -> None:
        self.name, self.type_code = name, oid


class _Copy:
    def __init__(self, conn: "Connection") -> None:
        self.conn = conn

    def write(self, data) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8")
        if _pq.PQputCopyData(self.conn._pg, bytes(data), len(data)) != 1:
            raise OperationalError(_pq.PQerrorMessage(self.conn._pg).decode())

    def write_row(self, values) -> None:
        def esc(v):
            if v is None:
                return "\\N"
            return str(v).replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
        self.write(("\t".join(esc(v) for v in values) + "\n").encode("utf-8"))

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        _pq.PQputCopyEnd(self.conn._pg, b"aborted by client" if exc_type else None)
        error = None
        while (res := _pq.PQgetResult(self.conn._pg)):
            if _pq.PQresultStatus(res) not in _OK:
                error = (_pq.PQresultErrorMessage(res) or b"").decode().strip()
            _pq.PQclear(res)
        if exc_type is None and error:
            raise DatabaseError(error)
        return False


class Cursor:
    def __init__(self, conn: "Connection", name: str | None = None) -> None:
        self.connection = conn
        self.name = name
        self.itersize = 100
        self.description = None
        self.rowcount = -1
        self._rows: list[tuple] = []
        self._pos = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        while self._pos < len(self._rows):
            row = self._rows[self._pos]
            self._pos += 1
            yield row

    def close(self) -> None:
        pass

    def execute(self, query, params=None):
        conn = self.connection
        sql = str(query)
        if params is None:
            res = _pq.PQexec(conn._pg, sql.encode("utf-8"))
        else:
            params = list(params)
            counter = iter(range(1, len(params) + 1))
            sql = re.sub(r"%%|%s", lambda m: "%" if m.group(0) == "%%" else f"${next(counter)}", sql)
            values = (ctypes.c_char_p * max(len(params), 1))(*[_param(p) for p in params])
            res = _pq.PQexecParams(conn._pg, sql.encode("utf-8"), len(params), None, values, None, None, 0)
        status = _pq.PQresultStatus(res)
        if status not in _OK and status != _EMPTY:
            msg = (_pq.PQresultErrorMessage(res) or b"").decode().strip()
            _pq.PQclear(res)
            raise DatabaseError(msg)
        nf = _pq.PQnfields(res)
        if status == 2:
            oids = [_pq.PQftype(res, j) for j in range(nf)]
            self.description = [_Column(_pq.PQfname(res, j).decode(), oids[j]) for j in range(nf)]
            self._rows = [tuple(None if _pq.PQgetisnull(res, i, j) else _convert(oids[j], _pq.PQgetvalue(res, i, j))
                                for j in range(nf)) for i in range(_pq.PQntuples(res))]
            self.rowcount = len(self._rows)
        else:
            self.description = None
            self._rows = []
            tuples = (_pq.PQcmdTuples(res) or b"").decode()
            self.rowcount = int(tuples) if tuples.isdigit() else -1
        self._pos = 0
        _pq.PQclear(res)
        return self

    def executemany(self, query, params_seq) -> None:
        for params in params_seq:
            self.execute(query, params)

    def fetchone(self):
        if self._pos < len(self._rows):
            row = self._rows[self._pos]
            self._pos += 1
            return row
        return None

    def fetchall(self):
        rows = self._rows[self._pos:]
        self._pos = len(self._rows)
        return rows

    def fetchmany(self, size: int = 100):
        rows = self._rows[self._pos:self._pos + size]
        self._pos += len(rows)
        return rows

    @contextmanager
    def copy(self, statement):
        res = _pq.PQexec(self.connection._pg, str(statement).encode("utf-8"))
        status = _pq.PQresultStatus(res)
        msg = (_pq.PQresultErrorMessage(res) or b"").decode().strip()
        _pq.PQclear(res)
        if status != _COPY_IN:
            raise DatabaseError(msg or "COPY did not start")
        with _Copy(self.connection) as cp:
            yield cp


class Connection:
    def __init__(self, conninfo: str, autocommit: bool) -> None:
        self._pg = _pq.PQconnectdb(conninfo.encode("utf-8"))
        if _pq.PQstatus(self._pg) != 0:
            msg = _pq.PQerrorMessage(self._pg).decode()
            _pq.PQfinish(self._pg)
            self._pg = None
            raise OperationalError(msg)
        _pq.PQsetNoticeProcessor(self._pg, _silent_notices, None)
        self.autocommit = autocommit
        self._depth = 0
        self.closed = False

    def _simple(self, sql: str) -> None:
        Cursor(self).execute(sql)

    def cursor(self, name: str | None = None, **_kw) -> Cursor:
        return Cursor(self, name)

    def execute(self, query, params=None) -> Cursor:
        return Cursor(self).execute(query, params)

    @contextmanager
    def transaction(self):
        self._depth += 1
        sp = f"lab_sp_{self._depth}"
        self._simple("BEGIN" if self._depth == 1 else f"SAVEPOINT {sp}")
        try:
            yield self
        except BaseException:
            try:
                self._simple("ROLLBACK" if self._depth == 1 else f"ROLLBACK TO SAVEPOINT {sp}")
            finally:
                self._depth -= 1
            raise
        else:
            try:
                self._simple("COMMIT" if self._depth == 1 else f"RELEASE SAVEPOINT {sp}")
            finally:
                self._depth -= 1

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        if self._pg:
            _pq.PQfinish(self._pg)
            self._pg = None
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def connect(conninfo: str = "", *, autocommit: bool = False, **kwargs) -> Connection:
    parts = [conninfo] if conninfo else []
    for key, value in kwargs.items():
        if value is None:
            continue
        v = str(value).replace("\\", "\\\\").replace("'", "\\'")
        parts.append(f"{key}='{v}'")
    return Connection(" ".join(parts), autocommit)
