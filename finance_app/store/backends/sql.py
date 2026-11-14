"""SQL databases through SQLAlchemy: SQLite, MySQL/MariaDB, PostgreSQL, SQL Server, Oracle, or any URL.

spec keys: kind="sql", dialect (sqlite|mysql|postgresql|mssql|oracle|url), path (sqlite file),
host, port, user, database, url (dialect=url), prefix (table-name prefix, optional),
odbc_driver (mssql). The password is a secret: storage.<id>.password
"""
from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

from ... import HOME_DIR
from ..schema import Table
from .base import Backend, BackendError

DIALECTS = {
    "sqlite": ("SQLite file", None, 0),
    "mysql": ("MySQL / MariaDB", "mysql+pymysql", 3306),
    "postgresql": ("PostgreSQL", "postgresql+psycopg", 5432),
    "mssql": ("SQL Server", "mssql+pyodbc", 1433),
    "oracle": ("Oracle", "oracle+oracledb", 1521),
    "url": ("Other (SQLAlchemy URL)", None, 0),
}

_READ_ONLY = re.compile(r"^\s*(select|with|show|describe|desc|explain|pragma)\b", re.I)


class SQLBackend(Backend):
    kind = "sql"
    kind_label = "SQL database"
    supports_sql = True

    def __init__(self, spec: dict, cfg):
        super().__init__(spec, cfg)
        self.dialect = spec.get("dialect", "sqlite")
        self.kind_label = DIALECTS.get(self.dialect, ("SQL",))[0]
        self.prefix = re.sub(r"[^A-Za-z0-9_]", "", spec.get("prefix") or "")
        self._engine = None
        self._tables: dict[str, Any] = {}
        self._lock = threading.RLock()

    # -- engine --------------------------------------------------------------------
    def sqlite_path(self) -> Path:
        p = Path(self.spec.get("path") or "data/finance.db")
        return p if p.is_absolute() else HOME_DIR / p

    def url(self):
        from sqlalchemy.engine import URL, make_url
        d = self.dialect
        if d == "sqlite":
            return URL.create("sqlite", database=str(self.sqlite_path()))
        if d == "url":
            raw = (self.spec.get("url") or "").strip()
            if not raw:
                raise BackendError("Enter the SQLAlchemy URL.")
            u = make_url(raw)
            pw = self.secret()
            return u.set(password=pw) if pw and not u.password else u
        driver = DIALECTS[d][1]
        query = {}
        if d == "mysql":
            query["charset"] = "utf8mb4"
        if d == "mssql":
            query["driver"] = self.spec.get("odbc_driver") or "ODBC Driver 17 for SQL Server"
            query["TrustServerCertificate"] = "yes"
        if d == "oracle":
            return URL.create(driver, username=self.spec.get("user") or None, password=self.secret() or None,
                              host=self.spec.get("host") or "localhost",
                              port=int(self.spec.get("port") or DIALECTS[d][2]),
                              query={"service_name": self.spec.get("database") or ""})
        return URL.create(driver, username=self.spec.get("user") or None, password=self.secret() or None,
                          host=self.spec.get("host") or "localhost",
                          port=int(self.spec.get("port") or DIALECTS[d][2]),
                          database=self.spec.get("database") or None, query=query)

    @property
    def engine(self):
        with self._lock:
            if self._engine is None:
                from sqlalchemy import create_engine, event
                kw: dict = {"pool_pre_ping": True, "future": True}
                if self.dialect == "sqlite":
                    self.sqlite_path().parent.mkdir(parents=True, exist_ok=True)
                    kw["connect_args"] = {"check_same_thread": False, "timeout": 15}
                else:
                    kw["pool_recycle"] = 1800
                try:
                    self._engine = create_engine(self.url(), **kw)
                except Exception as e:  # missing driver etc.
                    raise BackendError(f"{self.label}: {e}") from e
                if self.dialect == "sqlite":
                    @event.listens_for(self._engine, "connect")
                    def _pragmas(dbapi_conn, _rec):
                        cur = dbapi_conn.cursor()
                        cur.execute("PRAGMA journal_mode=WAL")
                        cur.execute("PRAGMA foreign_keys=ON")
                        cur.close()
            return self._engine

    def close(self) -> None:
        with self._lock:
            if self._engine is not None:
                self._engine.dispose()
                self._engine = None
                self._tables.clear()

    def test(self) -> str:
        from sqlalchemy import text
        try:
            with self.engine.connect() as c:
                c.execute(text("SELECT 1" if self.dialect != "oracle" else "SELECT 1 FROM DUAL"))
        except Exception as e:
            raise BackendError(f"Cannot connect to {self.label}: {e}") from e
        where = str(self.sqlite_path()) if self.dialect == "sqlite" else (self.spec.get("host") or self.spec.get("url", ""))
        return f"Connected ({self.kind_label}: {where})"

    # -- tables --------------------------------------------------------------------
    def _phys(self, t: Table) -> str:
        return f"{self.prefix}{t.name}"

    def _sa_table(self, t: Table):
        from sqlalchemy import BigInteger, Column, Float, Integer, MetaData, String, Table as SATable, Text
        key = t.name
        if key not in self._tables:
            md = MetaData()
            cols = []
            for c in t.all_columns:
                if c.name == "id":
                    cols.append(Column("id", String(32), primary_key=True))
                elif c.type in ("int", "money"):
                    cols.append(Column(c.name, BigInteger))
                elif c.type == "float":
                    cols.append(Column(c.name, Float))
                elif c.type == "bool":
                    cols.append(Column(c.name, Integer))
                elif c.type in ("date", "datetime", "choice"):
                    cols.append(Column(c.name, String(40)))
                else:
                    cols.append(Column(c.name, Text))
            self._tables[key] = SATable(self._phys(t), md, *cols)
        return self._tables[key]

    def ensure_table(self, t: Table) -> None:
        from sqlalchemy import inspect, text
        sa = self._sa_table(t)
        try:
            sa.metadata.create_all(self.engine, tables=[sa])
            have = {c["name"] for c in inspect(self.engine).get_columns(self._phys(t))}
            missing = [c for c in sa.columns if c.name not in have]
            if missing:
                with self.engine.begin() as conn:
                    for col in missing:
                        ctype = col.type.compile(dialect=self.engine.dialect)
                        conn.execute(text(f'ALTER TABLE {self._q(self._phys(t))} ADD COLUMN {self._q(col.name)} {ctype}'))
        except BackendError:
            raise
        except Exception as e:
            raise BackendError(f"{self.label}: could not create table {self._phys(t)}: {e}") from e

    def _q(self, name: str) -> str:
        return self.engine.dialect.identifier_preparer.quote(name)

    # -- reading -------------------------------------------------------------------
    def all_rows(self, t: Table) -> list[dict]:
        sa = self._sa_table(t)
        with self.engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(sa.select())]

    def find(self, t: Table, where: dict[str, Any]) -> list[dict]:
        sa = self._sa_table(t)
        stmt = sa.select()
        for k, v in where.items():
            col = sa.c[k]
            stmt = stmt.where(col.is_(None) if v is None else col == v)
        with self.engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(stmt)]

    def count(self, t: Table) -> int:
        from sqlalchemy import func, select
        sa = self._sa_table(t)
        with self.engine.connect() as c:
            return int(c.execute(select(func.count()).select_from(sa)).scalar() or 0)

    # -- writing -------------------------------------------------------------------
    def insert(self, t: Table, row: dict) -> None:
        sa = self._sa_table(t)
        with self.engine.begin() as c:
            c.execute(sa.insert().values(**row))

    def update(self, t: Table, row_id: str, changes: dict) -> None:
        if not changes:
            return
        sa = self._sa_table(t)
        with self.engine.begin() as c:
            c.execute(sa.update().where(sa.c.id == row_id).values(**changes))

    def delete(self, t: Table, row_id: str) -> None:
        sa = self._sa_table(t)
        with self.engine.begin() as c:
            c.execute(sa.delete().where(sa.c.id == row_id))

    def upsert_many(self, t: Table, rows: list[dict]) -> None:
        if not rows:
            return
        sa = self._sa_table(t)
        with self.engine.begin() as c:
            ids = [r["id"] for r in rows]
            existing = set()
            for i in range(0, len(ids), 500):
                existing |= {x for (x,) in c.execute(sa.select().with_only_columns(sa.c.id).where(sa.c.id.in_(ids[i:i + 500])))}
            new = [r for r in rows if r["id"] not in existing]
            if new:
                c.execute(sa.insert(), new)
            for r in rows:
                if r["id"] in existing:
                    c.execute(sa.update().where(sa.c.id == r["id"]).values(**{k: v for k, v in r.items() if k != "id"}))

    def delete_all(self, t: Table) -> None:
        sa = self._sa_table(t)
        with self.engine.begin() as c:
            c.execute(sa.delete())

    def replace_all(self, t: Table, rows: list[dict]) -> None:
        sa = self._sa_table(t)
        with self.engine.begin() as c:  # one transaction: all or nothing
            c.execute(sa.delete())
            if rows:
                c.execute(sa.insert(), rows)

    # -- extras --------------------------------------------------------------------
    def local_files(self) -> list[Path]:
        return [self.sqlite_path()] if self.dialect == "sqlite" and self.sqlite_path().exists() else []

    def raw_table_names(self) -> list[str]:
        from sqlalchemy import inspect
        return sorted(inspect(self.engine).get_table_names())

    def run_sql(self, sql: str, allow_write: bool = False) -> dict:
        from sqlalchemy import text
        sql = (sql or "").strip().rstrip(";")
        if not sql:
            raise BackendError("Enter a query.")
        if not allow_write and not _READ_ONLY.match(sql):
            raise BackendError("Only read queries (SELECT ...) are allowed. Tick 'Allow changes' to run other statements.")
        with self.engine.connect() as c:
            trans = c.begin()
            try:
                res = c.execute(text(sql))
                if res.returns_rows:
                    cols = list(res.keys())
                    rows = [list(r) for r in res.fetchmany(5000)]
                    out = {"columns": cols, "rows": rows, "rowcount": len(rows), "message": f"{len(rows)} row(s)"}
                else:
                    out = {"columns": [], "rows": [], "rowcount": res.rowcount,
                           "message": f"OK - {res.rowcount} row(s) affected."}
                if allow_write:
                    trans.commit()
                else:
                    trans.rollback()
                return out
            except Exception as e:
                trans.rollback()
                raise BackendError(str(e)) from e

    def backup_sqlite(self, dest: Path) -> None:
        """Consistent copy of the SQLite file (safe while the app is using it)."""
        import sqlite3
        src = sqlite3.connect(str(self.sqlite_path()))
        try:
            dst = sqlite3.connect(str(dest))
            with dst:
                src.backup(dst)
            dst.close()
        finally:
            src.close()
