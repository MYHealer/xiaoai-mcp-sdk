#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline self-test for the public Xiaoai MCP SDK — no network, no credentials."""
import os
import py_compile
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ok -", msg)


def main():
    print("[compile] all modules")
    mods = ("mi_auth.py", "xiaoai_auth.py", "xiaoai_client.py", "server.py",
            "midrop_protocol.py", "midrop_send.py", "mitalk_ws.py")
    for name in mods:
        py_compile.compile(os.path.join(ROOT, name), doraise=True)
    check(True, "py_compile all 7 modules")

    import inspect
    import json
    import re
    import mi_auth
    import xiaoai_auth as xa
    import xiaoai_client as xc
    import midrop_protocol as mp
    import server

    print("[mi_auth] miclaw device id recipe")
    check(mi_auth._udevid("u", "d") == mi_auth._udevid("u", "d")
          and len(mi_auth._udevid("u", "d")) > 10,
          "uDevId derived deterministically, non-empty")
    check(mi_auth._udevid("u", "d") != mi_auth._udevid("ud", ""),
          "uDevId uses the underscore separator (miclaw recipe)")

    print("[xiaoai_auth] cookie from injected credentials")
    xa_cookie = xa.get_cookie({"token": "fake-st", "cUserId": "fake-cid"})
    check(xa_cookie == "serviceToken=fake-st; cUserId=fake-cid",
          "Cookie built from injected credentials, no hardcode")

    hdrs = xa.headers({"token": "fake-st", "cUserId": "fake-cid"})
    check("Cookie" in hdrs and "X-E2EE" not in hdrs,
          "agent-api headers: Cookie only, no X-E2EE")
    check(hdrs["Content-Type"] == "application/json", "JSON content type")
    check(xa.scrub({"Cookie": "x", "serviceToken": "y", "miclaw_slh": "s",
          "data": {"passToken": "z", "downloadUrl": "u", "ok": True}}) ==
          {"data": {"ok": True}}, "scrub removes secrets recursively")

    print("[midrop_protocol] cookie needs miclaw_slh / miclaw_ph")
    ck = mp._cookie({"serviceToken": "fake-st", "miclaw_slh": "fake-slh",
                     "miclaw_ph": "fake-ph", "cUserId": "fake-cid",
                     "userId": "fake-uid"})
    check("serviceToken=fake-st" in ck and "miclaw_slh=fake-slh" in ck
          and "miclaw_ph=fake-ph" in ck,
          "im-files cookie includes serviceToken + slh + ph")
    check("X-E2EE" not in ck, "im-files cookie never carries X-E2EE")

    print("[xiaoai_client] fake HTTP surface")
    urls = []

    def fake_http(method, url, headers, body, timeout):
        urls.append((method, url, dict(headers)))
        if url.endswith("/user/v2/status") or "user/v2/status" in url:
            payload = {"code": 0, "message": "OK", "data": {
                "levelName": "加强", "usedAmount": 123,
                "serviceToken": "leaked-st", "Cookie": "leaked-cookie"},
                "serviceToken": "leaked-st"}
            return 200, json.dumps(payload).encode()
        if url.endswith("/v2/agents"):
            return 200, b'[{"id":"a1","name":"agent-one","type":"chat","model":"m",' \
                        b'"tools":[{"type":"builtin:search","name":"","enabled":true}],' \
                        b'"skills":[],"system":"secret-system"}]'
        if url.endswith("/events") and method == "GET":
            return 200, b'[{"id":"e1","type":"agent.message","content":' \
                        b'{"report":"REPORT_TEXT","output":"OUTPUT_TEXT"},' \
                        b'"created_at":"now"}]'
        return 200, b"[]"

    client = xc.XiaoaiClient(credentials={"token": "fake-st", "cUserId": "fake-cid"},
                             http=fake_http)

    st = client.user_status()
    check(st["ok"] is True and st["data"]["levelName"] == "加强", "user_status parsed")
    check("serviceToken" not in str(st) and "Cookie" not in str(st),
          "user_status scrubbed real keys before return")

    cat = client.agent_catalog()
    check(cat["ok"] is True and cat["count"] == 1, "agent_catalog parsed")
    check(cat["agents"][0]["tools"][0]["type"] == "builtin:search"
          and "system" not in cat["agents"][0], "agent summary keeps type, drops system")

    ses = client.agent_sessions(session_id="s1", with_events=True)
    check(ses["dialog"] and ses["dialog"][0]["text"] == "OUTPUT_TEXT",
          "agent.message pick_text prefers output over report")

    print("[xiaoai_client] no-X-E2EE on real request path")
    check(all("X-E2EE" not in h for _, _, h in urls),
          "no request ever sends X-E2EE")

    print("[server] xiaoai_send_file tool registered")
    send_fn = getattr(server, "xiaoai_send_file", None)
    check(callable(send_fn), "server exposes xiaoai_send_file")
    params = inspect.signature(send_fn).parameters
    check(all(k in params for k in ("path", "to_device", "auto")),
          "xiaoai_send_file signature: path / to_device / auto")

    print("[security] no hardcoded credentials in sources")
    bad = re.compile(
        r"C:\\\\Users\\\\|E:\\\\逆向工程|v1:[0-9]+:ud:[A-Za-z0-9_-]{8,}|serviceToken=[A-Za-z0-9]{20,}"
        r"|ssecurity[\"']?\\s*[:=]\\s*[\"'][A-Za-z0-9+/=]{20,}",
        re.I,
    )
    srcs = list(mods) + [os.path.join("tests", "test_selftest.py")]
    for name in srcs:
        text = open(os.path.join(ROOT, name), encoding="utf-8").read()
        check(not bad.search(text), f"{name}: no hardcoded credential / user path")

    print("ALL OK (offline)")


if __name__ == "__main__":
    main()
