# -*- coding: utf-8 -*-
"""Read-only Xiaoai agent-api client built on QR-login credentials.

Every credential comes from ``mi_auth`` (QR login, ``.runtime/miclaw_auth.json``)
or is injected explicitly by the caller. Nothing is hardcoded.

Public surface (whitelist):
    user_status()      -- miclaw membership/credit state  (read-only, free)
    agent_catalog()    -- preset agent directory          (read-only, free)
    agent_sessions()   -- session list / replay           (read-only, free)
    cloud_ask()        -- agent conversation              (MAY SPEND credit)

Deliberately NOT included: GroupTask phone control, MiIoT writes, credit-
spending media actions, file upload/download, nonce/TEE signing.
"""
from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import xiaoai_auth

AGENT_API = "https://api.miclaw.xiaomi.net/miclaw/pc/agent-api"
USER_STATUS_API = "https://api.miclaw.xiaomi.net/osbot/pc/user/v2/status"
AGENT_BIZ = "xiaoai_pc"
AGENT_FEATURE = "common"
DEFAULT_AGENT = "febdfad6c119"  # deep-research-assistant

TEXT_KEYS = ("output", "report", "report_preview", "text", "message", "summary")

HttpCall = Callable[[str, str, Dict[str, str], Optional[bytes], float],
                    Tuple[int, bytes]]


def urlopen_http(method: str, url: str, headers: Dict[str, str],
                 body: Optional[bytes] = None,
                 timeout: float = 30.0) -> Tuple[int, bytes]:
    """Default HTTP caller: urllib. Matches the agent-api Cookie-only chain."""
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(
            req, timeout=timeout, context=ssl.create_default_context()
        ) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return 0, repr(e).encode("utf-8", "replace")


def pick_text(content: Any) -> str:
    """agent.message.content -> human-readable text (output > report > ...)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if not isinstance(content, dict):
        return json.dumps(content, ensure_ascii=False)[:800]
    for key in TEXT_KEYS:
        value = content.get(key)
        if isinstance(value, str) and value.strip():
            return value
    inner = content.get("content")
    if isinstance(inner, dict):
        for key in TEXT_KEYS:
            value = inner.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return json.dumps(content, ensure_ascii=False)[:800]


def _parse(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None


class XiaoaiClient:
    """Cookie-only agent-api client. Inject credentials/http for offline tests."""

    def __init__(self, credentials: Optional[Dict[str, Any]] = None,
                 http: Optional[HttpCall] = None,
                 user_agent: str = "Hyperconnect/2.0.2.524") -> None:
        self.credentials = credentials  # None -> QR login via mi_auth
        self.http = http or urlopen_http
        self.user_agent = user_agent

    def _headers(self) -> Dict[str, str]:
        return xiaoai_auth.headers(self.credentials, self.user_agent)

    def _call(self, method: str, url: str, body: Optional[dict] = None,
              timeout: float = 30.0) -> Tuple[int, Any]:
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8")
        status, raw = self.http(method, url, self._headers(), data, timeout)
        return status, _parse(raw)

    @staticmethod
    def _query() -> str:
        return "?" + urllib.parse.urlencode({
            "bizId": AGENT_BIZ, "featureId": AGENT_FEATURE,
        })

    # ── free read-only surfaces ────────────────────────────────────
    def user_status(self, feature_id: str = AGENT_FEATURE) -> Dict[str, Any]:
        url = USER_STATUS_API + "?" + urllib.parse.urlencode({
            "bizId": AGENT_BIZ, "featureId": feature_id or AGENT_FEATURE,
        })
        status, js = self._call("GET", url, timeout=20.0)
        data = (js or {}).get("data") or {}
        return xiaoai_auth.scrub({
            "ok": bool(js and js.get("code") == 0),
            "status": status,
            "data": data,
            "message": (js or {}).get("message"),
            "source": "api.miclaw.xiaomi.net /osbot/pc/user/v2/status",
        })

    @staticmethod
    def _summarize_agent(item: dict) -> Dict[str, Any]:
        tools = item.get("tools") or []
        skills = item.get("skills") or []
        return {
            "id": item.get("id"),
            "name": item.get("name"),
            "type": item.get("type"),
            "model": item.get("model") or "",
            "max_iterations": item.get("max_iterations"),
            "is_preset": item.get("is_preset"),
            "version": item.get("version"),
            "description": item.get("description") or "",
            "metadata": item.get("metadata") or {},
            "system_len": len(item.get("system") or ""),
            "tools": [
                {"type": t.get("type"), "name": t.get("name"),
                 "enabled": t.get("enabled")}
                for t in tools if isinstance(t, dict)
            ],
            "skills": [
                {"type": s.get("type"), "skill_id": s.get("skill_id"),
                 "name": s.get("name")}
                for s in skills if isinstance(s, dict)
            ],
            "mcp_servers": item.get("mcp_servers") or [],
        }

    def agent_catalog(self, include_system: bool = False) -> Dict[str, Any]:
        status, body = self._call("GET", AGENT_API + "/v2/agents", timeout=20.0)
        if status != 200:
            return {"ok": False, "http": status,
                    "error": "agent catalog request failed"}
        agents = body if isinstance(body, list) else (
            (body or {}).get("data") or (body or {}).get("agents") or []
        )
        out: List[Dict[str, Any]] = []
        for item in agents:
            if not isinstance(item, dict):
                continue
            summary = self._summarize_agent(item)
            if include_system:
                summary["system"] = item.get("system") or ""
            out.append(summary)
        type_index: Dict[str, List[str]] = {}
        for entry in out:
            for tool in entry["tools"]:
                type_index.setdefault(tool["type"] or "?", []).append(
                    entry["name"] or "")
        return xiaoai_auth.scrub({
            "ok": True,
            "http": status,
            "count": len(out),
            "agent_types": sorted({e["type"] for e in out}),
            "models": sorted({e["model"] for e in out if e["model"]}),
            "tool_type_index": type_index,
            "agents": out,
        })

    def agent_sessions(self, session_id: str = "", with_events: bool = False,
                       max_sessions: int = 20,
                       max_events: int = 50) -> Dict[str, Any]:
        base = AGENT_API + "/v2/sessions"
        if session_id:
            status, body = self._call("GET", base + "/" + session_id)
            if status != 200:
                return {"ok": False, "http": status,
                        "error": "session request failed"}
            result: Dict[str, Any] = {
                "ok": True, "http": status, "session": body or {},
            }
            if with_events:
                est, eb = self._call("GET", base + "/" + session_id + "/events")
                events = eb if isinstance(eb, list) else []
                dialog = []
                for event in events:
                    if not isinstance(event, dict):
                        continue
                    content = event.get("content") or {}
                    kind = event.get("type")
                    if kind == "user.message":
                        text = (content.get("text") or "") if isinstance(
                            content, dict) else ""
                        dialog.append({"role": "user", "text": str(text)[:2000],
                                       "at": event.get("created_at")})
                    elif kind == "agent.message":
                        dialog.append({"role": "agent",
                                       "text": pick_text(content)[:4000],
                                       "at": event.get("created_at")})
                result.update({
                    "events_http": est, "event_count": len(events),
                    "events": events[:max_events], "dialog": dialog,
                })
            return xiaoai_auth.scrub(result)

        status, body = self._call("GET", base)
        if status != 200:
            return {"ok": False, "http": status,
                    "error": "session list request failed"}
        sessions = body if isinstance(body, list) else []
        slim = []
        for item in sessions[:max_sessions]:
            if not isinstance(item, dict):
                continue
            slim.append({
                "id": item.get("id"), "agent_id": item.get("agent_id"),
                "mode": item.get("mode"), "state": item.get("state"),
                "created_at": item.get("created_at"),
                "updated_at": item.get("updated_at"),
                "metadata": item.get("metadata") or {},
                "error": item.get("error") or "",
            })
        states: Dict[str, int] = {}
        for item in slim:
            key = item["state"] or "?"
            states[key] = states.get(key, 0) + 1
        return xiaoai_auth.scrub({
            "ok": True, "http": status, "returned": len(slim),
            "total_available": len(sessions), "states": states,
            "sessions": slim,
        })

    # ── credit-consuming surface ───────────────────────────────────
    def cloud_ask(self, question: str, agent_id: str = DEFAULT_AGENT,
                  listen_seconds: float = 45.0,
                  session_id: str = "") -> Dict[str, Any]:
        """Agent conversation. NOTE: may consume Xiaomi membership credit."""
        query = self._query()
        sid = session_id.strip()
        if not sid:
            status, body = self._call("POST", AGENT_API + "/v2/sessions" + query, {
                "agent_id": agent_id, "mode": "default", "metadata": {},
            }, timeout=25.0)
            sid = (body or {}).get("id") if isinstance(body, dict) else None
            if status not in (200, 201) or not sid:
                return {"ok": False, "error": "create-session failed",
                        "http": status, "agent_id": agent_id}

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        status, _ = self._call("POST",
                               AGENT_API + "/v2/sessions/" + sid + "/events" + query,
                               {"type": "user.message",
                                "content": f"[当前时间: {now}]\n{question}",
                                "metadata": {}}, timeout=25.0)
        if status not in (200, 201):
            return {"ok": False, "error": "send-event failed",
                    "http": status, "session_id": sid}

        deadline = time.monotonic() + listen_seconds
        seen = set()
        progress: List[str] = []
        answer = ""
        while time.monotonic() < deadline:
            _, events = self._call("GET",
                                   AGENT_API + "/v2/sessions/" + sid + "/events")
            if isinstance(events, dict):
                events = events.get("events") or events.get("data") or []
            for event in events if isinstance(events, list) else []:
                if not isinstance(event, dict) or event.get("id") in seen:
                    continue
                seen.add(event.get("id"))
                kind = event.get("type")
                if kind == "agent.message":
                    text = pick_text(event.get("content"))
                    if text:
                        answer = text
                elif kind == "agent.progress":
                    text = pick_text(event.get("content"))
                    if text and text not in progress:
                        progress.append(text)
            if answer:
                break
            time.sleep(1.0)
        out: Dict[str, Any] = {
            "ok": bool(answer), "agent_id": agent_id,
            "session_id": sid, "answer": answer, "progress": progress,
        }
        if not answer:
            out["note"] = "no agent.message within the listen window; retry or inspect progress"
        return xiaoai_auth.scrub(out)
