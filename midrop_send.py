#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
midrop_send.py — 小米妙传一键发送（纯协议，可移植）

对齐 PC `uploadAndNotify` 真实时序（electron-main.js / engine-extensions-a2a）:
  ① passport serviceLogin?sid=miclaw → serviceToken
  ② im-files 上传 → downloadUrl
  ③ MiTalk  missologin + fastlogin
  ④ file.transfer  phase=notify   (rpc/synccall, role=user)  → 等 notify-ack
  ⑤ file.transfer  phase=uploaded (rpc/call,    role=agent)  → 对端拉云文件

envelope 形状（与 cft()/x5() 一致，外层 JSON-RPC 为 serializeMessage 线格式）:
  notify:   method=rpc/synccall  params.role=user   params.rpccallParams={phase,files}
  uploaded: method=rpc/call      params.role=agent  params.rpccallParams={phase,files}

用法:
  python midrop_send.py 文件.png --to-device v1:0:ud:<your-phone-device-id>
  python midrop_send.py 文件.png --auto
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from midrop_protocol import upload_file, load_auth  # noqa: E402
from mitalk_ws import MiTalkClient  # noqa: E402


def sniff_phone_device(cli: MiTalkClient, uid: int) -> str:
    """从 chat.pullOld 里找非本机的 v1:0:ud: 设备ID"""
    r = cli.rpc("mitalksdk.chat.pullOld",
                {"uid": uid, "peer": uid, "start_seq": 0, "limit": 20})
    msgs = (r.get("body") or {}).get("chat_message") or []
    for m in msgs:
        fs = m.get("from_suid") or ""
        if fs.startswith("v1:0:ud:"):
            return fs
        mc = (m.get("msg_ext") or {}).get("message_config") or {}
        for d in (mc.get("to_device_id_list") or []) + [mc.get("from_device_id")]:
            if isinstance(d, str) and d.startswith("v1:0:ud:"):
                return d
    blob = json.dumps(r, ensure_ascii=False)
    m = re.search(r"v1:0:ud:[A-Za-z0-9_-]+", blob)
    return m.group(0) if m else ""


def _file_meta(name: str, path: str, size: int, modified_ms: int, thumb=None) -> dict:
    d = {
        "name": name,
        "path": path,          # miclaw:///name — PC jyt() 的 L5() 形式
        "size": size,
        "modifiedTime": modified_ms,
    }
    if thumb:
        d["thumbnail"] = thumb
    return d


def _mid_state_path() -> str:
    """Local-only mid sequence state. Override with XIAOMI_MID_STATE if needed."""
    return os.environ.get("XIAOMI_MID_STATE", "").strip() or \
        os.path.join(HERE, ".runtime", "mid-cid.json")


def _load_mid_seq() -> tuple[str, int]:
    """mid = <cid>-<seqId>; the counter is kept locally, never hardcoded."""
    p = _mid_state_path()
    if os.path.exists(p):
        try:
            d = json.load(open(p, encoding="utf-8"))
            cid = str(d.get("cid") or "Tcg0IP")
            seq = int(d.get("seqId") or 1)
            return cid, seq
        except Exception:
            pass
    return "Tcg0IP", 1


def _bump_mid_seq(cid: str, seq: int) -> None:
    p = _mid_state_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        json.dump({"cid": cid, "seqId": str(seq + 1)}, open(p, "w", encoding="utf-8"))
    except Exception:
        pass


def _msg_body(kind: str, phase: str) -> str:
    """Xzr()→Vzr()：协议消息的 msg_body 是 A2A 摘要串，不是空格"""
    method = "rpc/synccall" if kind == "rpc/synccall" else "rpc/call"
    return f"A2A {method} file.transfer {phase}"


def _envelope(method: str, role: str, message_id: str, task_id: str, context_id: str,
              rpc_params: dict, meta: dict, env_id: int,
              is_result: bool = False, origin_message_id: str = "") -> dict:
    """mft() wire format: {jsonrpc,id,method,params:{...message, rpccallMethod, rpccallParams, metadata}}"""
    params = {
        "kind": "message",
        "role": role,
        "parts": [],
        "messageId": message_id,
        "taskId": task_id,
        "contextId": context_id,
        "rpccallMethod": "file.transfer",
        "rpccallParams": rpc_params,
        "metadata": meta,
    }
    if is_result:
        params["isResult"] = True
        params["originMessageId"] = origin_message_id
    return {"jsonrpc": "2.0", "id": env_id, "method": method, "params": params}


def send_files(paths, to_device: str = "", auto: bool = False,
               ack_timeout: float = 25.0) -> dict:
    paths = [os.path.abspath(p) for p in (paths if isinstance(paths, (list, tuple)) else [paths])]
    for path in paths:
        if not os.path.exists(path):
            raise SystemExit(f"file not found: {path}")

    auth = load_auth()
    ups = []
    metas = []
    for path in paths:
        name = os.path.basename(path)
        st = os.stat(path)
        print(f"[1/6] upload {name}")
        up = upload_file(path, auth)
        print(f"      downloadUrl = {up['downloadUrl'][:70]}…")
        ups.append(up)
        metas.append(_file_meta(name, f"miclaw:///{name}", st.st_size, int(st.st_mtime * 1000)))

    print("[2/6] MiTalk login")
    cli = MiTalkClient(auth)
    cli.ws.connect()
    r2 = cli.rpc("mitalksdk.account.missologin", {
        "mid": cli.uuid,
        "miServiceToken": cli.service_token,
        "sid": "miclaw",
    })
    b2 = r2.get("body") or {}
    cli.uuid = int(b2.get("uuid") or cli.uuid)
    cli.service_token = b2.get("serviceToken") or cli.service_token
    r1 = cli.rpc("milink.fastlogin.websocket", {
        "serviceToken": cli.service_token, "suid": "",
        "onoff": True, "extra": "", "passportLogin": True,
    })
    cli.uuid = int((r1.get("body") or {}).get("uuid") or cli.uuid)
    uid = cli.uuid
    print(f"      uuid={uid}")

    pc_dev = "v1:4:" + cli.device_id  # v1:4:pc_<md5>

    if auto or not to_device:
        print("[3/6] sniff phone device id")
        to_device = sniff_phone_device(cli, uid)
        print(f"      phone = {to_device}")
    if not to_device:
        raise SystemExit("need --to-device or history with phone suid")

    task_id = f"midrop-{int(time.time())}"
    context_id = task_id.split("/")[0]
    send_at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    def _mid(prefix: str) -> str:
        return f"msg-{int(time.time()*1000)}-{prefix}{os.urandom(2).hex()}"
    notify_mid = _mid("n")
    upload_mid = _mid("u")
    uploading_mid = _mid("p")

    # envelope.id / wire mid 必须全局唯一且单调递增。
    # 历史失败根因：①每次进程 env_id 从 1 起 → id 恒为 2，手机 JSON-RPC 去重后静默丢弃
    #             ②mid 与 ContinuityApp 竞态回绕（Tcg0IP-42 撞上一单 uploading）
    # 对齐官方：envelope.id 用时间戳大数；mid 用 cid-<ms 时间戳> 保证不撞
    ms0 = int(time.time() * 1000)
    cid0, seq0 = _load_mid_seq()
    # wire_mid 必须与官方 ContinuityApp 及其历史消息全局唯一。
    # 旧实现 max(seq0, ms0%10M) 依赖共享 mid-cid.json 水位，但 ContinuityApp 会
    # 把该文件回绕成小值 → wire_mid 重复 → 手机按 mid 去重静默丢弃 notify → 无 ack。
    # 对齐 oct_chain.py（3/3 COMPLETED）成功配方：时间戳大数 + 段偏移，不依赖共享水位。
    mid_counter = {"n": (ms0 % 10_000_000) + 400000}
    print(f"      [mid] file_seq0={seq0} wire_mid_base={mid_counter['n']} cid={cid0}")
    env_id = {"n": ms0 % 2_000_000_000}

    def _next_wire_mid() -> str:
        mid_counter["n"] += 1
        return f"{cid0}-{mid_counter['n']}"

    def _next_env_id() -> int:
        env_id["n"] += 1
        return env_id["n"]

    def _send_env(env: dict, phase: str, tag: str) -> dict | None:
        # device_extra = {linkType, envelope, mid, fromDevice, toDevices}  — 对齐 encode()
        device_extra = {
            "linkType": "a2a-task",
            "envelope": env,
            "mid": _next_wire_mid(),
            "fromDevice": pc_dev,
            "toDevices": [to_device],
        }
        seq = int(time.time() * 1000) % 100000 + 20000
        body = {
            "from": uid, "to": uid,
            "cid": int(time.time() * 1000),
            "msg_type": 1,
            "msg_body": _msg_body(env["method"], phase),
            "msg_ext": {
                "message_config": {
                    "from_device_id": pc_dev,
                    "to_device_id_list": [to_device],
                    "device_extra": json.dumps(device_extra, separators=(",", ":")),
                }
            },
            "msg_status": 0, "recaller": 0, "refMsg": None,
            "from_suid": pc_dev, "to_suid": "",
        }
        req = {
            "appid": 21029, "service": "mitalksdk.chat.sendMsg",
            "miuin": uid, "seq": seq,
            "upstream": {
                "qua": "v0.0.11-web-im.js",
                "device_info": f"uniquedeviceid={cli.device_id}&supportpushack=true",
                "extra": "", "flag": 0,
            },
            "body": body,
        }
        print(f"      [{tag}] msg_body={body['msg_body']!r} wire_mid={device_extra['mid']}")
        cli.ws.send_text(json.dumps(req, ensure_ascii=False, separators=(",", ":")))
        end = time.time() + 8
        while time.time() < end:
            try:
                raw = cli.ws.recv_text(timeout=3)
            except Exception:
                break
            msg = json.loads(raw)
            if msg.get("seq") == seq:
                print(f"      [{tag}] code={msg.get('code')} busi={msg.get('busi_code')} "
                      f"seq={(msg.get('body') or {}).get('seq')}")
                return msg
        print(f"      [{tag}] timeout")
        return None

    def _pull_envs(limit: int = 25):
        r = cli.rpc("mitalksdk.chat.pullOld",
                    {"uid": uid, "peer": uid, "start_seq": 0, "limit": limit})
        out = []
        for m in (r.get("body") or {}).get("chat_message") or []:
            mc = (m.get("msg_ext") or {}).get("message_config") or {}
            de = mc.get("device_extra")
            if not de:
                continue
            try:
                deo = json.loads(de) if isinstance(de, str) else de
            except Exception:
                continue
            env = deo.get("envelope") or {}
            params = env.get("params") or {}
            rp = params.get("rpccallParams") or {}
            out.append({
                "seq": m.get("seq"), "taskId": params.get("taskId"),
                "phase": rp.get("phase") or ((rp.get("result") or {}).get("data") or {}).get("phase")
                         or ((rp.get("error") or {}).get("code")),
                "isResult": params.get("isResult"),
                "origin": params.get("originMessageId"),
                "result": rp.get("result"), "error": rp.get("error"),
            })
        return out

    def _wait_notify_ack(timeout: float) -> bool:
        # ack 在 mitalksdk.push.notifyMsg 的 ntf.content（日志 [MaxDepth]），
        # WS 直读经常收不到，必须 pullOld 对账（2026-10-01 闭环根因）。
        # 2026-12-01 修复：去掉裸 recv_text() 抢帧。
        #   旧实现每轮先 cli.ws.recv_text(timeout=1.0) 再 cli.rpc(pullOld)，
        #   同一连接上裸读很可能把 pullOld 的响应帧读走 → rpc 读超时
        #   → [ack] pullOld fail#1: TimeoutError，异常虽被捕获但每轮都白等一帧。
        #   纯 pullOld 诊断（不裸读）稳定返回 54 条 code=0，证实抢帧是超时根因。
        #   裸读本就是 best-effort，去掉它不影响 ack 检测（pullOld 是主渠道）。
        print(f"      [ack] waiting notify-ack (originMessageId={notify_mid}) …")
        end = time.time() + timeout
        pull_fail = 0
        while time.time() < end:
            # pullOld 的 RPC 读超时（ssl.TimeoutError/OSError）不能冒泡：
            # 否则异常被 MCP 包装层吞掉，外层只看到 inner={}，误判为「无 ack」。
            # 局部捕获后继续等；不重发 notify（避免手机侧重复任务）。
            try:
                envs = _pull_envs(20)
                pull_fail = 0
            except Exception as e:
                pull_fail += 1
                print(f"      [ack] pullOld fail#{pull_fail}: {type(e).__name__}, retry")
                envs = []
            for p in envs:
                if p.get("taskId") != task_id:
                    continue
                if p.get("phase") == "notify-ack" or (p.get("isResult") and p.get("origin") == notify_mid):
                    print("      [ack] OK", p.get("result"))
                    return True
                if p.get("phase") == "notify-ack" or (p.get("isResult") and p.get("origin")):
                    print("      [ack] OK (any)", p.get("result"))
                    return True
            time.sleep(1.2)
        print("      [ack] timeout")
        return False

    def _wait_completed(timeout: float):
        """uploaded 是 rpc/call 异步：手机落盘后回 completed，靠 pullOld 对账判定（对齐 oct_chain）。"""
        print(f"      [completed] waiting (taskId={task_id}) …")
        end = time.time() + timeout
        fail = 0
        while time.time() < end:
            # 纯 pullOld，不裸 recv_text 抢帧（抢帧会把 pullOld 响应读走导致超时）。
            try:
                envs = _pull_envs(25)
                fail = 0
            except Exception as e:
                fail += 1
                print(f"      [completed] pullOld fail#{fail}: {type(e).__name__}, retry")
                envs = []
            for p in envs:
                if p.get("taskId") != task_id:
                    continue
                if p.get("phase") == "completed":
                    print("      [completed] OK", str(p.get("result"))[:200])
                    return True, p
                if p.get("phase") == "error":
                    print("      [completed] ERR", p.get("error"))
                    return False, p
            time.sleep(1.5)
        print("      [completed] timeout")
        return False, None

    # notify: rpc/synccall + role=user  (cft)
    # 根因（2026-10-01 实测 3/3 COMPLETED）：必须等 notify-ack 再 uploading/uploaded。
    # 未 ack 就 uploaded → 手机 LOST_OR_UNKNOWN「No active transfer for uploaded」。
    print(f"[4/6] notify → {to_device}")
    notify_env = _envelope("rpc/synccall", "user", notify_mid, task_id, context_id,
                           {"phase": "notify", "files": metas},
                           {"sendAt": send_at}, _next_env_id())
    r_notify = _send_env(notify_env, "notify", "notify")
    acked = _wait_notify_ack(ack_timeout)
    if not acked:
        print("[4/6] ABORT: no notify-ack (phone did not register transfer)")
        _bump_mid_seq(cid0, mid_counter["n"])
        return {
            "ok": False, "acked": False, "error": "NO_NOTIFY_ACK",
            "upload": ups[0] if len(ups) == 1 else ups, "uploads": ups,
            "to_device": to_device, "pc_device": pc_dev, "taskId": task_id, "resp": None,
        }

    # uploading 100%: x5 role=agent rpc/call
    print("[5/6] uploading(100%)")
    prog = [{"name": m["name"], "percent": 100, "bytesTransferred": m["size"]} for m in metas]
    up_env = _envelope("rpc/call", "agent", uploading_mid, task_id, context_id,
                       {"phase": "uploading", "progress": prog, "files": metas},
                       {"sendAt": send_at}, _next_env_id())
    _send_env(up_env, "uploading", "uploading")

    print("[6/6] uploaded")
    uploaded_files = []
    for up, meta in zip(ups, metas):
        f = dict(meta)
        f["cloudUrl"] = up["downloadUrl"]
        uploaded_files.append(f)
    uploaded_env = _envelope("rpc/call", "agent", upload_mid, task_id, context_id,
                             {"phase": "uploaded", "files": uploaded_files},
                             {"sendAt": send_at}, _next_env_id())
    resp = _send_env(uploaded_env, "uploaded", "uploaded")
    # uploaded 是 rpc/call 异步：同步回执常收不到（成功单亦然），
    # 真闭环判据 = 手机落盘回 phase=completed（对齐 oct_chain / findings）。
    completed, comp_env = _wait_completed(40.0)
    _bump_mid_seq(cid0, mid_counter["n"])  # 写回高位水位，避免 ContinuityApp 回绕
    ok = acked and completed
    return {
        "ok": ok, "acked": acked, "completed": completed,
        "completed_files": (comp_env or {}).get("files"),
        "upload": ups[0] if len(ups) == 1 else ups,
        "uploads": ups, "to_device": to_device,
        "pc_device": pc_dev, "taskId": task_id, "resp": resp,
    }


def send_file(path: str, to_device: str = "", auto: bool = False) -> dict:
    return send_files([path], to_device=to_device, auto=auto)


def main() -> int:
    ap = argparse.ArgumentParser(description="Xiaomi midrop send (protocol only)")
    ap.add_argument("file", nargs="+")
    ap.add_argument("--to-device", default="", help="v1:0:ud:xxx")
    ap.add_argument("--auto", action="store_true", help="从历史嗅探手机设备ID")
    ap.add_argument("--ack-timeout", type=float, default=20.0)
    args = ap.parse_args()
    paths = []
    for f in args.file:
        path = f if os.path.isabs(f) else os.path.abspath(f)
        if not os.path.exists(path):
            print("file not found", path)
            return 1
        paths.append(path)
    r = send_files(paths, to_device=args.to_device, auto=args.auto,
                   ack_timeout=args.ack_timeout)
    print("RESULT:", "OK" if r["ok"] else "FAIL")
    print(json.dumps({k: r[k] for k in ("ok", "acked", "to_device", "pc_device", "taskId")},
                     ensure_ascii=False))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
