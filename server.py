# -*- coding: utf-8 -*-
"""Public Xiaoai agent-api MCP server (read-first whitelist).

Four tools only, all backed by :class:`xiaoai_client.XiaoaiClient`:

    xiaoai_user_v2_status   miclaw membership/credit state (read-only, free)
    xiaoai_agent_catalog    preset agent directory          (read-only, free)
    xiaoai_agent_sessions   session list / replay           (read-only, free)
    xiaoai_cloud_ask        agent conversation              (MAY SPEND credit)

Credentials come solely from the local QR login (``python mi_auth.py``).
No token / cookie / device id / user path is hardcoded. GroupTask phone
control, MiIoT writes, credit-spending media actions, file upload/download
and nonce/TEE signing are deliberately NOT exposed.

Run::

    pip install mcp
    python mi_auth.py          # first time: scan QR with Mi Home / Xiaomi app
    python server.py           # stdio MCP server
"""
from __future__ import annotations

from typing import Any, Dict

from mcp.server.fastmcp import FastMCP

import xiaoai_client as xc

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


if __name__ == "__main__":
    mcp.run()
