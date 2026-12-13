"""The Store: one primary backend + mirrors, with audit log, undo, sync queue and backups.

Use it for every record read/write::

    store.list("transactions", where={"period": "007"})
    row = store.insert("transactions", {...})          # returns the stored row (with id)
    store.update("transactions", row["id"], {"amount": 5000})
    store.delete("transactions", row["id"])            # financial tables are voided
    store.undo()

Writes go to the primary first (errors raise), then to each enabled mirror. Mirror failures are
queued in data/sync_queue.json and retried by ``retry_queue()`` (Sync menu / timer).
"""
from __future__ import annotations

import datetime as dt
import getpass
import json
import logging
import shutil
import threading
from collections import deque
from pathlib import Path
from typing import Any, Callable, Iterable

from .. import DATA_DIR
from . import codec
from .backends import Backend, BackendError, make_backend
from .schema import TABLES, Table, table as get_table

log = logging.getLogger("finance_app")

DEFAULT_STORAGE = {
    "primary": "local",
    "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": "data/finance.db",
         "label": "This computer (SQLite)", "enabled": True},
    ],
}


class SyncQueue:
    """Mirror writes that failed, persisted so they survive a restart."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self.items: list[dict] = []
        try:
            if path.exists():
                self.items = json.loads(path.read_text(encoding="utf-8")) or []
        except (OSError, ValueError):
            self.items = []

    def _save(self) -> None:
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.items, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as e:
            log.warning("could not save sync queue: %s", e)

    def add(self, backend_id: str, op: str, table: str, payload: dict, error: str) -> None:
        with self._lock:
            self.items.append({"backend": backend_id, "op": op, "table": table, "payload": payload,
                               "error": error, "tries": 1, "ts": codec.now_iso()})
            self._save()

    def pending(self, backend_id: str | None = None) -> list[dict]:
        with self._lock:
            return [i for i in self.items if backend_id is None or i["backend"] == backend_id]

    def replace(self, items: list[dict]) -> None:
        with self._lock:
            self.items = items
            self._save()

    def drop_backend(self, backend_id: str) -> None:
        with self._lock:
            self.items = [i for i in self.items if i["backend"] != backend_id]
            self._save()


class Store:
    def __init__(self, cfg, data_dir: Path | None = None):
        self.cfg = cfg
        self.data_dir = Path(data_dir or DATA_DIR)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.backends: dict[str, Backend] = {}
        self.backend_errors: dict[str, str] = {}
        self.primary_id = "local"
        self._ensured: set[tuple[str, str]] = set()
        self._listeners: list[Callable[[str], None]] = []
        self.undo_stack: deque = deque(maxlen=300)
        self.queue = SyncQueue(self.data_dir / "sync_queue.json")
        try:
            self.user = getpass.getuser()
        except Exception:  # noqa: BLE001
            self.user = "user"
        self.reload()

    # ================================================================== configuration
    def storage_config(self) -> dict:
        conf = self.cfg.get("storage") or {}
        if not conf.get("backends"):
            conf = json.loads(json.dumps(DEFAULT_STORAGE))
        return conf

    def reload(self) -> None:
        """(Re)build the backends from settings."""
        with self._lock:
            for b in self.backends.values():
                try:
                    b.close()
                except Exception:  # noqa: BLE001
                    pass
            self.backends.clear()
            self.backend_errors.clear()
            self._ensured.clear()
            conf = self.storage_config()
            for spec in conf.get("backends", []):
                if not spec.get("enabled", True) and spec.get("id") != conf.get("primary"):
                    continue
                try:
                    self.backends[spec["id"]] = make_backend(spec, self.cfg)
                except Exception as e:  # noqa: BLE001
                    self.backend_errors[spec["id"]] = str(e)
            self.primary_id = conf.get("primary") or "local"
            if self.primary_id not in self.backends:
                # never run without a primary: fall back to the local SQLite file
                err = self.backend_errors.get(self.primary_id, "not configured")
                log.warning("primary store %s unavailable (%s) - using local SQLite", self.primary_id, err)
                spec = DEFAULT_STORAGE["backends"][0]
                self.backends.setdefault(spec["id"], make_backend(spec, self.cfg))
                self.primary_id = spec["id"]

    @property
    def primary(self) -> Backend:
        return self.backends[self.primary_id]

    @property
    def mirrors(self) -> list[Backend]:
        return [b for i, b in self.backends.items() if i != self.primary_id]

    def backend(self, backend_id: str) -> Backend:
        if backend_id not in self.backends:
            raise BackendError(self.backend_errors.get(backend_id) or f"Storage '{backend_id}' is not enabled.")
        return self.backends[backend_id]

    def _ensure(self, b: Backend, t: Table) -> None:
        key = (b.id, t.name)
        if key not in self._ensured:
            b.ensure_table(t)
            self._ensured.add(key)

    def ensure_all(self, backend_id: str | None = None) -> None:
        """Create every table in a backend (primary by default)."""
        b = self.backend(backend_id) if backend_id else self.primary
        for t in TABLES.values():
            self._ensure(b, t)

    # ================================================================== events
    def subscribe(self, fn: Callable[[str], None]) -> None:
        self._listeners.append(fn)

    def unsubscribe(self, fn: Callable[[str], None]) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _emit(self, table: str) -> None:
        for fn in list(self._listeners):
            try:
                fn(table)
            except Exception:  # noqa: BLE001
                log.exception("store listener failed")

    # ================================================================== reading
    def list(self, table: str, where: dict | None = None, *, include_voided: bool = False,
             order_by: str | None = None, descending: bool | None = None,
             filter: Callable[[dict], bool] | None = None, limit: int | None = None) -> list[dict]:
        t = get_table(table)
        b = self.primary
        with self._lock:
            self._ensure(b, t)
        if where:
            unknown = [k for k in where if k not in t.column_names]
            if unknown:
                raise KeyError(f"{t.name} has no column(s) {unknown}")
        enc_where = codec.encode_row(t, where, partial=True) if where else None
        raw = b.find(t, enc_where) if enc_where else b.all_rows(t)
        rows = [codec.decode_row(t, r) for r in raw]
        if t.financial and not include_voided:
            rows = [r for r in rows if not r.get("voided")]
        if filter:
            rows = [r for r in rows if filter(r)]
        key = order_by or t.order_by
        desc = t.descending if descending is None else descending
        rows.sort(key=lambda r: _sort_key(r.get(key)), reverse=desc)
        return rows[:limit] if limit else rows

    def get(self, table: str, row_id: str) -> dict | None:
        t = get_table(table)
        with self._lock:
            self._ensure(self.primary, t)
        r = self.primary.get(t, row_id)
        return codec.decode_row(t, r) if r else None

    def find_one(self, table: str, **where) -> dict | None:
        rows = self.list(table, where=where, include_voided=True)
        return rows[0] if rows else None

    def count(self, table: str) -> int:
        t = get_table(table)
        with self._lock:
            self._ensure(self.primary, t)
        return self.primary.count(t)

    # ================================================================== writing
    def insert(self, table: str, row: dict, *, audit: bool = True, undoable: bool = True) -> dict:
        return self.insert_many(table, [row], audit=audit, undoable=undoable)[0]

    def insert_many(self, table: str, rows: Iterable[dict], *, audit: bool = True,
                    undoable: bool = True) -> list[dict]:
        t = get_table(table)
        now = codec.now_iso()
        prepared = []
        for row in rows:
            r = dict(row)
            r.setdefault("id", codec.new_id())
            r["id"] = r["id"] or codec.new_id()
            r["created_at"] = r.get("created_at") or now
            r["updated_at"] = now
            if t.financial and r.get("voided") is None:
                r["voided"] = False
            codec.check_required(t, r)
            prepared.append(codec.encode_row(t, r))
        if not prepared:
            return []
        with self._lock:
            self._ensure(self.primary, t)
            self._number(t, prepared)
            if len(prepared) == 1:
                self.primary.insert(t, prepared[0])
            else:
                self.primary.upsert_many(t, prepared)
            for enc in prepared:
                self._mirror("insert", t, {"row": enc})
                if audit and t.name != "audit_log":
                    self._audit(t, enc["id"], "insert", None, enc)
                if undoable and t.name != "audit_log":
                    self.undo_stack.append(("insert", t.name, enc["id"], None))
        self._emit(t.name)
        return [codec.decode_row(t, e) for e in prepared]

    def _number(self, t: Table, prepared: list[dict], existing: list[dict] | None = None) -> None:
        """Give rows without one the next number of each ``auto`` column, counted per ``auto_scope`` value.
        Numbers are never reused: voided rows keep theirs. Call with the lock held."""
        cols = [c for c in t.columns if c.auto]
        if not cols or not any(r.get(c.name) is None for r in prepared for c in cols):
            return
        existing = self.primary.all_rows(t) if existing is None else existing
        for c in cols:
            tops: dict[str, int] = {}
            for r in list(existing) + prepared:
                n = codec.decode_value("int", r.get(c.name))
                if isinstance(n, int):
                    k = _scope_key(r.get(c.auto_scope)) if c.auto_scope else ""
                    tops[k] = max(tops.get(k, 0), n)
            for r in prepared:
                if r.get(c.name) is None:
                    k = _scope_key(r.get(c.auto_scope)) if c.auto_scope else ""
                    tops[k] = tops.get(k, 0) + 1
                    r[c.name] = tops[k]

    def update(self, table: str, row_id: str, changes: dict, *, audit: bool = True,
               undoable: bool = True) -> dict:
        t = get_table(table)
        changes = {k: v for k, v in changes.items() if k not in ("id", "created_at")}
        with self._lock:
            self._ensure(self.primary, t)
            before = self.primary.get(t, row_id)
            if before is None:
                raise BackendError(f"{t.label}: record {row_id} no longer exists.")
            merged = codec.decode_row(t, before)
            merged.update(changes)
            codec.check_required(t, merged)
            for c in t.columns:          # moved to another period: take the next number there
                if (c.auto and c.auto_scope in changes and c.name not in changes
                        and _scope_key(changes[c.auto_scope]) != _scope_key(before.get(c.auto_scope))):
                    probe = {c.auto_scope: changes[c.auto_scope], c.name: None}
                    self._number(t, [probe], [r for r in self.primary.all_rows(t) if r.get("id") != row_id])
                    changes = {**changes, c.name: probe[c.name]}
            enc = codec.encode_row(t, {**changes, "updated_at": codec.now_iso()}, partial=True)
            self.primary.update(t, row_id, enc)
            self._mirror("update", t, {"id": row_id, "changes": enc})
            old_part = {k: before.get(k) for k in enc}
            if audit:
                self._audit(t, row_id, "update", old_part, enc)
            if undoable:
                self.undo_stack.append(("update", t.name, row_id, old_part))
        self._emit(t.name)
        return codec.decode_row(t, {**before, **enc})

    def bulk_update(self, table: str, changes_by_id: dict[str, dict], *, note: str = "") -> int:
        """Apply many small changes in one write per backend (no per-row audit or undo; one audit line)."""
        t = get_table(table)
        if not changes_by_id:
            return 0
        now = codec.now_iso()
        with self._lock:
            self._ensure(self.primary, t)
            rows = []
            for raw in self.primary.all_rows(t):
                ch = changes_by_id.get(str(raw.get("id")))
                if ch:
                    enc = {c: raw.get(c) for c in t.column_names}
                    enc.update(codec.encode_row(t, {k: v for k, v in ch.items() if k not in ("id", "created_at")},
                                                partial=True))
                    enc["updated_at"] = now
                    rows.append(enc)
            if not rows:
                return 0
            self.primary.upsert_many(t, rows)
            self._mirror("upsert_many", t, {"rows": rows})
            self._audit(t, "*", "bulk-update", None, {"rows": len(rows), "note": note})
        self._emit(t.name)
        return len(rows)

    def delete(self, table: str, row_id: str, *, hard: bool = False, audit: bool = True,
               undoable: bool = True) -> str:
        """Delete a record. Financial tables are *voided* unless ``hard=True``. Returns 'voided'/'deleted'."""
        t = get_table(table)
        if t.financial and not hard:
            self.update(table, row_id, {"voided": True}, audit=False, undoable=False)
            with self._lock:
                if audit:
                    self._audit(t, row_id, "void", {"voided": 0}, {"voided": 1})
                if undoable:
                    self.undo_stack.append(("update", t.name, row_id, {"voided": 0}))
            return "voided"
        with self._lock:
            self._ensure(self.primary, t)
            before = self.primary.get(t, row_id)
            if before is None:
                return "deleted"
            self.primary.delete(t, row_id)
            self._mirror("delete", t, {"id": row_id})
            if audit and t.name != "audit_log":
                self._audit(t, row_id, "delete", before, None)
            if undoable and t.name != "audit_log":
                self.undo_stack.append(("delete", t.name, row_id, before))
        self._emit(t.name)
        return "deleted"

    def replace_all(self, table: str, rows: Iterable[dict], *, note: str = "") -> int:
        """Replace a whole table (e.g. a fresh transfer instance). Atomic on SQL primaries."""
        t = get_table(table)
        now = codec.now_iso()
        prepared = []
        for row in rows:
            r = dict(row)
            r["id"] = r.get("id") or codec.new_id()
            r["created_at"] = r.get("created_at") or now
            r["updated_at"] = now
            prepared.append(codec.encode_row(t, r))
        with self._lock:
            self._ensure(self.primary, t)
            self.primary.replace_all(t, prepared)
            self._mirror("replace_all", t, {"rows": prepared})
            self._audit(t, "*", "replace", None, {"rows": len(prepared), "note": note})
            self.undo_stack.clear()  # a bulk replace cannot be undone row by row
        self._emit(t.name)
        return len(prepared)

    def upsert(self, table: str, row: dict, key: Iterable[str] | None = None) -> dict:
        """Update the record matching the natural key (or ``key`` fields), else insert."""
        t = get_table(table)
        fields = tuple(key or t.natural_key)
        if fields and all(row.get(f) not in (None, "") for f in fields):
            hit = self.find_one(table, **{f: row[f] for f in fields})
            if hit:
                return self.update(table, hit["id"], {k: v for k, v in row.items() if k != "id"})
        return self.insert(table, row)

    # ================================================================== undo / audit
    def can_undo(self) -> bool:
        return bool(self.undo_stack)

    def undo(self) -> str | None:
        """Reverse the most recent change. Returns a description, or None if nothing to undo."""
        with self._lock:
            if not self.undo_stack:
                return None
            op, tname, row_id, before = self.undo_stack.pop()
            t = get_table(tname)
            if op == "insert":
                self.primary.delete(t, row_id)
                self._mirror("delete", t, {"id": row_id})
                self._audit(t, row_id, "undo-insert", None, None)
                msg = f"Removed the new {t.label.lower()} record"
            elif op == "update":
                enc = dict(before)
                enc["updated_at"] = codec.now_iso()
                self.primary.update(t, row_id, enc)
                self._mirror("update", t, {"id": row_id, "changes": enc})
                self._audit(t, row_id, "undo-update", None, enc)
                msg = f"Restored the previous values in {t.label.lower()}"
            else:  # delete
                self.primary.insert(t, before)
                self._mirror("insert", t, {"row": before})
                self._audit(t, row_id, "undo-delete", None, before)
                msg = f"Restored the deleted {t.label.lower()} record"
        self._emit(tname)
        return msg

    def _audit(self, t: Table, row_id: str, action: str, old: Any, new: Any) -> None:
        at = TABLES["audit_log"]
        try:
            entry = codec.encode_row(at, {
                "id": codec.new_id(), "ts": codec.now_iso(), "user": self.user, "table_name": t.name,
                "record_id": row_id, "action": action, "old": old, "new": new,
                "created_at": codec.now_iso(), "updated_at": codec.now_iso(),
            })
            self._ensure(self.primary, at)
            self.primary.insert(at, entry)
            self._mirror("insert", at, {"row": entry})
        except Exception as e:  # noqa: BLE001 - auditing must never block the real change
            log.warning("audit write failed: %s", e)

    # ================================================================== mirrors / sync
    def _apply(self, b: Backend, op: str, t: Table, payload: dict) -> None:
        self._ensure(b, t)
        if op == "insert":
            b.upsert_many(t, [payload["row"]])
        elif op == "update":
            if b.get(t, payload["id"]) is None:
                full = self.primary.get(t, payload["id"])
                if full:
                    b.upsert_many(t, [full])
            else:
                b.update(t, payload["id"], payload["changes"])
        elif op == "delete":
            b.delete(t, payload["id"])
        elif op == "replace_all":
            b.replace_all(t, payload["rows"])
        elif op == "upsert_many":
            b.upsert_many(t, payload["rows"])

    def _mirror(self, op: str, t: Table, payload: dict) -> None:
        for b in self.mirrors:
            # keep the order of changes: if this mirror already has a backlog, queue behind it
            if self.queue.pending(b.id):
                self.queue.add(b.id, op, t.name, payload, "waiting for earlier changes")
                continue
            try:
                self._apply(b, op, t, payload)
            except Exception as e:  # noqa: BLE001
                log.warning("mirror %s failed (%s %s): %s", b.id, op, t.name, e)
                self.queue.add(b.id, op, t.name, payload, str(e))

    def retry_queue(self) -> tuple[int, int]:
        """Retry queued mirror writes, in order. Returns (done, still_failing)."""
        done = 0
        with self._lock:
            remaining: list[dict] = []
            blocked: set[str] = set()
            for item in self.queue.pending():
                bid = item["backend"]
                if bid in blocked or bid not in self.backends:
                    remaining.append(item)
                    continue
                try:
                    self._apply(self.backends[bid], item["op"], get_table(item["table"]), item["payload"])
                    done += 1
                except Exception as e:  # noqa: BLE001
                    item["error"] = str(e)
                    item["tries"] = item.get("tries", 1) + 1
                    remaining.append(item)
                    blocked.add(bid)  # keep order: stop at the first failure for this mirror
            self.queue.replace(remaining)
        return done, len(remaining)

    def push_all(self, backend_id: str, tables: Iterable[str] | None = None,
                 progress: Callable[[int, int, str], None] | None = None) -> dict[str, int]:
        """Make a mirror an exact copy of the primary (per table)."""
        target = self.backend(backend_id)
        names = list(tables or TABLES)
        out = {}
        for i, name in enumerate(names):
            t = get_table(name)
            if progress:
                progress(i, len(names), t.label)
            with self._lock:
                self._ensure(self.primary, t)
                rows = self.primary.all_rows(t)
                self._ensure(target, t)
                target.replace_all(t, rows)
            out[name] = len(rows)
        self.queue.drop_backend(backend_id)
        return out

    def pull_all(self, backend_id: str, tables: Iterable[str] | None = None,
                 progress: Callable[[int, int, str], None] | None = None) -> dict[str, int]:
        """Copy records from another store into the primary (merge by id; existing ids are updated)."""
        source = self.backend(backend_id)
        names = list(tables or [n for n in TABLES if n != "audit_log"])
        out = {}
        for i, name in enumerate(names):
            t = get_table(name)
            if progress:
                progress(i, len(names), t.label)
            self._ensure(source, t)
            rows = [codec.encode_row(t, codec.decode_row(t, r)) for r in source.all_rows(t)]
            rows = [r for r in rows if r.get("id")]
            with self._lock:
                self._ensure(self.primary, t)
                self.primary.upsert_many(t, rows)
                for b in self.mirrors:
                    if b.id != backend_id:
                        try:
                            self._ensure(b, t)
                            b.upsert_many(t, rows)
                        except Exception as e:  # noqa: BLE001
                            self.queue.add(b.id, "replace_all", t.name, {"rows": self.primary.all_rows(t)}, str(e))
                self._audit(t, "*", "import", None, {"from": backend_id, "rows": len(rows)})
            out[name] = len(rows)
            self._emit(name)
        return out

    def status(self) -> list[dict]:
        """One line per configured store, for the Sync menu / banner."""
        out = []
        for spec in self.storage_config().get("backends", []):
            bid = spec["id"]
            role = "primary" if bid == self.primary_id else ("mirror" if bid in self.backends else "off")
            out.append({
                "id": bid, "label": spec.get("label") or bid, "kind": spec.get("kind"), "role": role,
                "error": self.backend_errors.get(bid, ""), "pending": len(self.queue.pending(bid)),
            })
        return out

    # ================================================================== backups
    def backup(self, reason: str = "manual") -> Path | None:
        """Copy local data files (SQLite, Excel, CSV) into data/backups/<timestamp>/."""
        root = Path(self.cfg.get("backup.folder") or (self.data_dir / "backups"))
        if not root.is_absolute():
            from .. import HOME_DIR
            root = HOME_DIR / root
        stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        dest = root / f"{stamp}_{reason}"
        copied = 0
        for b in self.backends.values():
            for f in b.local_files():
                f = Path(f)
                if not f.exists():
                    continue
                target = dest / b.id / f.name
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if f.is_dir():
                        shutil.copytree(f, target, dirs_exist_ok=True)
                    elif hasattr(b, "backup_sqlite") and f.suffix == ".db":
                        b.backup_sqlite(target)
                    else:
                        shutil.copy2(f, target)
                    copied += 1
                except Exception as e:  # noqa: BLE001
                    log.warning("backup of %s failed: %s", f, e)
        settings = self.cfg.path if hasattr(self.cfg, "path") else None
        if settings and Path(settings).exists():
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(settings, dest / "config.json")
        if not copied:
            return None
        self.cfg.set("backup.last", codec.now_iso())
        try:
            self.cfg.save()
        except Exception:  # noqa: BLE001
            pass
        self._prune_backups(root)
        return dest

    def _prune_backups(self, root: Path) -> None:
        keep = int(self.cfg.get("backup.keep") or 14)
        dirs = sorted([d for d in root.iterdir() if d.is_dir()], key=lambda d: d.name)
        for d in dirs[:-keep] if keep > 0 else []:
            shutil.rmtree(d, ignore_errors=True)

    def auto_backup_if_due(self) -> Path | None:
        if not self.cfg.get("backup.enabled", True):
            return None
        last = self.cfg.get("backup.last")
        if last:
            try:
                if dt.datetime.now() - dt.datetime.fromisoformat(last) < dt.timedelta(hours=24):
                    return None
            except ValueError:
                pass
        return self.backup("auto")

    def close(self) -> None:
        for b in self.backends.values():
            try:
                b.close()
            except Exception:  # noqa: BLE001
                pass


def _scope_key(v: Any) -> str:
    """'7', '07' and '007' count as the same period."""
    s = str(v if v is not None else "").strip()
    return str(int(s)) if s.isdigit() else s.lower()


def _sort_key(v: Any):
    if v is None:
        return (0, "")
    if isinstance(v, bool):
        return (1, int(v))
    if isinstance(v, (int, float)):
        return (1, v)
    return (2, str(v).lower())


def test_backend_spec(spec: dict, cfg) -> str:
    """Build a backend from an unsaved spec, connect, create the tables, and report."""
    b = make_backend(spec, cfg)
    try:
        msg = b.test()
        for t in TABLES.values():
            b.ensure_table(t)
        return msg + " - tables ready."
    finally:
        b.close()
