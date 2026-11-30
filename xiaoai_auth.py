# -*- coding: utf-8 -*-
"""Cookie layer: turn the locally obtained miclaw serviceToken into request headers.

No credential is hardcoded. Every token comes from ``mi_auth`` (QR login,
persisted under ``.runtime/``). Credentials can be injected for offline tests.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import mi_auth

SENSITIVE_KEYS = (
    "serviceToken", "ssecurity", "passToken", "jwt",
    "accessToken", "access_token", "Cookie", "cookie",
    "miclaw_slh", "miclaw_ph", "uploadUrl", "downloadUrl",
)


def get_cookie(credentials: Optional[Dict[str, Any]] = None) -> str:
    """Build the agent-api Cookie from credentials (injected or QR-login)."""
    c = credentials if credentials is not None else mi_auth.get_credentials()
    if not c:
        raise RuntimeError("no credentials: run `python mi_auth.py` to scan the QR code")
    st = c.get("token") or c.get("serviceToken") or ""
    if not st:
        raise RuntimeError("credential has no serviceToken")
    cid = c.get("cUserId") or ""
    return f"serviceToken={st}; cUserId={cid}"


def headers(credentials: Optional[Dict[str, Any]] = None,
            user_agent: str = "Hyperconnect/2.0.2.524") -> Dict[str, str]:
    """Headers accepted by the miclaw agent-api (Cookie only, no X-E2EE)."""
    return {
        "Cookie": get_cookie(credentials),
        "User-Agent": user_agent,
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }


def scrub(obj: Any) -> Any:
    """Recursively drop secret fields before returning data to callers."""
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items() if k not in SENSITIVE_KEYS}
    if isinstance(obj, (list, tuple)):
        return [scrub(v) for v in obj]
    return obj
