"""Review queue: pending working-fund transactions from the phone portal (MongoDB) and the old AWS app.

Ports the working-fund ``local/`` Review Page (cloud.py, storage.py, zone_fetch.py, zone_pdf.py,
record.html, csv_batch.html) and the old DynamoDB/S3 flow.

Order of an approval: validate -> save attachments in data/receipts -> record in the store ->
(print) -> backup CSV -> mark the cloud copy as logged. Nothing in the cloud is changed until the
record is safely stored, and a cloud copy whose id is already recorded is never recorded twice.
"""
from __future__ import annotations

import base64
import csv
import io
import pickle
import datetime as dt
import html
import json
import logging
import re
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

from .. import DATA_DIR
from ..core import accounts
from ..core.office import fmt_amount, parse_amount
from ..core.runner import TaskContext
from . import working_fund as wf
from .wf_print import output_html, signature_svg

log = logging.getLogger("finance_app")

RECEIPT_DIR = DATA_DIR / "receipts"
DRIVE_DIR = DATA_DIR / "images_to_process"
DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
BACKUP_CSV = DATA_DIR / "wf_transaction_backup.csv"
BATCH_DIR = DATA_DIR / "printed-batches"
CSV_FIELDS = ["recorded_at", "mission", "fund_period", "beneficiary", "account_code", "account_name",
              "description", "amount", "currency", "method", "signed", "transaction_id", "record_id"]

SHORTCUTS = {
    "z": "Zone fund refill",
    "s": "Failed sacred fund withdrawal",
    "d": "District activity funds",
    "g": "Garment order",
    "p": "Prepaid power meter recharge",
}

_last_pending: list = []           # last queue fetched (the dashboard's "include pending" mode)
_pending_lock = threading.Lock()


def last_pending() -> list:
    with _pending_lock:
        return list(_last_pending)


def _set_last_pending(items: list) -> None:
    with _pending_lock:
        _last_pending[:] = items


# =============================================================================== pending transaction
@dataclass
class PendingTx:
    id: str
    source: str                      # 'portal' | 'aws'
    mission: str = ""
    beneficiary: str = ""
    account_code: str = ""
    account_name: str = ""
    description: str = ""
    amount: int = 0
    currency: str = "XOF"
    method: str = ""                 # cash | wave | orange | ''
    recorded_at: str = ""            # local ISO timestamp
    period_hint: str = ""            # AWS items carry their period
    receipt_main: bytes = b""
    receipt_second: bytes = b""
    receipt_main_name: str = ""      # AWS: S3 keys
    receipt_second_name: str = ""
    signature: dict | None = None
    location: dict | None = None
    zone_fund: dict | None = None
    zone_pdf: bytes = b""
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def date(self) -> str:
        return (self.recorded_at or "")[:10]

    @property
    def label(self) -> str:
        return f"{self.beneficiary} - {fmt_amount(self.amount)} {self.currency}"


def _bytes(v: Any) -> bytes:
    """Mongo Binary / bytes / 'data:...;base64,...' / plain base64 -> bytes."""
    if not v:
        return b""
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v)
    if isinstance(v, str):
        b64 = v.split(",", 1)[1] if v.startswith("data:") and "," in v else v
        try:
            return base64.b64decode(b64)
        except (ValueError, TypeError):
            return b""
    try:
        return bytes(v)
    except (TypeError, ValueError):
        return b""


def _local_iso(v: Any) -> str:
    """Mongo datetimes are UTC (naive) and portal strings end in Z: show them in local time."""
    if not v:
        return ""
    if isinstance(v, dt.datetime):
        d = v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
        return d.astimezone().replace(tzinfo=None, microsecond=0).isoformat()
    s = str(v).strip()
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is not None:
            d = d.astimezone().replace(tzinfo=None)
        return d.replace(microsecond=0).isoformat()
    except ValueError:
        pass
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s[:10], fmt).isoformat()
        except ValueError:
            continue
    return s


def from_mongo(doc: dict) -> PendingTx:
    recorded = doc.get("clientCreatedAt") or doc.get("createdAt") or doc.get("recordedAt")
    try:
        amount = int(round(float(doc.get("amount") or 0)))
    except (TypeError, ValueError):
        amount = 0
    zf = doc.get("zoneFund") if isinstance(doc.get("zoneFund"), dict) else None
    return PendingTx(
        id=str(doc.get("_id") or doc.get("id") or ""), source="portal", mission=str(doc.get("mission") or ""),
        beneficiary=str(doc.get("beneficiary") or ""), account_code=str(doc.get("accountCode") or ""),
        account_name=str(doc.get("accountName") or ""), description=str(doc.get("description") or ""),
        amount=amount, currency=str(doc.get("currency") or "XOF"), method=wf.method_key(doc.get("method")),
        recorded_at=_local_iso(recorded), receipt_main=_bytes(doc.get("receiptImage")),
        receipt_second=_bytes(doc.get("secondReceiptImage") or doc.get("waveReceiptImage")),
        signature=doc.get("signature") if isinstance(doc.get("signature"), dict) else None,
        location=doc.get("location") if isinstance(doc.get("location"), dict) else None,
        zone_fund=zf, zone_pdf=_bytes(doc.get("zoneFundPdf")),
    )


# =============================================================================== MongoDB (phone portal)
class MongoSource:
    """The working-fund portal's MongoDB Atlas collection, limited to this mission."""

    name = "portal"
    label = "Phone portal"

    def __init__(self, cfg, client=None):
        self.cfg = cfg
        self.uri = cfg.get_secret("cloud.mongodb_uri") if client is None else ""
        self.db_name = cfg.get("cloud.mongodb_db") or "workingfund"
        self.mission = (cfg.get("mission.cloud_key") or "").strip().lower()
        self._client = client

    def configured(self) -> bool:
        return self._client is not None or bool(self.uri and "USER:PASSWORD" not in self.uri)

    def _db(self):
        if self._client is None:
            if not self.configured():
                raise RuntimeError("Cloud is not set up.")
            from pymongo import MongoClient
            self._client = MongoClient(self.uri, serverSelectionTimeoutMS=8000)
        return self._client[self.db_name]

    @property
    def collection(self):
        return self._db()["transactions"]

    @property
    def settings_collection(self):
        return self._db()["system_settings"]

    def _key(self, tx_id: str):
        try:
            from bson import ObjectId
            return ObjectId(tx_id) if ObjectId.is_valid(tx_id) else tx_id
        except ImportError:  # pragma: no cover
            return tx_id

    def fetch(self) -> list[PendingTx]:
        if not self.mission:
            raise RuntimeError("Set the cloud key first.")
        docs = self.collection.find({"mission": self.mission, "logged": {"$ne": True}}).sort("createdAt", 1)
        return [from_mongo(d) for d in docs]

    def mark(self, tx: PendingTx, status: str, user: str = "") -> None:
        self.collection.update_one({"_id": self._key(tx.id)}, {"$set": {
            "logged": True, "loggedAt": dt.datetime.now(dt.timezone.utc), "status": status, "loggedBy": user}})

    def unmark(self, tx: PendingTx) -> None:
        self.collection.update_one({"_id": self._key(tx.id)}, {"$set": {"logged": False},
                                                               "$unset": {"loggedAt": "", "status": "", "loggedBy": ""}})

    def count_logged_older_than(self, days: int) -> int:
        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=int(days))
        return self.collection.count_documents({"mission": self.mission, "logged": True, "loggedAt": {"$lt": cutoff}})

    def purge_logged(self, days: int) -> int:
        """Delete this mission's logged transactions older than ``days`` (frees Atlas space - receipts are big)."""
        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=int(days))
        res = self.collection.delete_many({"mission": self.mission, "logged": True, "loggedAt": {"$lt": cutoff}})
        return int(res.deleted_count)

    def close(self) -> None:
        if self._client is not None and self.uri:
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass


# =============================================================================== AWS (old cloud app)
def friendly_aws_error(e: BaseException) -> str:
    name, msg = e.__class__.__name__, str(e)
    low = msg.lower()
    if (name in ("NoCredentialsError", "PartialCredentialsError", "TokenRetrievalError", "CredentialRetrievalError")
            or "expiredtoken" in low or "security token" in low or "unrecognizedclient" in low
            or "invalidclienttokenid" in low or "could not load credentials" in low):
        return ("The AWS session is missing or has expired.\n"
                "Open a terminal and run  aws login  (or  aws sso login ), then try again.\n\n" + msg)
    if "accessdenied" in low or "not authorized" in low:
        return f"AWS refused access ({name}). Check that you are signed in to the right account.\n\n{msg}"
    if "endpointconnectionerror" in name.lower() or "could not connect" in low:
        return f"Cannot reach AWS - check the internet connection.\n\n{msg}"
    return msg


class AWSSource:
    """The old DynamoDB table + S3 receipt bucket. Receipts are copied into data/receipts on fetch."""

    name = "aws"
    label = "AWS app"

    def __init__(self, cfg, table=None, s3=None):
        self.cfg = cfg
        self._table = table
        self._s3 = s3

    @property
    def table(self):
        if self._table is None:
            import boto3
            self._table = boto3.resource("dynamodb", region_name=self.cfg.get("aws.region")).Table(self.cfg.get("aws.table"))
        return self._table

    @property
    def s3(self):
        if self._s3 is None:
            import boto3
            self._s3 = boto3.client("s3", region_name=self.cfg.get("aws.region"))
        return self._s3

    def _download(self, key: str) -> bytes:
        if not key:
            return b""
        RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
        dest = RECEIPT_DIR / Path(key).name                 # never trust a path from the cloud
        if not dest.exists() or dest.stat().st_size == 0:
            self.s3.download_file(self.cfg.get("aws.bucket"), key, str(dest))
        return dest.read_bytes() if dest.exists() else b""

    def fetch(self) -> list[PendingTx]:
        try:
            resp = self.table.scan()
            items = list(resp.get("Items", []))
            while "LastEvaluatedKey" in resp:
                resp = self.table.scan(ExclusiveStartKey=resp["LastEvaluatedKey"])
                items.extend(resp.get("Items", []))
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(friendly_aws_error(e)) from e
        out = []
        for item in items:
            amount = item.get("amount")
            if isinstance(amount, Decimal):
                amount = int(amount)
            try:
                amount = int(parse_amount(amount)) if amount not in (None, "") else 0
            except ValueError:
                amount = 0
            tx = PendingTx(id=str(item.get("id")), source="aws", beneficiary=str(item.get("name") or ""),
                           description=str(item.get("reason") or ""), amount=amount,
                           recorded_at=_local_iso(item.get("date")), period_hint=str(item.get("working_fund") or ""),
                           receipt_main_name=str(item.get("receipt_file") or ""),
                           receipt_second_name=str(item.get("wave_recipt_file") or ""),   # sic - cloud app spelling
                           raw=dict(item))
            for attr, key in (("receipt_main", tx.receipt_main_name), ("receipt_second", tx.receipt_second_name)):
                try:
                    setattr(tx, attr, self._download(key))
                except Exception as e:  # noqa: BLE001 - the transaction can still be reviewed
                    log.warning("AWS receipt %s: %s", key, e)
            if tx.receipt_second_name:
                tx.method = "wave"
            out.append(tx)
        return sorted(out, key=lambda t: t.recorded_at)

    def mark(self, tx: PendingTx, status: str, user: str = "") -> None:
        """Remove the item (and its S3 receipts - local copies are kept in data/receipts)."""
        bucket = self.cfg.get("aws.bucket")
        for key in (tx.receipt_main_name, tx.receipt_second_name):
            if key and (RECEIPT_DIR / Path(key).name).exists():
                try:
                    self.s3.delete_object(Bucket=bucket, Key=key)
                except Exception as e:  # noqa: BLE001
                    log.warning("could not delete S3 %s: %s", key, e)
        self.table.delete_item(Key={"id": tx.raw.get("id", tx.id)})

    def unmark(self, tx: PendingTx) -> None:
        """Put the item (and its receipts) back so it shows up again."""
        bucket = self.cfg.get("aws.bucket")
        for key in (tx.receipt_main_name, tx.receipt_second_name):
            local = RECEIPT_DIR / Path(key).name if key else None
            if local and local.exists():
                self.s3.upload_file(str(local), bucket, key)
        self.table.put_item(Item=tx.raw)

    def close(self) -> None:
        pass


def make_sources(cfg) -> list:
    """The sources switched on in Settings -> Cloud (patched in tests)."""
    out = []
    if cfg.get("cloud.use_mongodb", True):
        out.append(MongoSource(cfg))
    if cfg.get("cloud.use_aws", False):
        out.append(AWSSource(cfg))
    return out


def fetch_pending(ctx: TaskContext, sources: Iterable) -> tuple[list[PendingTx], list[str]]:
    """All pending transactions from every source; problems are returned, not raised (one source may be down)."""
    items: list[PendingTx] = []
    problems: list[str] = []
    for src in sources:
        ctx.check_cancelled()
        try:
            got = src.fetch()
            ctx.log(f"{src.label}: {len(got)} waiting.")
            items.extend(got)
        except Exception as e:  # noqa: BLE001
            problems.append(f"{src.label}: {e}")
            ctx.warn(f"{src.label}: {e}")
    items.sort(key=lambda t: t.recorded_at or "")
    _set_last_pending(items)
    return items, problems


# =============================================================================== zone fund sheets
KNOWN_SANTE_GID = {
    "1Jp4RffstqgIxuAb4CbBN0ikxA3nQO6tGv_p8J1bfrF4": 658531995, "1cDYRJyi3Sqe5iDITLbDkOghEViAZlj5Z6RRWAexIoWM": 658531995,
    "1HZcQGjeLpC0F63PWoml_UaLfmwnv1MOCUHW71XvjMng": 658531995, "1Jx6putFazFdxYTLYwCoHS3nRQychHltsBN-4-760_PQ": 658531995,
    "1-OLP-X8jbQm4NHlGDU7Vj8AkogOyL7HaloJBbYF6pY0": 658531995, "1NEtjRwH4CRz1zXC5oVfFhvEvyaUDeJs478SoMz0As_U": 658531995,
    "1CHpqMSP1y7kEUoFCBZkLIIQ2_GPaxzBmtmImb5pcvL0": 658531995, "1UKvvKByCMBaI0kgffLnjgSRXqmofp9jfBsa7RdQmY5w": 658531995,
    "1rZkSwu2LYTCCQaPyf3XuhFBksfx6gk7t2yqY9aPFYwI": 658531995, "1Cs-HVbIG3KN1RkxfGO445p07pwkzPKPbu1fW2feo9Uw": 658531995,
    "19fzo1Kzn391Ykftj328ryUZ-wWvdmHMZRGop0eip7aA": 658531995, "1104oolng2z9YJ5A3fkNAisaKl0ICdDIl2wieYtawXRQ": 2088481288,
    "1ZC4ksK9xMx56_aTOE_HIXr7NW5eNqk25tapPRac_j3s": 658531995, "1_6O0avBkKAZuhQNURwcmgZq7ha5OLueFN0ImnToYjmQ": 658531995,
    "1RUWhBEReDDza_KAOPzttHDLmt6QLklo5ix3-RVn70_Q": 658531995, "1nCtM76q-uXYQqBBzvM9WbVY_HS3yy-CEp7Y-2qdQzeE": 658531995,
}
_SHEET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{20,}$")
_UA = "Mozilla/5.0 (Finance App review queue)"
_gid_cache: dict[str, dict[str, int]] = {}


def _export_url(sheet_id: str, gid: int) -> str:
    return (f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=pdf&gid={gid}"
            "&portrait=true&fitw=true&gridlines=false&sheetnames=false&printtitle=false&pagenumbers=false")


def _open(url: str, timeout: float = 6):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": _UA}), timeout=timeout)  # noqa: S310


def _resolve_tab_gid(sheet_id: str, tab: str) -> int | None:
    if sheet_id in _gid_cache and tab in _gid_cache[sheet_id]:
        return _gid_cache[sheet_id][tab]
    try:
        with _open(f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit") as r:
            page = r.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return None
    mapping = {m.group(2).strip(): int(m.group(1)) for m in
               re.finditer(r'\\"(\d+)\\",\[\{\\"1\\":\[\[\d+,\d+,\\"([A-Z][A-Z ]*)\\"\]', page)}
    _gid_cache[sheet_id] = mapping
    return mapping.get(tab)


def resolve_gid(sheet_id: str, ztype: str, store=None) -> int | None:
    """transport = first tab (0); sante = the zones table's SANTE gid, else the known list, else look it up."""
    t = (ztype or "").lower()
    if t == "transport":
        return 0
    if t != "sante":
        return None
    if store is not None:
        try:
            for z in store.list("zones"):
                if z.get("sheet_id") == sheet_id and str(z.get("sante_gid") or "").strip().isdigit():
                    return int(str(z["sante_gid"]).strip())
        except Exception:  # noqa: BLE001
            pass
    if sheet_id in KNOWN_SANTE_GID:
        return KNOWN_SANTE_GID[sheet_id]
    return _resolve_tab_gid(sheet_id, "SANTE")


def fetch_zone_pdf(sheet_id: str, ztype: str, store=None, retries: tuple = (0, 0.5, 1.5)) -> bytes:
    """The zone fund sheet as PDF bytes, or b'' if it could not be fetched (Google throttles bursts)."""
    if not sheet_id or not _SHEET_ID_RE.match(str(sheet_id)):
        return b""
    gid = resolve_gid(sheet_id, ztype, store)
    if gid is None:
        return b""
    url = _export_url(sheet_id, gid)
    for delay in retries:
        if delay:
            time.sleep(delay)
        try:
            with _open(url) as r:
                if "pdf" in (r.headers.get("Content-Type", "") or ""):
                    data = r.read()
                    if data:
                        return data
        except Exception as e:  # noqa: BLE001
            log.warning("zone sheet export failed: %s", e)
    return b""


def zone_pdf_for(tx: PendingTx, store=None) -> bytes:
    if tx.zone_pdf:
        return tx.zone_pdf
    zf = tx.zone_fund or {}
    pdf = fetch_zone_pdf(zf.get("sheetId", ""), zf.get("type", ""), store)
    if pdf:
        tx.zone_pdf = pdf
    return pdf


def pdf_to_pngs(pdf: bytes, zoom: float = 2.0, limit: int = 4) -> list[bytes]:
    """First pages of a PDF as PNG bytes (PyMuPDF). [] if it cannot be rendered."""
    if not pdf:
        return []
    try:
        import fitz
    except ImportError:
        return []
    out = []
    try:
        doc = fitz.open(stream=pdf, filetype="pdf")
        try:
            for i, page in enumerate(doc):
                if i >= limit:
                    break
                out.append(page.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).tobytes("png"))
        finally:
            doc.close()
    except Exception:  # noqa: BLE001
        return []
    return out


# =============================================================================== duplicates
def find_similar(store, beneficiary: str, amount: Any, exclude_cloud_id: str = "", limit: int = 8,
                 tolerance: int = 0) -> list[dict]:
    """Recorded transactions that share a name word or the amount (possible duplicates)."""
    want = set(wf.name_tokens(beneficiary))
    try:
        want_amount = int(amount)
    except (TypeError, ValueError):
        want_amount = None
    out, seen = [], set()
    for r in store.list("transactions", order_by="recorded_at", descending=True):
        if exclude_cloud_id and r.get("cloud_id") == exclude_cloud_id:
            continue
        row_amount = int(r.get("amount") or 0)
        name_hit = bool(want & set(wf.name_tokens(r.get("beneficiary"))))
        amount_hit = want_amount not in (None, 0) and abs(row_amount - want_amount) <= max(0, int(tolerance))
        if not (name_hit or amount_hit):
            continue
        key = (str(r.get("beneficiary") or "").strip().lower(), row_amount, r.get("date"))
        if key in seen:
            continue
        seen.add(key)
        out.append({**r, "match": "both" if name_hit and amount_hit else ("name" if name_hit else "amount")})
        if len(out) >= limit:
            break
    return out


# =============================================================================== shortcuts (old AWS app)
def detect_shortcut(text: str) -> str | None:
    r = (text or "").strip().lower()
    if r in SHORTCUTS:
        return r
    return "p" if "prepaid" in r else None


def apply_shortcut(fields: dict, code: str, *, zone_name: str = "", travel: bool = True,
                   beneficiary: str = "") -> dict:
    """The single-letter reasons of the old cloud app -> description / account / method."""
    out = dict(fields)
    if code == "z":
        if not zone_name.strip():
            raise ValueError("Enter the zone.")
        out["description"] = f"{zone_name.strip()} zone fund {'travel' if travel else 'health'} refill"
        out["account_code"] = "00" if travel else "51"
    elif code == "s":
        out.update(description="Failed to withdraw sacred funds", account_code="02", method="wave")
        if beneficiary.strip():
            out["beneficiary"] = beneficiary.strip()      # legacy bug overwrote the whole field dict here
    elif code == "d":
        out.update(description="District Activity Funds", account_code="02", method="wave")
    elif code == "g":
        out.update(description="Garment order", account_code="02", method="wave")
    elif code == "p":
        out.update(description=out.get("description") if "prepaid" in str(out.get("description", "")).lower()
                   else "Prepaid power meter recharge", account_code="03", method="wave")
    else:
        raise ValueError(f"Unknown shortcut '{code}'.")
    return out


# =============================================================================== validation / record
def validate_fields(f: dict) -> dict:
    """Clean the review panel values. Negative amounts are allowed (refunds), zero is not."""
    name = " ".join(str(f.get("beneficiary") or "").split())
    desc = str(f.get("description") or "").strip()
    if not name:
        raise ValueError("Enter the beneficiary.")
    raw = str(f.get("amount") if f.get("amount") is not None else "").strip()
    neg = raw.startswith("-")
    amount = parse_amount(raw.lstrip("-")) if raw else 0
    amount = -amount if neg else amount
    if amount == 0:
        raise ValueError("Enter the amount.")
    code = str(f.get("account_code") or "").strip()
    if not accounts.is_valid(code):
        raise ValueError("Choose an account.")
    method = wf.method_key(f.get("method"))
    if not method:
        raise ValueError("Choose a method.")
    date = f.get("date")
    if not isinstance(date, dt.date):
        from ..core.office import parse_dmy
        date = parse_dmy(str(date or ""))
    if not desc:
        raise ValueError("Enter a description.")
    return {"beneficiary": name, "description": desc, "amount": amount, "account_code": accounts.get(code).code,
            "method": method, "wave_account": (f.get("wave_account") or "").strip() if method == "wave" else "",
            "date": date}


def _ext(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"%PDF":
        return "pdf"
    if data.lstrip()[:4] in (b"<svg", b"<?xm"):
        return "svg"
    return "jpg"


def _safe_id(tx_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", tx_id)[:60] or "tx"


def save_attachments(tx: PendingTx, folder: Path | None = None) -> dict:
    """Write receipts / signature / zone sheet into data/receipts. Returns {kind: file name}."""
    folder = Path(folder or RECEIPT_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    out: dict[str, str] = {}
    base = f"{tx.source}_{_safe_id(tx.id)}"
    for kind, data, s3_name in (("main", tx.receipt_main, tx.receipt_main_name),
                                ("second", tx.receipt_second, tx.receipt_second_name)):
        if not data:
            continue
        if s3_name and (folder / Path(s3_name).name).exists():
            out[kind] = Path(s3_name).name               # AWS: already copied by fetch()
            continue
        name = f"{base}_{kind}.{_ext(data)}"
        (folder / name).write_bytes(data)
        out[kind] = name
    if tx.signature:
        name = f"{base}_signature.json"
        (folder / name).write_text(json.dumps(tx.signature, separators=(",", ":")), encoding="utf-8")
        out["signature"] = name
    if tx.zone_pdf:
        name = f"{base}_zone.pdf"
        (folder / name).write_bytes(tx.zone_pdf)
        out["zone_pdf"] = name
    return out


def _data_url(data: bytes) -> str:
    if not data:
        return ""
    mime = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf"}.get(_ext(data), "image/jpeg")
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def record_html(tx: PendingTx, clean: dict, *, period: str, record_id: str, exclude: Iterable[str] = (),
                zone_pages: Iterable[bytes] = (), printed_at: dt.datetime | None = None) -> str:
    """The printed transaction record (port of working-fund templates/record.html)."""
    esc = html.escape
    exclude = set(exclude)
    main = _data_url(tx.receipt_main) if "main" not in exclude else ""
    second = _data_url(tx.receipt_second) if "second" not in exclude else ""
    try:
        acct_name = accounts.get(clean["account_code"]).wf_label
    except KeyError:
        acct_name = tx.account_name or clean.get("account_code", "")
    amt = int(clean["amount"])
    amount_str = f"{'-' if amt < 0 else ''}{abs(amt):,} {tx.currency or 'XOF'}"
    d = clean["date"]
    date_iso, date_fr = d.strftime("%Y-%m-%d"), d.strftime("%d/%m/%Y")
    printed = (printed_at or dt.datetime.now()).strftime("%Y-%m-%d %H:%M")
    sig = signature_svg(tx.signature) if "signature" not in exclude else ""
    receipts = ""
    if main or second:
        receipts = '<div class="receipts-section">' + "".join(
            f'<div class="receipt-container"><img src="{src}" alt=""></div>' for src in (main, second) if src) + "</div>"
    zones = "".join(f'<div class="zone-print-page"><img src="{_data_url(p)}" alt=""></div>' for p in zone_pages)
    blank = ('<tr style="height: 30px;"><td class="no-top-border no-bottom-border">&nbsp;</td>'
             '<td class="no-top-border no-bottom-border"></td><td class="no-top-border no-bottom-border"></td></tr>')
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Transaction Record</title>
<style>
@page {{ size: A4; margin: 0; }}
body {{ font-family: Calibri, Arial, sans-serif; margin: 0; padding: 0; width: 210mm; }}
.page-container {{ width: 100%; height: 296mm; display: flex; flex-direction: column; position: relative; }}
.zone-print-page {{ page-break-before: always; width: 210mm; height: 297mm; display: flex; align-items: center;
  justify-content: center; padding: 8mm; box-sizing: border-box; }}
.zone-print-page img {{ max-width: 100%; max-height: 100%; object-fit: contain; }}
.watermark {{ position: absolute; top: 0; right: 2px; height: 45%; display: flex; flex-direction: row-reverse;
  align-items: center; justify-content: center; gap: 1px; pointer-events: none; }}
.watermark .wm-line {{ writing-mode: vertical-rl; transform: rotate(180deg); white-space: nowrap; font-size: 6pt;
  line-height: 1; letter-spacing: .04em; color: #c2c2c2; }}
.watermark .wm-lab {{ font-weight: 700; color: #adadad; padding-right: 3px; }}
.shrink {{ padding: 1px; line-height: 10px; }}
.form-section {{ height: 45%; padding: 30px 40px; box-sizing: border-box; display: flex; flex-direction: column; }}
table {{ width: 100%; border-collapse: collapse; }}
th, td {{ border: 1px solid black; padding: 6px 8px; text-align: left; font-size: 11pt; }}
.header-cell {{ background-color: #f2f2f2; font-weight: bold; }}
.center {{ text-align: center; }} .bold {{ font-weight: bold; }} .right {{ text-align: right; }}
.col-des {{ width: 25%; }} .col-but {{ width: 55%; }} .col-amt {{ width: 20%; }}
.no-bottom-border {{ border-bottom-style: none !important; }} .no-top-border {{ border-top-style: none !important; }}
.sig-box {{ height: 120px; vertical-align: top; }}
.receipts-section {{ height: 50%; display: flex; border-top: 2px dashed #999; box-sizing: border-box; }}
.receipt-container {{ flex: 1; height: 100%; padding: 10px; box-sizing: border-box; display: flex;
  justify-content: center; align-items: center; border-right: 1px solid #eee; overflow: hidden; }}
.receipt-container:last-child {{ border-right: none; }}
img {{ max-width: 100%; max-height: 95%; object-fit: contain; }}
@media print {{ body {{ -webkit-print-color-adjust: exact; }} }}
</style></head>
<body>
<div class="page-container">
  <div class="watermark" aria-hidden="true">
    <div class="wm-line"><span class="wm-lab">ID</span>{esc(record_id)}</div>
    <div class="wm-line"><span class="wm-lab">TIME</span>{printed}</div>
    <div class="wm-line"><span class="wm-lab">WF</span>{esc(period)}</div>
    <div class="wm-line"><span class="wm-lab">SRC</span>{esc(tx.source)}</div>
  </div>
  <div class="form-section">
    <table>
      <tr><td class="bold">DEMANDEUR:</td><td colspan="2">{esc(clean['beneficiary'])}</td></tr>
      <tr class="shrink"><td class="bold shrink">{esc(wf.RECORD_METHOD.get(clean['method'], clean['method'].upper()))}</td>
        <td class="shrink"></td><td class="right shrink">{date_iso}</td></tr>
      <tr class="shrink"><td colspan="3" class="header-cell center">LISTE DES BESOINS</td></tr>
      <tr class="shrink"><th class="col-des header-cell">DESIGNATION</th><th class="col-but header-cell">BUT</th>
        <th class="col-amt header-cell">MONTANT</th></tr>
      <tr class="no-bottom-border" style="height: 30px;"><td class="no-bottom-border">{esc(acct_name)}</td>
        <td class="no-top-border no-bottom-border">{esc(clean['description'])}</td>
        <td class="no-top-border no-bottom-border right">{amount_str}</td></tr>
      {blank}{blank}{blank}
      <tr><td colspan="2" class="right bold">TOTAL</td><td class="right bold" style="font-size: 14pt;">{amount_str}</td></tr>
    </table>
    <table>
      <tr><td width="50%">SIGNATURE</td><td width="50%">SIGNATURE DU PRESIDENT</td></tr>
      <tr><td class="sig-box">{sig}</td><td class="sig-box"></td></tr>
      <tr><td>{date_fr}</td><td></td></tr>
    </table>
  </div>
  {receipts}
</div>
{zones}
</body></html>"""


# =============================================================================== backup CSV (+ printed batches)
def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def append_backup(row: dict, path: Path | None = None) -> None:
    path = Path(path or BACKUP_CSV)
    rows = _read_csv(path)
    rows.append(row)
    _write_csv(path, rows)


def remove_backup(record_id: str, path: Path | None = None) -> None:
    path = Path(path or BACKUP_CSV)
    rows = _read_csv(path)
    keep = [r for r in rows if r.get("record_id") != record_id]
    if len(keep) != len(rows):
        _write_csv(path, keep)


def rollover_if_needed(size: int, path: Path | None = None, batch_dir: Path | None = None) -> tuple[str, list[dict]] | None:
    """When the backup holds more than ``size`` rows, move the oldest ``size`` into a batch file."""
    path = Path(path or BACKUP_CSV)
    batch_dir = Path(batch_dir or BATCH_DIR)
    rows = _read_csv(path)
    if size <= 0 or len(rows) <= size:
        return None
    batch, remaining = rows[:size], rows[size:]
    batch_id = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    _write_csv(batch_dir / f"batch-{batch_id}.csv", batch)
    _write_csv(path, remaining)
    return batch_id, batch


def _fmt_day(iso: str) -> str:
    try:
        return dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).strftime("%d %b %Y")
    except ValueError:
        return str(iso)[:10] or "-"


def batch_html(batch_id: str, rows: list[dict]) -> str:
    """Port of working-fund templates/csv_batch.html."""
    esc = html.escape
    stamps = sorted(s for s in ((r.get("recorded_at") or "").strip() for r in rows) if s)
    periods = sorted({(r.get("fund_period") or "").strip() for r in rows if (r.get("fund_period") or "").strip()})
    body = "".join(
        f"<tr><td>{i}</td><td>{esc((r.get('recorded_at') or '')[:16].replace('T', ' '))}</td>"
        f"<td>{esc(r.get('mission') or '')}</td><td>{esc(r.get('fund_period') or '')}</td>"
        f"<td>{esc(r.get('beneficiary') or '')}</td><td>{esc(r.get('account_name') or '')}</td>"
        f"<td>{esc(r.get('description') or '')}</td><td class='amt'>{esc(str(r.get('amount') or ''))} "
        f"{esc(r.get('currency') or '')}</td><td>{esc(r.get('method') or '')}</td></tr>"
        for i, r in enumerate(rows, 1))
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>CSV Backup {esc(batch_id)}</title>
<style>@page {{ size: A4; margin: 0; }} * {{ box-sizing: border-box; }} html, body {{ margin: 0; }}
body {{ width: 788px; padding: 30px; font-family: Calibri, Arial, sans-serif; color: #1a2228;
  -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
.hd {{ display: flex; justify-content: space-between; align-items: flex-end; border-bottom: 2px solid #2d3c45;
  padding-bottom: 6px; margin-bottom: 8px; }}
.hd h1 {{ font-size: 15px; margin: 0; color: #2d3c45; }} .hd .meta {{ text-align: right; font-size: 9px; color: #555; }}
.range {{ font-size: 11px; margin: 0 0 8px; }} .range b {{ color: #00618a; }}
table {{ width: 100%; border-collapse: collapse; table-layout: fixed; }}
th, td {{ border: 1px solid #b9c0c8; padding: 0 4px; font-size: 8px; line-height: 1.0; text-align: left;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
th {{ background: #e9edf0; font-size: 7.5px; color: #2d3c45; text-transform: uppercase; }}
td.amt, th.amt {{ text-align: right; }} tbody tr:nth-child(even) td {{ background: #f6f8f9; }}</style></head>
<body><div class="hd"><h1>Working Fund - Transaction Backup</h1>
<div class="meta">Batch {esc(batch_id)}<br>WF period {esc(', '.join(periods) or '-')}</div></div>
<p class="range"><b>{len(rows)}</b> entries &nbsp;|&nbsp; {_fmt_day(stamps[0]) if stamps else '-'} &rarr;
{_fmt_day(stamps[-1]) if stamps else '-'}</p>
<table><colgroup><col style="width:22px"><col style="width:88px"><col style="width:44px"><col style="width:36px">
<col style="width:116px"><col style="width:138px"><col><col style="width:76px"><col style="width:48px"></colgroup>
<thead><tr><th>#</th><th>Recorded</th><th>Mission</th><th>Period</th><th>Beneficiary</th><th>Account</th>
<th>Description</th><th class="amt">Amount</th><th>Method</th></tr></thead><tbody>{body}</tbody></table>
</body></html>"""


# =============================================================================== approve / reject / undo
def already_recorded(store, tx: PendingTx) -> dict | None:
    for r in store.list("transactions", where={"cloud_id": tx.id}):
        if not r.get("voided"):
            return r
    return None


def approve(ctx: TaskContext, cfg, store, source, tx: PendingTx, fields: dict, *, print_record: bool = True,
            exclude: Iterable[str] = (), user: str = "") -> dict:
    """Record a pending transaction. Returns {'record', 'printed', 'batch', 'marked', 'zone_dropped'}."""
    clean = validate_fields(fields)
    period = wf.current_period(cfg)
    if not period:
        raise ValueError("Set the period first.")
    if already_recorded(store, tx):
        raise ValueError(f"{tx.label} is already recorded.")
    exclude = set(exclude)
    zone_pages: list[bytes] = []
    if tx.zone_fund and "zone" not in exclude:
        zone_pages = pdf_to_pngs(zone_pdf_for(tx, store))
    files = save_attachments(tx)
    row = {**clean, "period": period, "source": tx.source, "cloud_id": tx.id,
           "recorded_at": tx.recorded_at or dt.datetime.now().replace(microsecond=0).isoformat(),
           "signed": bool(tx.signature), "location": tx.location, "receipts": files or None,
           "zone_fund": tx.zone_fund}
    record = store.insert("transactions", row)
    ctx.ok(f"Recorded {clean['beneficiary']} - {fmt_amount(clean['amount'])} XOF in period {period}.")
    result: dict[str, Any] = {"record": record, "printed": None, "batch": None, "marked": False,
                              "zone_dropped": bool(tx.zone_fund) and "zone" not in exclude and not zone_pages}
    if result["zone_dropped"]:
        ctx.warn("The zone fund sheet could not be fetched/rendered, so it is not on the printout.")
    if print_record:
        try:
            page = record_html(tx, clean, period=period, record_id=record["id"], exclude=exclude, zone_pages=zone_pages)
            result["printed"] = output_html(ctx, cfg, page, f"record_{clean['beneficiary']}")
            ctx.ok(f"Record {result['printed']}.")
        except Exception as e:  # noqa: BLE001 - the record is saved; print later from the Data Editor
            ctx.error(f"Printing failed: {e}")
    try:
        acct = accounts.get(clean["account_code"])
        append_backup({"recorded_at": row["recorded_at"], "mission": tx.mission or cfg.get("mission.cloud_key") or "",
                       "fund_period": period, "beneficiary": clean["beneficiary"], "account_code": acct.code,
                       "account_name": acct.wf_label, "description": clean["description"], "amount": clean["amount"],
                       "currency": tx.currency or "XOF", "method": clean["method"],
                       "signed": 1 if tx.signature else 0, "transaction_id": tx.id, "record_id": record["id"]})
        rolled = rollover_if_needed(int(cfg.get("cloud.csv_batch_size") or 100))
        if rolled:
            batch_id, rows = rolled
            result["batch"] = batch_id
            ctx.log(f"Backup list full: printing batch {batch_id} ({len(rows)} entries).")
            try:
                ctx.ok(f"Batch list {output_html(ctx, cfg, batch_html(batch_id, rows), f'batch_{batch_id}', keep=True)}.")
            except Exception as e:  # noqa: BLE001
                ctx.error(f"Batch list printing failed (the batch file is in {BATCH_DIR}): {e}")
    except Exception as e:  # noqa: BLE001
        ctx.warn(f"Backup CSV not updated: {e}")
    try:
        source.mark(tx, "approved", user)
        result["marked"] = True
        ctx.log(f"Marked as recorded in the {source.label}.")
    except Exception as e:  # noqa: BLE001
        ctx.warn(f"Recorded here, but the {source.label} could not be updated ({e}). It may show again - "
                 "the app will refuse to record it twice.")
    return result


def reject(ctx: TaskContext, source, tx: PendingTx, user: str = "") -> None:
    source.mark(tx, "rejected", user)
    ctx.log(f"Rejected {tx.label}.")


def undo(ctx: TaskContext, store, source, tx: PendingTx, action: str, record_id: str | None = None) -> None:
    """Reverse an approve (void the record, drop it from the backup CSV) or a reject, then put it back in the queue."""
    if action == "approved" and record_id:
        store.delete("transactions", record_id)        # financial: voided, kept in the audit trail
        remove_backup(record_id)
        ctx.log("The recorded transaction was voided.")
    source.unmark(tx)
    ctx.ok(f"{tx.label} is back in the queue.")


# =============================================================================== Google Drive receipts
def _drive_token_path(cfg) -> Path:
    """Separate token file (read-only Drive scope) so it cannot clash with the zone-refill sign-in."""
    base = cfg.resolve_path("google.token_file")
    return base.with_name(base.stem + "_drive" + (base.suffix or ".pkl"))


def get_drive_credentials(ctx: TaskContext, cfg):
    from google.auth.transport.requests import Request
    from google_auth_oauthlib.flow import InstalledAppFlow

    token_path = _drive_token_path(cfg)
    secrets = cfg.resolve_path("google.credentials_file")
    creds = None
    if token_path.exists():
        with open(token_path, "rb") as f:
            creds = pickle.load(f)
    if creds and not creds.valid:
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:  # noqa: BLE001 - fall through to a fresh sign-in
                creds = None
        else:
            creds = None
    if not creds:
        if not secrets.exists():
            raise FileNotFoundError(f"Google credentials not found: {secrets}")
        ctx.log("Opening the Google sign-in in your browser...")
        creds = InstalledAppFlow.from_client_secrets_file(str(secrets), DRIVE_SCOPES).run_local_server(port=0)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        with open(token_path, "wb") as f:
            pickle.dump(creds, f)
    return creds


def download_drive_receipts(ctx: TaskContext, cfg) -> list[Path]:
    """Download every file in the Drive receipts folder into data/images_to_process."""
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseDownload

    folder = cfg.get("google.drive_receipts_folder")
    if not folder:
        raise ValueError("Set the Drive folder first.")
    creds = get_drive_credentials(ctx, cfg)
    service = build("drive", "v3", credentials=creds)
    files: list[dict] = []
    page = None
    while True:
        resp = service.files().list(q=f"'{folder}' in parents and trashed = false", pageSize=100,
                                    pageToken=page, fields="nextPageToken, files(id, name, mimeType)").execute()
        files.extend(resp.get("files", []))
        page = resp.get("nextPageToken")
        if not page:
            break
    if not files:
        ctx.log("No files in the Drive folder.")
        return []
    DRIVE_DIR.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for i, f in enumerate(files, 1):
        ctx.check_cancelled()
        ctx.progress(i - 1, len(files), f"Downloading {f['name']}")
        name = Path(f["name"]).name                  # never trust a path from the cloud
        dest = DRIVE_DIR / name
        if dest.exists():
            dest = DRIVE_DIR / f"{f['id']}_{name}"       # never overwrite a different receipt
        with io.FileIO(dest, "wb") as fh:
            dl = MediaIoBaseDownload(fh, service.files().get_media(fileId=f["id"]))
            done = False
            while not done:
                _status, done = dl.next_chunk()
        saved.append(dest)
        ctx.log(f"Downloaded {dest.name}")
    ctx.progress(len(files), len(files))
    ctx.ok(f"{len(saved)} file(s) saved in {DRIVE_DIR}")
    return saved
