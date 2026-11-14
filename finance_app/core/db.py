"""MySQL access. Short-lived connections, parameterised queries, dict rows."""
from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Any, Iterable, Sequence

import pymysql
import pymysql.cursors

_IDENT = re.compile(r"^[A-Za-z0-9_]+$")


def safe_ident(name: str) -> str:
    """Validate a table/column name that has to be interpolated into SQL."""
    if not isinstance(name, str) or not _IDENT.match(name):
        raise ValueError(f"Unsafe or empty SQL identifier: {name!r}")
    return name


class Database:
    """``Database(cfg, "working_fund")``: the second argument is a key of ``databases`` in settings
    (``mission``, ``working_fund``, ``checks``, ``utilities``) or a literal schema name."""

    def __init__(self, cfg, which: str = "mission"):
        self.cfg = cfg
        self.schema = cfg.get(f"databases.{which}") or which

    def _connect(self):
        c = self.cfg
        try:
            return pymysql.connect(
                host=c.get("db.host"), port=int(c.get("db.port") or 3306),
                user=c.get("db.user"), password=c.get("db.password"),
                database=self.schema, charset="utf8mb4", connect_timeout=8,
                cursorclass=pymysql.cursors.DictCursor,
            )
        except pymysql.MySQLError as e:
            raise RuntimeError(
                f"Cannot connect to MySQL database '{self.schema}': {e}\n"
                "Check the database details in Settings."
            ) from e

    @contextmanager
    def connection(self):
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def query(self, sql: str, params: Sequence[Any] | None = None) -> list[dict]:
        with self.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, params or ())
            return list(cur.fetchall())

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> int:
        with self.connection() as conn, conn.cursor() as cur:
            return cur.execute(sql, params or ())

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> int:
        rows = list(rows)
        if not rows:
            return 0
        with self.connection() as conn, conn.cursor() as cur:
            return cur.executemany(sql, rows)

    def insert_id(self, sql: str, params: Sequence[Any] | None = None) -> int:
        with self.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, params or ())
            return cur.lastrowid

    def replace_all(self, delete_sql: str, insert_sql: str, rows: Iterable[Sequence[Any]]) -> int:
        """Delete + insert in ONE transaction, so a failed insert leaves the old data intact."""
        rows = list(rows)
        with self.connection() as conn, conn.cursor() as cur:
            cur.execute(delete_sql)
            if rows:
                cur.executemany(insert_sql, rows)
            return len(rows)

    def ping(self) -> str:
        """Returns the server version, or raises."""
        return self.query("SELECT VERSION() AS v")[0]["v"]
