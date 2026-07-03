import base64
import hashlib
import json
import math
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Union
from urllib.parse import urlparse

import psycopg
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field


APP_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.normpath(os.path.join(APP_DIR, "..", "frontend"))
EMBED_DIM = 256
DEFAULT_LOCAL_PG_BIN = r"C:\Program Files\PostgreSQL\17\bin"
DEFAULT_LOCAL_PG_DATA_DIR = os.path.normpath(os.path.join(APP_DIR, "..", ".pgdata"))

# Always load backend/.env no matter where uvicorn is launched from.
load_dotenv(os.path.join(APP_DIR, ".env"))
# Optionally load cwd .env for local overrides.
load_dotenv()


def requests_verify_setting() -> Union[bool, str]:
    ca_bundle = os.getenv("REQUESTS_CA_BUNDLE", "").strip()
    if ca_bundle:
        return ca_bundle
    verify_ssl = os.getenv("VERIFY_SSL", "false").strip().lower()
    return verify_ssl not in ["0", "false", "no", "off"]


def http_get(url: str, timeout: int = 20, headers: Optional[Dict[str, str]] = None, auth=None, params=None):
    return requests.get(
        url,
        timeout=timeout,
        headers=headers,
        auth=auth,
        params=params,
        verify=requests_verify_setting(),
    )


def http_head(url: str, timeout: int = 10, headers: Optional[Dict[str, str]] = None):
    return requests.head(
        url,
        allow_redirects=True,
        timeout=timeout,
        headers=headers,
        verify=requests_verify_setting(),
    )


def http_post(url: str, timeout: int = 30, headers: Optional[Dict[str, str]] = None, json_body=None):
    return requests.post(
        url,
        timeout=timeout,
        headers=headers,
        json=json_body,
        verify=requests_verify_setting(),
    )


class IngestLinksRequest(BaseModel):
    links: List[str] = Field(default_factory=list)


class IngestTextRequest(BaseModel):
    source_name: str = "manual-input"
    text: str


class ChatRequest(BaseModel):
    message: str
    top_k: int = 6


class GitHubIngestRequest(BaseModel):
    owner: str
    repo: str
    branch: str = "main"
    max_files: int = 25
    token: Optional[str] = None


class ConfluenceIngestRequest(BaseModel):
    base_url: str
    email: str
    api_token: str
    cql: str = "type=page order by lastmodified desc"
    limit: int = 10


class TelemetryEvent(BaseModel):
    device_id: str
    site: str = "unknown"
    firmware_version: str = "unknown"
    event_type: str
    severity: str = "info"
    source_system: str = "device"
    occurred_at: Optional[str] = None


class TelemetryBatchRequest(BaseModel):
    events: List[TelemetryEvent]


class RollbackProposalRequest(BaseModel):
    cohort_name: str
    reason: str
    risk_delta: float = 0.0
    summary: str
    wait_minutes: int = 15


class ApprovalDecisionRequest(BaseModel):
    decision: str
    comment: str = ""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_id(prefix: str) -> str:
    return f"{prefix}-{int(datetime.now(timezone.utc).timestamp() * 1000)}"


def clean_text(raw: str) -> str:
    return re.sub(r"\s+", " ", raw).strip()


def tokenize(text: str) -> List[str]:
    return re.findall(r"[a-zA-Z0-9_]{2,}", text.lower())


def hashed_embedding(text: str, dim: int = EMBED_DIM) -> List[float]:
    vec = [0.0] * dim
    tokens = tokenize(text)
    if not tokens:
        return vec

    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:2], "little") % dim
        sign = 1.0 if (digest[2] % 2 == 0) else -1.0
        vec[idx] += sign

    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def vec_to_pg(v: List[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


def chunk_text(text: str, chunk_size: int = 700, overlap: int = 120) -> List[str]:
    text = clean_text(text)
    if not text:
        return []
    chunks: List[str] = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunks.append(text[start:end])
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return chunks


class PostgresStore:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.vector_enabled = False
        self.pgvector_requested = os.getenv("ENABLE_PGVECTOR", "false").strip().lower() in ["1", "true", "yes", "on"]
        self.init_schema()

    def conn(self):
        return psycopg.connect(self.dsn)

    def init_schema(self) -> None:
        with self.conn() as cn:
            cn.autocommit = True
            with cn.cursor() as cur:
                if self.pgvector_requested:
                    try:
                        cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
                        self.vector_enabled = True
                    except Exception:
                        self.vector_enabled = False
                else:
                    self.vector_enabled = False
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sources (
                        id TEXT PRIMARY KEY,
                        source_type TEXT NOT NULL,
                        source_name TEXT NOT NULL,
                        status TEXT NOT NULL,
                        notes TEXT,
                        created_at TIMESTAMPTZ NOT NULL
                    );
                    """
                )
                if self.vector_enabled:
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS chunks (
                            id BIGSERIAL PRIMARY KEY,
                            source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
                            source_name TEXT NOT NULL,
                            content TEXT NOT NULL,
                            embedding vector(256) NOT NULL,
                            created_at TIMESTAMPTZ NOT NULL
                        );
                        """
                    )
                else:
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS chunks (
                            id BIGSERIAL PRIMARY KEY,
                            source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
                            source_name TEXT NOT NULL,
                            content TEXT NOT NULL,
                            embedding_json JSONB NOT NULL,
                            created_at TIMESTAMPTZ NOT NULL
                        );
                        """
                    )
                cur.execute("CREATE INDEX IF NOT EXISTS idx_chunks_source_id ON chunks(source_id)")
                if self.vector_enabled:
                    cur.execute(
                        "CREATE INDEX IF NOT EXISTS idx_chunks_embedding ON chunks USING ivfflat (embedding vector_cosine_ops)"
                    )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS chat_messages (
                        id BIGSERIAL PRIMARY KEY,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL
                    );
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS telemetry_events (
                        id BIGSERIAL PRIMARY KEY,
                        device_id TEXT NOT NULL,
                        site TEXT NOT NULL,
                        firmware_version TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        severity TEXT NOT NULL,
                        source_system TEXT NOT NULL,
                        occurred_at TIMESTAMPTZ NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL
                    );
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS approval_requests (
                        id TEXT PRIMARY KEY,
                        cohort_name TEXT NOT NULL,
                        reason TEXT NOT NULL,
                        risk_delta DOUBLE PRECISION NOT NULL,
                        summary TEXT NOT NULL,
                        status TEXT NOT NULL,
                        proposed_by TEXT NOT NULL,
                        expires_at TIMESTAMPTZ NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL
                    );
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS approval_decisions (
                        id BIGSERIAL PRIMARY KEY,
                        request_id TEXT NOT NULL REFERENCES approval_requests(id) ON DELETE CASCADE,
                        actor TEXT NOT NULL,
                        actor_role TEXT NOT NULL,
                        decision TEXT NOT NULL,
                        comment TEXT,
                        created_at TIMESTAMPTZ NOT NULL
                    );
                    """
                )
            # autocommit is enabled for resilient schema setup across optional extensions.

    def add_source(self, source_id: str, source_type: str, source_name: str, status: str, notes: Optional[str]) -> None:
        with self.conn() as cn:
            with cn.cursor() as cur:
                cur.execute(
                    "INSERT INTO sources(id,source_type,source_name,status,notes,created_at) VALUES (%s,%s,%s,%s,%s,%s)",
                    (source_id, source_type, source_name, status, notes, datetime.now(timezone.utc)),
                )
            cn.commit()

    def add_chunks(self, source_id: str, source_name: str, chunks: List[str]) -> None:
        if not chunks:
            return
        with self.conn() as cn:
            with cn.cursor() as cur:
                for chunk in chunks:
                    emb_list = hashed_embedding(chunk)
                    if self.vector_enabled:
                        emb = vec_to_pg(emb_list)
                        cur.execute(
                            "INSERT INTO chunks(source_id,source_name,content,embedding,created_at) VALUES (%s,%s,%s,%s::vector,%s)",
                            (source_id, source_name, chunk, emb, datetime.now(timezone.utc)),
                        )
                    else:
                        cur.execute(
                            "INSERT INTO chunks(source_id,source_name,content,embedding_json,created_at) VALUES (%s,%s,%s,%s::jsonb,%s)",
                            (source_id, source_name, chunk, json.dumps(emb_list), datetime.now(timezone.utc)),
                        )
            cn.commit()

    def list_sources(self) -> List[Dict[str, str]]:
        with self.conn() as cn:
            with cn.cursor() as cur:
                cur.execute(
                    "SELECT id, source_type, source_name, status, COALESCE(notes, ''), created_at FROM sources ORDER BY created_at DESC LIMIT 500"
                )
                rows = cur.fetchall()
        return [
            {
                "id": r[0],
                "source_type": r[1],
                "source_name": r[2],
                "status": r[3],
                "notes": r[4],
                "created_at": r[5].isoformat(),
            }
            for r in rows
        ]

    def retrieve_chunks(self, query: str, top_k: int) -> List[Dict[str, str]]:
        if self.vector_enabled:
            emb = vec_to_pg(hashed_embedding(query))
            with self.conn() as cn:
                with cn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT source_id, source_name, content
                        FROM chunks
                        ORDER BY embedding <=> %s::vector
                        LIMIT %s
                        """,
                        (emb, max(1, top_k)),
                    )
                    rows = cur.fetchall()
            return [{"source_id": r[0], "source_name": r[1], "content": r[2]} for r in rows]

        query_vec = hashed_embedding(query)
        with self.conn() as cn:
            with cn.cursor() as cur:
                cur.execute(
                    """
                    SELECT source_id, source_name, content, embedding_json
                    FROM chunks
                    ORDER BY id DESC
                    LIMIT 1000
                    """
                )
                rows = cur.fetchall()
        scored = []
        for r in rows:
            emb = r[3] if isinstance(r[3], list) else []
            if not emb:
                continue
            score = sum((a * float(b)) for a, b in zip(query_vec, emb))
            scored.append((score, r[0], r[1], r[2]))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [{"source_id": s[1], "source_name": s[2], "content": s[3]} for s in scored[: max(1, top_k)]]

    def add_chat(self, role: str, content: str) -> None:
        with self.conn() as cn:
            with cn.cursor() as cur:
                cur.execute(
                    "INSERT INTO chat_messages(role,content,created_at) VALUES (%s,%s,%s)",
                    (role, content, datetime.now(timezone.utc)),
                )
            cn.commit()

    def add_telemetry(self, ev: TelemetryEvent) -> None:
        when = datetime.now(timezone.utc)
        if ev.occurred_at:
            try:
                when = datetime.fromisoformat(ev.occurred_at.replace("Z", "+00:00"))
            except ValueError:
                pass
        with self.conn() as cn:
            with cn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO telemetry_events(device_id,site,firmware_version,event_type,severity,source_system,occurred_at,created_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        ev.device_id,
                        ev.site,
                        ev.firmware_version,
                        ev.event_type,
                        ev.severity.lower(),
                        ev.source_system,
                        when,
                        datetime.now(timezone.utc),
                    ),
                )
            cn.commit()

    def analytics_overview(self) -> Dict[str, object]:
        with self.conn() as cn:
            with cn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FILTER (WHERE occurred_at > NOW() - INTERVAL '24 hours' AND severity IN ('critical','error')),
                           COUNT(DISTINCT device_id) FILTER (WHERE occurred_at > NOW() - INTERVAL '24 hours')
                    FROM telemetry_events
                    """
                )
                major, active_devices = cur.fetchone()

                cur.execute(
                    """
                    SELECT COUNT(*)
                    FROM (
                        SELECT device_id, COUNT(*) AS c
                        FROM telemetry_events
                        WHERE occurred_at > NOW() - INTERVAL '1 hour' AND severity IN ('warning','error','critical')
                        GROUP BY device_id
                        HAVING COUNT(*) >= 10
                    ) q
                    """
                )
                alarm_flood_devices = cur.fetchone()[0]

                cur.execute(
                    "SELECT COUNT(*) FROM approval_requests WHERE status = 'pending'"
                )
                pending_approvals = cur.fetchone()[0]

        return {
            "downtime_risk_events_24h": int(major or 0),
            "active_devices_24h": int(active_devices or 0),
            "alarm_flood_devices_1h": int(alarm_flood_devices or 0),
            "pending_human_decisions": int(pending_approvals or 0),
            "problem_coverage": {
                "downtime": True,
                "alarm_flooding": True,
                "human_in_loop_reduction": True,
                "customer_actionable_decisions": True,
                "multi_stakeholder_sync": True,
            },
        }

    def create_approval(self, req_id: str, p: RollbackProposalRequest, proposed_by: str, expires_at: datetime) -> None:
        now = datetime.now(timezone.utc)
        with self.conn() as cn:
            with cn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO approval_requests(id,cohort_name,reason,risk_delta,summary,status,proposed_by,expires_at,created_at,updated_at)
                    VALUES (%s,%s,%s,%s,%s,'pending',%s,%s,%s,%s)
                    """,
                    (req_id, p.cohort_name, p.reason, p.risk_delta, p.summary, proposed_by, expires_at, now, now),
                )
            cn.commit()

    def list_approvals(self, status: str) -> List[Dict[str, str]]:
        with self.conn() as cn:
            with cn.cursor() as cur:
                if status == "all":
                    cur.execute(
                        "SELECT id, cohort_name, reason, risk_delta, summary, status, proposed_by, expires_at, created_at, updated_at FROM approval_requests ORDER BY created_at DESC LIMIT 200"
                    )
                else:
                    cur.execute(
                        "SELECT id, cohort_name, reason, risk_delta, summary, status, proposed_by, expires_at, created_at, updated_at FROM approval_requests WHERE status = %s ORDER BY created_at DESC LIMIT 200",
                        (status,),
                    )
                rows = cur.fetchall()
        return [
            {
                "id": r[0],
                "cohort_name": r[1],
                "reason": r[2],
                "risk_delta": r[3],
                "summary": r[4],
                "status": r[5],
                "proposed_by": r[6],
                "expires_at": r[7].isoformat(),
                "created_at": r[8].isoformat(),
                "updated_at": r[9].isoformat(),
            }
            for r in rows
        ]

    def decide_approval(self, req_id: str, actor: str, actor_role: str, decision: str, comment: str) -> None:
        now = datetime.now(timezone.utc)
        with self.conn() as cn:
            with cn.cursor() as cur:
                cur.execute(
                    "INSERT INTO approval_decisions(request_id,actor,actor_role,decision,comment,created_at) VALUES (%s,%s,%s,%s,%s,%s)",
                    (req_id, actor, actor_role, decision, comment, now),
                )
                next_status = "approved" if decision == "approve" else "vetoed"
                cur.execute(
                    "UPDATE approval_requests SET status = %s, updated_at = %s WHERE id = %s",
                    (next_status, now, req_id),
                )
            cn.commit()

    def auto_execute_due_approvals(self) -> int:
        with self.conn() as cn:
            with cn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE approval_requests
                    SET status = 'executed', updated_at = NOW()
                    WHERE status = 'pending' AND expires_at <= NOW()
                    """
                )
                count = cur.rowcount
            cn.commit()
        return count


class InMemoryStore:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.sources: List[Dict[str, str]] = []
        self.chunks: List[Dict[str, object]] = []
        self.chat_messages: List[Dict[str, str]] = []
        self.telemetry_events: List[Dict[str, str]] = []
        self.approvals: List[Dict[str, object]] = []
        self.decisions: List[Dict[str, str]] = []

    def add_source(self, source_id: str, source_type: str, source_name: str, status: str, notes: Optional[str]) -> None:
        with self.lock:
            self.sources.append(
                {
                    "id": source_id,
                    "source_type": source_type,
                    "source_name": source_name,
                    "status": status,
                    "notes": notes or "",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            )

    def add_chunks(self, source_id: str, source_name: str, chunks: List[str]) -> None:
        with self.lock:
            for c in chunks:
                self.chunks.append(
                    {
                        "source_id": source_id,
                        "source_name": source_name,
                        "content": c,
                        "embedding": hashed_embedding(c),
                    }
                )

    def list_sources(self) -> List[Dict[str, str]]:
        with self.lock:
            return list(reversed(self.sources[-500:]))

    def retrieve_chunks(self, query: str, top_k: int) -> List[Dict[str, str]]:
        q = hashed_embedding(query)
        with self.lock:
            rows = list(self.chunks)
        scored = []
        for r in rows:
            v = r.get("embedding", [])
            if not isinstance(v, list):
                continue
            score = sum((a * float(b)) for a, b in zip(q, v))
            scored.append((score, r))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {
                "source_id": item[1]["source_id"],
                "source_name": item[1]["source_name"],
                "content": item[1]["content"],
            }
            for item in scored[: max(1, top_k)]
        ]

    def add_chat(self, role: str, content: str) -> None:
        with self.lock:
            self.chat_messages.append(
                {
                    "role": role,
                    "content": content,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            )

    def add_telemetry(self, ev: TelemetryEvent) -> None:
        when = ev.occurred_at or datetime.now(timezone.utc).isoformat()
        with self.lock:
            self.telemetry_events.append(
                {
                    "device_id": ev.device_id,
                    "site": ev.site,
                    "firmware_version": ev.firmware_version,
                    "event_type": ev.event_type,
                    "severity": ev.severity.lower(),
                    "source_system": ev.source_system,
                    "occurred_at": when,
                }
            )

    def analytics_overview(self) -> Dict[str, object]:
        now = datetime.now(timezone.utc)
        with self.lock:
            events = list(self.telemetry_events)
            approvals = list(self.approvals)

        events_24h = []
        events_1h = []
        devices_24h = set()
        for e in events:
            try:
                ts = datetime.fromisoformat(str(e.get("occurred_at", "")).replace("Z", "+00:00"))
            except ValueError:
                ts = now
            if ts > now - timedelta(hours=24):
                events_24h.append(e)
                devices_24h.add(e.get("device_id", ""))
            if ts > now - timedelta(hours=1):
                events_1h.append(e)

        major = sum(1 for e in events_24h if e.get("severity") in ["critical", "error"])
        by_device: Dict[str, int] = {}
        for e in events_1h:
            if e.get("severity") in ["warning", "error", "critical"]:
                did = e.get("device_id", "unknown")
                by_device[did] = by_device.get(did, 0) + 1
        alarm_flood_devices = sum(1 for c in by_device.values() if c >= 10)
        pending_approvals = sum(1 for a in approvals if a.get("status") == "pending")

        return {
            "downtime_risk_events_24h": int(major),
            "active_devices_24h": int(len(devices_24h)),
            "alarm_flood_devices_1h": int(alarm_flood_devices),
            "pending_human_decisions": int(pending_approvals),
            "problem_coverage": {
                "downtime": True,
                "alarm_flooding": True,
                "human_in_loop_reduction": True,
                "customer_actionable_decisions": True,
                "multi_stakeholder_sync": True,
            },
        }

    def create_approval(self, req_id: str, p: RollbackProposalRequest, proposed_by: str, expires_at: datetime) -> None:
        with self.lock:
            now = datetime.now(timezone.utc).isoformat()
            self.approvals.append(
                {
                    "id": req_id,
                    "cohort_name": p.cohort_name,
                    "reason": p.reason,
                    "risk_delta": p.risk_delta,
                    "summary": p.summary,
                    "status": "pending",
                    "proposed_by": proposed_by,
                    "expires_at": expires_at.isoformat(),
                    "created_at": now,
                    "updated_at": now,
                }
            )

    def list_approvals(self, status: str) -> List[Dict[str, object]]:
        with self.lock:
            if status == "all":
                return list(reversed(self.approvals[-200:]))
            return [a for a in reversed(self.approvals[-200:]) if a.get("status") == status]

    def decide_approval(self, req_id: str, actor: str, actor_role: str, decision: str, comment: str) -> None:
        with self.lock:
            now = datetime.now(timezone.utc).isoformat()
            self.decisions.append(
                {
                    "request_id": req_id,
                    "actor": actor,
                    "actor_role": actor_role,
                    "decision": decision,
                    "comment": comment,
                    "created_at": now,
                }
            )
            for req in self.approvals:
                if req.get("id") == req_id:
                    req["status"] = "approved" if decision == "approve" else "vetoed"
                    req["updated_at"] = now
                    break

    def auto_execute_due_approvals(self) -> int:
        now = datetime.now(timezone.utc)
        count = 0
        with self.lock:
            for req in self.approvals:
                if req.get("status") != "pending":
                    continue
                exp = req.get("expires_at")
                try:
                    exp_dt = datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
                except ValueError:
                    continue
                if exp_dt <= now:
                    req["status"] = "executed"
                    req["updated_at"] = now.isoformat()
                    count += 1
        return count


def is_url_accessible(url: str, timeout: int = 8) -> Dict[str, str]:
    try:
        head = http_head(url, timeout=timeout)
        if 200 <= head.status_code < 400:
            return {"status": "accessible", "http_status": str(head.status_code)}
    except requests.RequestException:
        pass
    try:
        get_r = requests.get(url, allow_redirects=True, timeout=timeout, verify=requests_verify_setting())
        if 200 <= get_r.status_code < 400:
            return {"status": "accessible", "http_status": str(get_r.status_code)}
        return {"status": "blocked", "http_status": str(get_r.status_code)}
    except requests.RequestException as exc:
        return {"status": "error", "http_status": "0", "error": str(exc)}


def fetch_text_from_url(url: str, timeout: int = 12, headers: Optional[Dict[str, str]] = None) -> str:
    r = http_get(url, timeout=timeout, headers=headers)
    r.raise_for_status()
    ctype = (r.headers.get("content-type") or "").lower()
    if "text/html" in ctype:
        soup = BeautifulSoup(r.text, "html.parser")
        for bad in soup(["script", "style", "noscript"]):
            bad.decompose()
        return clean_text(soup.get_text(" "))
    if "text/" in ctype or "json" in ctype or "xml" in ctype:
        return clean_text(r.text)
    return ""


def parse_github_repo_url(url: str) -> Optional[Dict[str, str]]:
    try:
        p = urlparse(url)
    except Exception:
        return None

    host = (p.netloc or "").lower()
    if host not in ["github.com", "www.github.com"]:
        return None

    parts = [x for x in (p.path or "").split("/") if x]
    if len(parts) < 2:
        return None

    owner = parts[0].strip()
    repo = parts[1].strip()
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not owner or not repo:
        return None

    return {"owner": owner, "repo": repo}


def github_headers(token: Optional[str]) -> Dict[str, str]:
    tok = token or os.getenv("GITHUB_TOKEN", "")
    headers = {"Accept": "application/vnd.github+json"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return headers


def fetch_github_repo_texts(payload: GitHubIngestRequest) -> List[Dict[str, str]]:
    hdr = github_headers(payload.token)
    tree_url = f"https://api.github.com/repos/{payload.owner}/{payload.repo}/git/trees/{payload.branch}?recursive=1"
    tree_resp = http_get(tree_url, headers=hdr, timeout=20)
    tree_resp.raise_for_status()
    tree = tree_resp.json().get("tree", [])
    ext_ok = (".md", ".txt", ".rst", ".json", ".yaml", ".yml", ".log", ".csv", ".py", ".c", ".cpp", ".h")
    paths = [x.get("path") for x in tree if x.get("type") == "blob" and str(x.get("path", "")).lower().endswith(ext_ok)]
    if payload.max_files > 0:
        paths = paths[: payload.max_files]

    out: List[Dict[str, str]] = []
    for path in paths:
        file_url = f"https://api.github.com/repos/{payload.owner}/{payload.repo}/contents/{path}?ref={payload.branch}"
        fr = http_get(file_url, headers=hdr, timeout=20)
        if fr.status_code >= 400:
            continue
        data = fr.json()
        content = data.get("content", "")
        if not content:
            continue
        text = base64.b64decode(content).decode("utf-8", errors="ignore")
        out.append({"name": f"github://{payload.owner}/{payload.repo}/{path}", "text": clean_text(text)})
    return out


def fetch_confluence_pages(payload: ConfluenceIngestRequest) -> List[Dict[str, str]]:
    base = payload.base_url.rstrip("/")
    search_url = f"{base}/wiki/rest/api/content/search"
    sr = http_get(
        search_url,
        auth=(payload.email, payload.api_token),
        params={"cql": payload.cql, "limit": payload.limit, "expand": "body.storage"},
        timeout=20,
    )
    sr.raise_for_status()
    rows = sr.json().get("results", [])

    out: List[Dict[str, str]] = []
    for row in rows:
        title = row.get("title", "Confluence Page")
        html = (((row.get("body") or {}).get("storage") or {}).get("value") or "")
        soup = BeautifulSoup(html, "html.parser")
        txt = clean_text(soup.get_text(" "))
        if txt:
            out.append({"name": f"confluence://{title}", "text": txt})
    return out


def call_model_openai_compatible(system_prompt: str, user_prompt: str) -> str:
    base_url = os.getenv("OPENAI_COMPAT_BASE_URL", "http://localhost:1234/v1")
    api_key = os.getenv("OPENAI_COMPAT_API_KEY", "local-key")
    model = os.getenv("OPENAI_COMPAT_MODEL", "gpt-4o-mini")
    resp = http_post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json_body={
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
        },
        timeout=45,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


def call_model_ollama(system_prompt: str, user_prompt: str) -> str:
    ollama_base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    ollama_model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")
    resp = http_post(
        f"{ollama_base}/api/chat",
        json_body={
            "model": ollama_model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=45,
    )
    resp.raise_for_status()
    return resp.json().get("message", {}).get("content", "")


def call_model_gemini(system_prompt: str, user_prompt: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")

    model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
    fallback_models_raw = os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-2.0-flash,gemini-1.5-flash-latest,gemini-1.5-flash",
    )
    fallback_models = [m.strip() for m in fallback_models_raw.split(",") if m.strip()]
    model_candidates: List[str] = [model] + [m for m in fallback_models if m != model]

    api_base = os.getenv("GEMINI_API_BASE", "https://generativelanguage.googleapis.com/v1beta")

    last_error: Optional[Exception] = None
    for candidate_model in model_candidates:
        url = f"{api_base}/models/{candidate_model}:generateContent?key={api_key}"
        resp = http_post(
            url,
            json_body={
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": 0.2},
            },
            timeout=45,
        )

        if resp.status_code == 404:
            last_error = RuntimeError(
                f"Gemini model '{candidate_model}' not found at '{api_base}'."
            )
            continue

        resp.raise_for_status()
        data = resp.json()
        candidates = data.get("candidates", [])
        if not candidates:
            raise RuntimeError(f"Gemini returned no candidates: {data}")
        parts = (((candidates[0] or {}).get("content") or {}).get("parts") or [])
        if not parts:
            raise RuntimeError(f"Gemini returned empty content parts: {data}")
        return str(parts[0].get("text", ""))

    if last_error:
        raise last_error
    raise RuntimeError("No Gemini model candidates configured")


def call_model(system_prompt: str, user_prompt: str) -> str:
    provider = os.getenv("MODEL_PROVIDER", "ollama").strip().lower()
    fallback_provider = os.getenv("FALLBACK_MODEL_PROVIDER", "ollama").strip().lower()
    fallback_enabled = os.getenv("ENABLE_MODEL_FALLBACK", "true").strip().lower() not in ["0", "false", "no", "off"]

    def dispatch(p: str) -> str:
        if p == "openai_compatible":
            return call_model_openai_compatible(system_prompt, user_prompt)
        if p == "gemini":
            return call_model_gemini(system_prompt, user_prompt)
        return call_model_ollama(system_prompt, user_prompt)

    try:
        return dispatch(provider)
    except Exception as primary_exc:
        if fallback_enabled and fallback_provider and fallback_provider != provider:
            try:
                return dispatch(fallback_provider)
            except Exception as fallback_exc:
                raise RuntimeError(
                    f"Primary provider '{provider}' failed: {primary_exc}; "
                    f"fallback provider '{fallback_provider}' failed: {fallback_exc}"
                ) from fallback_exc
        raise


def is_truthy_env(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() not in ["0", "false", "no", "off"]


def try_start_local_postgres() -> Optional[str]:
    if not is_truthy_env("AUTO_START_LOCAL_POSTGRES", "true"):
        return "AUTO_START_LOCAL_POSTGRES is disabled"

    project_root = os.path.normpath(os.path.join(APP_DIR, ".."))
    pg_bin = os.getenv("LOCAL_PG_BIN", DEFAULT_LOCAL_PG_BIN)
    pg_data = os.getenv("LOCAL_PG_DATA_DIR", DEFAULT_LOCAL_PG_DATA_DIR)
    if not os.path.isabs(pg_bin):
        pg_bin = os.path.normpath(os.path.join(project_root, pg_bin))
    if not os.path.isabs(pg_data):
        pg_data = os.path.normpath(os.path.join(project_root, pg_data))
    pg_ctl = os.path.join(pg_bin, "pg_ctl.exe")

    if not os.path.exists(pg_ctl):
        return f"pg_ctl.exe not found at '{pg_ctl}'"
    if not os.path.exists(pg_data):
        return f"Postgres data dir not found at '{pg_data}'"

    log_file = os.path.join(pg_data, "server.log")
    try:
        proc = subprocess.run(
            [pg_ctl, "-D", pg_data, "-l", log_file, "start"],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except Exception as exc:
        return f"Failed running pg_ctl start: {exc}"

    combined = f"{proc.stdout}\n{proc.stderr}".lower()
    if proc.returncode != 0 and "already running" not in combined:
        return f"pg_ctl start failed (code {proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"

    # Give Postgres a moment to bind and accept connections.
    for _ in range(8):
        try:
            with psycopg.connect(db_dsn, connect_timeout=3):
                return None
        except psycopg.OperationalError:
            time.sleep(1)

    return "Postgres did not become ready after pg_ctl start"


db_dsn = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/deployiq")
db_required = os.getenv("DB_REQUIRED", "false").strip().lower() == "true"
db_status = "postgres"
db_error: Optional[str] = None
store_lock = threading.Lock()
last_db_reconnect_attempt = 0.0

try:
    store = PostgresStore(db_dsn)
    if getattr(store, "vector_enabled", False):
        db_status = "postgres+pgvector"
    else:
        db_status = "postgres-without-pgvector"
except psycopg.OperationalError as exc:
    if db_required:
        raise
    start_err = try_start_local_postgres()
    if start_err is None:
        try:
            store = PostgresStore(db_dsn)
            if getattr(store, "vector_enabled", False):
                db_status = "postgres+pgvector"
            else:
                db_status = "postgres-without-pgvector"
            db_error = None
        except psycopg.OperationalError as retry_exc:
            store = InMemoryStore()
            db_status = "in-memory-fallback"
            db_error = str(retry_exc)
    else:
        store = InMemoryStore()
        db_status = "in-memory-fallback"
        db_error = f"{exc}; local-start: {start_err}"


def try_promote_store_to_postgres() -> None:
    global store, db_status, db_error, last_db_reconnect_attempt

    # If we're already on Postgres-backed storage, nothing to do.
    if not isinstance(store, InMemoryStore):
        return

    now = time.time()
    # Throttle reconnect attempts to avoid hammering DB on frequent requests.
    if now - last_db_reconnect_attempt < 5:
        return
    last_db_reconnect_attempt = now

    try:
        new_store = PostgresStore(db_dsn)
    except psycopg.OperationalError as exc:
        start_err = try_start_local_postgres()
        if start_err is not None:
            db_error = f"{exc}; local-start: {start_err}"
            return
        try:
            new_store = PostgresStore(db_dsn)
        except psycopg.OperationalError as retry_exc:
            db_error = str(retry_exc)
            return

    with store_lock:
        if isinstance(store, InMemoryStore):
            store = new_store
            if getattr(new_store, "vector_enabled", False):
                db_status = "postgres+pgvector"
            else:
                db_status = "postgres-without-pgvector"
            db_error = None

app = FastAPI(title="DeployIQ Agent Dashboard API", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def role_for_header(role: Optional[str]) -> str:
    return (role or "viewer").strip().lower()


def require_role(role: str, allowed: List[str]) -> None:
    if role not in allowed:
        raise HTTPException(status_code=403, detail=f"Role '{role}' is not allowed for this action")


def persist_source_and_chunks(source_type: str, source_name: str, status: str, notes: Optional[str], text: str) -> Dict[str, str]:
    try_promote_store_to_postgres()
    source_id = make_id(source_type)
    store.add_source(source_id, source_type, source_name, status, notes)
    chunks = chunk_text(text, int(os.getenv("CHUNK_SIZE", "700")), int(os.getenv("CHUNK_OVERLAP", "120")))
    max_chunks = int(os.getenv("MAX_CHUNKS", "300"))
    chunks = chunks[:max_chunks]
    store.add_chunks(source_id, source_name, chunks)
    return {"source_id": source_id, "chunks": str(len(chunks))}


@app.get("/api/health")
def health() -> Dict[str, str]:
    try_promote_store_to_postgres()
    res = {"status": "ok", "time": now_iso(), "storage": db_status}
    if hasattr(store, "vector_enabled"):
        res["vector_enabled"] = str(getattr(store, "vector_enabled", False)).lower()
    if db_error:
        res["db_error"] = db_error
    return res


@app.get("/api/sources")
def list_sources() -> Dict[str, List[Dict[str, str]]]:
    try_promote_store_to_postgres()
    return {"sources": store.list_sources()}


@app.post("/api/ingest/text")
def ingest_text(payload: IngestTextRequest) -> Dict[str, str]:
    return persist_source_and_chunks("text", payload.source_name, "indexed", None, payload.text)


@app.post("/api/ingest/file")
async def ingest_file(file: UploadFile = File(...)) -> Dict[str, str]:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename")
    raw = await file.read()
    text = raw.decode("utf-8", errors="ignore")
    return persist_source_and_chunks("file", file.filename, "indexed", None, text)


@app.post("/api/ingest/links")
def ingest_links(payload: IngestLinksRequest) -> Dict[str, List[Dict[str, str]]]:
    try_promote_store_to_postgres()
    max_urls = int(os.getenv("MAX_URLS_PER_REQUEST", "20"))
    links = payload.links[:max_urls]
    results: List[Dict[str, str]] = []

    for url in links:
        gh = parse_github_repo_url(url)
        if gh:
            token = os.getenv("GITHUB_TOKEN", "").strip()
            if not token:
                results.append(
                    {
                        "url": url,
                        "status": "auth_required",
                        "http_status": "401",
                        "error": "Private GitHub repositories require token-based ingestion. Set GITHUB_TOKEN in backend/.env or use the GitHub connector panel.",
                    }
                )
                continue

            try:
                req = GitHubIngestRequest(owner=gh["owner"], repo=gh["repo"], branch="main", max_files=25, token=token)
                files = fetch_github_repo_texts(req)
                if not files:
                    # Common fallback branch name.
                    req = GitHubIngestRequest(owner=gh["owner"], repo=gh["repo"], branch="master", max_files=25, token=token)
                    files = fetch_github_repo_texts(req)

                added = 0
                for f in files:
                    persist_source_and_chunks("github", f["name"], "indexed", None, f["text"])
                    added += 1

                results.append(
                    {
                        "url": url,
                        "status": "indexed",
                        "http_status": "200",
                        "indexed_files": str(added),
                    }
                )
            except requests.HTTPError as exc:
                code = getattr(exc.response, "status_code", 0)
                results.append(
                    {
                        "url": url,
                        "status": "error",
                        "http_status": str(code),
                        "error": f"GitHub API ingestion failed: {exc}",
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "url": url,
                        "status": "error",
                        "http_status": "0",
                        "error": f"GitHub URL handling failed: {exc}",
                    }
                )
            continue

        status_info = is_url_accessible(url)
        source_id = make_id("url")
        store.add_source(source_id, "url", url, status_info.get("status", "unknown"), status_info.get("error"))

        if status_info.get("status") == "accessible":
            try:
                text = fetch_text_from_url(url)
                chunks = chunk_text(text, int(os.getenv("CHUNK_SIZE", "700")), int(os.getenv("CHUNK_OVERLAP", "120")))
                chunks = chunks[: int(os.getenv("MAX_CHUNKS", "300"))]
                store.add_chunks(source_id, url, chunks)
                status_info["chunks"] = str(len(chunks))
            except Exception as exc:
                status_info["status"] = "error"
                status_info["error"] = str(exc)

        results.append({"url": url, **status_info})

    return {"results": results}


@app.post("/api/connectors/github/repo")
def ingest_github_repo(payload: GitHubIngestRequest, x_role: Optional[str] = Header(default="operator")) -> Dict[str, object]:
    role = role_for_header(x_role)
    require_role(role, ["operator", "approver", "admin"])
    files = fetch_github_repo_texts(payload)
    added = 0
    for f in files:
        persist_source_and_chunks("github", f["name"], "indexed", None, f["text"])
        added += 1
    return {"indexed_files": added, "repo": f"{payload.owner}/{payload.repo}"}


@app.post("/api/connectors/confluence/search")
def ingest_confluence(payload: ConfluenceIngestRequest, x_role: Optional[str] = Header(default="operator")) -> Dict[str, object]:
    role = role_for_header(x_role)
    require_role(role, ["operator", "approver", "admin"])
    pages = fetch_confluence_pages(payload)
    added = 0
    for p in pages:
        persist_source_and_chunks("confluence", p["name"], "indexed", None, p["text"])
        added += 1
    return {"indexed_pages": added}


@app.post("/api/telemetry/events")
def ingest_telemetry(payload: TelemetryBatchRequest, x_role: Optional[str] = Header(default="operator")) -> Dict[str, int]:
    role = role_for_header(x_role)
    require_role(role, ["operator", "approver", "admin"])
    for ev in payload.events:
        store.add_telemetry(ev)
    return {"ingested": len(payload.events)}


@app.get("/api/analytics/overview")
def analytics_overview() -> Dict[str, object]:
    return store.analytics_overview()


@app.post("/api/decisions/rollback/propose")
def propose_rollback(
    payload: RollbackProposalRequest,
    x_role: Optional[str] = Header(default="operator"),
    x_actor: Optional[str] = Header(default="system-agent"),
) -> Dict[str, str]:
    role = role_for_header(x_role)
    require_role(role, ["operator", "approver", "admin"])
    req_id = make_id("approval")
    expiry = datetime.now(timezone.utc) + timedelta(minutes=max(1, payload.wait_minutes))
    store.create_approval(req_id, payload, x_actor or "system-agent", expiry)
    return {"approval_id": req_id, "status": "pending", "expires_at": expiry.isoformat()}


@app.get("/api/approvals")
def list_approvals(status: str = "pending") -> Dict[str, object]:
    return {"approvals": store.list_approvals(status)}


@app.post("/api/approvals/{approval_id}/decision")
def decide_approval(
    approval_id: str,
    payload: ApprovalDecisionRequest,
    x_role: Optional[str] = Header(default="viewer"),
    x_actor: Optional[str] = Header(default="human-reviewer"),
) -> Dict[str, str]:
    role = role_for_header(x_role)
    require_role(role, ["approver", "admin"])
    decision = payload.decision.strip().lower()
    if decision not in ["approve", "veto"]:
        raise HTTPException(status_code=400, detail="Decision must be one of: approve, veto")
    store.decide_approval(approval_id, x_actor or "human-reviewer", role, decision, payload.comment)
    return {"approval_id": approval_id, "status": "approved" if decision == "approve" else "vetoed"}


@app.post("/api/approvals/execute-due")
def execute_due_approvals(x_role: Optional[str] = Header(default="admin")) -> Dict[str, int]:
    role = role_for_header(x_role)
    require_role(role, ["admin", "approver"])
    executed = store.auto_execute_due_approvals()
    return {"executed": executed}


@app.post("/api/chat")
def chat(payload: ChatRequest) -> Dict[str, object]:
    context_chunks = store.retrieve_chunks(payload.message, payload.top_k)
    context_text = "\n\n".join([f"SOURCE: {c['source_name']}\nCONTENT: {c['content']}" for c in context_chunks])
    system_prompt = (
        "You are DeployIQ Copilot for industrial products. "
        "Cover downtime risk, alarm prioritization, reduced human load, decision recommendations, and stakeholder synchronization. "
        "Use provided context, identify likely root cause (internal vs external), and provide next actions."
    )
    user_prompt = (
        f"Question:\n{payload.message}\n\n"
        f"Context:\n{context_text if context_text else 'No indexed context available.'}\n"
    )
    try:
        answer = call_model(system_prompt, user_prompt)
    except Exception as exc:
        answer = f"Model call failed. Verify model endpoint settings. Error: {exc}"

    store.add_chat("user", payload.message)
    store.add_chat("assistant", answer)
    return {
        "answer": answer,
        "citations": [{"source": c["source_name"], "source_id": c["source_id"]} for c in context_chunks],
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(os.path.join(FRONTEND_DIR, "index.html"))


app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
