#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mitalk_ws.py — 小米 MiTalk WebSocket 协议（可移植）

来源: resources/libs/miTalkSdk.min.js
  URL   wss://milink-claw.s.migames.com
  封装  {appid:21029, service, miuin, seq, upstream{qua,device_info,extra,flag}, body}
  登录  milink.fastlogin.websocket → mitalksdk.account.missologin
  发消息 mitalksdk.chat.sendMsg
  心跳  milink.heartbeat

msg_type: Text=1 Image=2 Audio=3 Video=5 File=10
File msg_ext: {mimeType,url,file_size,md5,expire_ts,file_name,biz_ext,message_config}
message_config: {from_device_id, to_device_id_list}

用法:
  python mitalk_ws.py --send-file 文件.png --download-url https://... --to-device D218B830
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import sys
import time
import urllib.parse
from typing import Any, Dict, Optional

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

WS_URL = "wss://milink-claw.s.migames.com"
APP_ID = 21029
QUA = "v0.0.11-web-im.js"

# msg_type
MSG_TEXT, MSG_IMAGE, MSG_AUDIO, MSG_VIDEO, MSG_FILE = 1, 2, 3, 5, 10


def _load_auth() -> dict:
    here = os.path.dirname(os.path.abspath(__file__))
    for f in ("miclaw_auth.json", "mi_auth.json"):
        p = os.path.join(here, ".runtime", f)
        if os.path.exists(p):
            return json.load(open(p, encoding="utf-8"))
    raise SystemExit("no auth; run mi_auth first")


class MiniWS:
    """最小 RFC6455 客户端 — 仅支持 text 帧"""

    def __init__(self, url: str, timeout: float = 15.0):
        u = urllib.parse.urlparse(url)
        self.host = u.hostname
        self.port = u.port or 443
        self.path = u.path or "/"
        self.timeout = timeout
        self.sock: Optional[ssl.SSLSocket] = None
        self._buf = b""

    def connect(self) -> None:
        raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
        ctx = ssl.create_default_context()
        self.sock = ctx.wrap_socket(raw, server_hostname=self.host)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {self.path} HTTP/1.1\r\n"
            f"Host: {self.host}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "Origin: https://milink-claw.s.migames.com\r\n"
            "\r\n"
        )
        self.sock.sendall(req.encode())
        # read handshake resp
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("handshake closed")
            data += chunk
        head, _, rest = data.partition(b"\r\n\r\n")
        self._buf = rest
        status = head.split(b"\r\n", 1)[0].decode(errors="replace")
        if b"101" not in head[:40]:
            raise RuntimeError(f"handshake fail: {status}")

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("socket closed")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])  # FIN+text
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def recv_text(self, timeout: Optional[float] = None) -> str:
        if timeout:
            self.sock.settimeout(timeout)
        while True:
            h = self._recv_exact(2)
            opcode = h[0] & 0x0F
            ln = h[1] & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._recv_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._recv_exact(8))[0]
            if h[1] & 0x80:
                mask = self._recv_exact(4)
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(self._recv_exact(ln)))
            else:
                data = self._recv_exact(ln)
            if opcode == 0x1:
                return data.decode("utf-8", "replace")
            if opcode == 0x9:  # ping -> pong
                # ignore for minimal client
                continue
            if opcode == 0x8:
                raise RuntimeError("ws close")

    def close(self) -> None:
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass


class MiTalkClient:
    def __init__(self, auth: dict):
        self.auth = auth
        self.ws = MiniWS(WS_URL)
        self.seq = 1
        self.uuid = int(auth.get("userId") or 0)
        self.suid = ""
        self.service_token = auth.get("serviceToken") or auth.get("token") or ""
        self.device_id = auth.get("deviceId") or ("pc_" + hashlib.md5(
            (auth.get("userId") or "0").encode()).hexdigest())

    def _env(self, service: str, body: dict) -> dict:
        self.seq += 1
        return {
            "appid": APP_ID,
            "service": service,
            "miuin": self.uuid or 0,
            "seq": self.seq,
            "upstream": {
                "qua": QUA,
                "device_info": f"uniquedeviceid={self.device_id}&supportpushack=true",
                "extra": "",
                "flag": 0,
            },
            "body": body,
        }

    def rpc(self, service: str, body: dict, timeout: float = 12.0) -> dict:
        env = self._env(service, body)
        self.ws.send_text(json.dumps(env, ensure_ascii=False, separators=(",", ":")))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = self.ws.recv_text(timeout=max(0.5, deadline - time.time()))
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            # match by service or seq
            if msg.get("service") == service or msg.get("seq") == env["seq"]:
                return msg
            # keep listening for our response; drop pushes
            if msg.get("service", "").endswith("Rsp") or msg.get("service", "").startswith("mitalksdk.push"):
                continue
        raise TimeoutError(f"no response for {service}")

    def login(self) -> dict:
        self.ws.connect()
        # 1. fastlogin
        r = self.rpc("milink.fastlogin.websocket", {
            "serviceToken": self.service_token,
            "suid": "",
            "onoff": True,
            "extra": "",
            "passportLogin": True,
        })
        print("[fastlogin] code=", r.get("code"), "busi=", r.get("busi_code"),
              "keys=", list((r.get("body") or r).keys())[:12])
        body = r.get("body") or r
        if isinstance(body, dict):
            self.suid = str(body.get("suid") or body.get("miTalkSuid") or self.suid)
            st = body.get("service_token") or body.get("serviceToken")
            if st:
                self.service_token = st
            u = body.get("uuid") or body.get("miuin")
            if u:
                self.uuid = int(u)
        # 2. missologin
        r2 = self.rpc("mitalksdk.account.missologin", {
            "mid": self.uuid,
            "miServiceToken": self.service_token,
            "sid": "miclaw",
        })
        print("[missologin] code=", r2.get("code"), "busi=", r2.get("busi_code"))
        b2 = r2.get("body") or {}
        if isinstance(b2, dict):
            if b2.get("uuid"):
                self.uuid = int(b2["uuid"])
            if b2.get("suid"):
                self.suid = str(b2["suid"])
        return {"fastlogin": r, "missologin": r2, "uuid": self.uuid, "suid": self.suid}

    def send_file_msg(self, to_device_id: str, file_name: str, url: str,
                      size: int, md5: str = "", mime: str = "image/png",
                      expire_ts: int = 0) -> dict:
        body = {
            "from": self.uuid,
            "to": self.uuid,
            "msg_type": MSG_FILE,
            "msg_body": "",
            "msg_ext": {
                "mimeType": mime,
                "url": url,
                "file_size": size,
                "md5": md5,
                "expire_ts": expire_ts or int(time.time() * 1000) + 86400 * 365 * 10,
                "file_name": file_name,
                "biz_ext": {},
                "message_config": {
                    "from_device_id": self.device_id,
                    "to_device_id_list": [to_device_id],
                },
            },
            "cid": int(time.time() * 1000),
            "resend": False,
        }
        return self.rpc("mitalksdk.chat.sendMsg", body)


def _discover_phone_short() -> str:
    """动态取手机短码（自官方 ContinuityApp 档案），失败返回空串由调用方自定义。"""
    try:
        from discover_devices import discover
        return (discover().get("phone_short") or "").strip()
    except Exception:
        return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="MiTalk WebSocket file send")
    ap.add_argument("--send-file", metavar="FILE")
    ap.add_argument("--download-url", required=False)
    ap.add_argument("--to-device", default="",
                    help="目标 continuityId；缺省自动取当前账号手机短码")
    ap.add_argument("--md5", default="")
    args = ap.parse_args()

    if not args.to_device:
        args.to_device = _discover_phone_short()
    if not args.to_device:
        print("ERROR: 未指定 --to-device，且未能从官方档案解析手机短码。")
        print("       可运行 python discover_devices.py --json 手工确认后传入。")
        return 2

    auth = _load_auth()
    cli = MiTalkClient(auth)
    print("connecting", WS_URL, "uuid", cli.uuid)
    lg = cli.login()
    print("login uuid", lg["uuid"], "suid", (lg["suid"] or "")[:24])

    if args.send_file:
        path = args.send_file
        if not os.path.isabs(path):
            path = os.path.abspath(path)
        data = open(path, "rb").read()
        url = args.download_url
        if not url:
            print("need --download-url (from midrop_protocol.py)")
            return 1
        md5 = args.md5 or hashlib.md5(data).hexdigest()
        r = cli.send_file_msg(
            args.to_device, os.path.basename(path), url, len(data), md5=md5)
        print("[sendMsg]", json.dumps(r, ensure_ascii=False)[:500])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
