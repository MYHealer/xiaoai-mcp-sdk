# -*- coding: utf-8 -*-
"""Public Xiaoai MCP server (read-first whitelist + one file-send tool).

Five tools, all backed by credentials obtained from the local QR login:

    xiaoai_user_v2_status   miclaw membership/credit state (read-only, free)
    xiaoai_agent_catalog    preset agent directory          (read-only, free)
    xiaoai_agent_sessions   session list / replay           (read-only, free)
    xiaoai_cloud_ask        agent conversation              (MAY SPEND credit)
    xiaoai_send_file        local file -> your phone        (free, side effect)

Credentials come solely from the local QR login (``python mi_auth.py``).
No token / cookie / device id / user path is hardcoded. GroupTask phone
control, MiIoT writes, credit-spending media actions and nonce/TEE signing
are deliberately NOT exposed. ``xiaoai_send_file`` does have a side effect:
it pushes a file-receive notification to your own already-bound phone.

Run::

    pip install mcp
    python mi_auth.py          # first time: scan QR with Mi Home / Xiaomi app
    python server.py           # stdio MCP server
"""
from __future__ import annotations

import contextlib
import sys
from typing import Any, Dict

from mcp.server.fastmcp import FastMCP

import xiaoai_client as xc
from xiaoai_auth import scrub

mcp = FastMCP("xiaoai-public")
_client = xc.XiaoaiClient()


@mcp.tool()
def xiaoai_user_v2_status(feature_id: str = xc.AGENT_FEATURE) -> Dict[str, Any]:
    """Read miclaw membership/credit status. Free and read-only."""
    return _client.user_status(feature_id=feature_id)


@mcp.tool()
def xiaoai_agent_catalog(include_system: bool = False) -> Dict[str, Any]:
    """List preset agents (id / model / tools / skills). Free and read-only."""
    return _client.agent_catalog(include_system=include_system)


@mcp.tool()
def xiaoai_agent_sessions(session_id: str = "", with_events: bool = False,
                          max_sessions: int = 20,
                          max_events: int = 50) -> Dict[str, Any]:
    """List sessions or replay one session's dialog. Free and read-only."""
    return _client.agent_sessions(
        session_id=session_id, with_events=with_events,
        max_sessions=max_sessions, max_events=max_events,
    )


@mcp.tool()
def xiaoai_cloud_ask(question: str, agent_id: str = xc.DEFAULT_AGENT,
                     listen_seconds: float = 45.0,
                     session_id: str = "") -> Dict[str, Any]:
    """Ask a preset agent. NOTE: may consume Xiaomi membership credit."""
    return _client.cloud_ask(
        question=question, agent_id=agent_id,
        listen_seconds=listen_seconds, session_id=session_id,
    )


@mcp.tool()
def xiaoai_send_file(path: str, to_device: str = "",
                     auto: bool = True) -> Dict[str, Any]:
    """Send a local file to your own phone (im-files upload + MiTalk A2A).

    Free (no membership credit), but it pushes a file-receive notification to
    your phone — a real side effect. With ``auto=True`` the phone device id is
    discovered from chat history; pass ``to_device`` to target one explicitly.
    """
    from pathlib import Path

    fp = Path(path).expanduser()
    if not fp.is_file():
        return {"ok": False, "error": f"file not found: {path}"}
    try:
        import midrop_send

        # midrop_send prints progress to stdout; MCP JSON-RPC uses stdout too.
        # Redirect progress to stderr so the protocol stream stays clean.
        with contextlib.redirect_stdout(sys.stderr):
            r = midrop_send.send_file(str(fp), to_device=to_device or "", auto=auto)
        if not isinstance(r, dict):
            return {"ok": False, "error": "unexpected send_file result"}
        inner_ok = bool(r.get("ok"))
        if inner_ok:
            note = "file pushed to phone; A2A transfer completed"
        elif r.get("error") == "NO_NOTIFY_ACK":
            note = "phone did not acknowledge the transfer (no notify-ack)"
        else:
            note = "uploaded but no completed receipt from phone"
        # Return only protocol metadata: never expose the signed download URL.
        return scrub({
            "ok": inner_ok,
            "acked": bool(r.get("acked")),
            "completed": bool(r.get("completed")),
            "to_device": r.get("to_device", ""),
            "pc_device": r.get("pc_device", ""),
            "taskId": r.get("taskId", ""),
            "note": note,
            "file": fp.name,
            "size": fp.stat().st_size,
        })
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


if __name__ == "__main__":
    mcp.run()
