#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同频听 · 一起听 同步服务器（v2）

只依赖 aiohttp：
    python sync_server.py --port 8790

端点：
    GET  /          健康页
    GET  /health    JSON 状态
    GET  /ws        WebSocket 房间

v2 设计：房间共享一份「现在播什么」。
    任何一个人点歌(pick) → 服务器把歌写进房间状态 → 广播给所有人 → 各端用本机汽水音乐切到同一首。
    时间线用 epoch_ms（这首歌第 0 秒对应的服务器时间）表示：
        当前进度 = now_ms() - epoch_ms        （暂停时 = paused_pos_ms）
    各端汽水音乐真正开始出声后上报 started(at) → 服务器把 epoch_ms 推到最晚的那个人 → 进度以「最慢那位」为准，
    其他人超前了就微暂停等一下 —— 不需要任何人能拖进度条。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time

from aiohttp import web, WSMsgType

ROOM_ALPHABET = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")


def now_ms() -> int:
    return int(time.time() * 1000)


class Room:
    def __init__(self, code: str) -> None:
        self.code = code
        self.members: dict[str, dict] = {}   # cid -> {name, ws, lock, state, state_at}
        self.now: dict | None = None         # {track_id,title,artist,duration_ms,by,by_name,epoch_ms,paused,paused_pos_ms}
        self.created_at = now_ms()

    # ------------------------------------------------------------------
    def now_public(self) -> dict | None:
        if not self.now:
            return None
        n = self.now
        pos = n["paused_pos_ms"] if n.get("paused") else max(0, now_ms() - n["epoch_ms"])
        d = n.get("duration_ms") or 0
        if d:
            pos = min(pos, d)
        out = dict(n)
        out["pos_ms"] = int(pos)
        return out

    def info(self) -> dict:
        return {
            "t": "room",
            "code": self.code,
            "members": [
                {
                    "cid": cid,
                    "name": m["name"],
                    "state": m.get("state"),
                    "state_at": m.get("state_at", 0),
                }
                for cid, m in self.members.items()
            ],
        }

    async def send(self, cid: str, payload: dict) -> bool:
        m = self.members.get(cid)
        if not m:
            return False
        try:
            async with m["lock"]:
                await m["ws"].send_str(json.dumps(payload, ensure_ascii=False))
            return True
        except Exception:
            return False

    async def broadcast(self, payload: dict, skip: str | None = None) -> None:
        for cid in list(self.members):
            if cid == skip:
                continue
            ok = await self.send(cid, payload)
            if not ok:
                self.drop(cid)

    async def push_now(self) -> None:
        await self.broadcast({"t": "now", "now": self.now_public(), "s": now_ms()})

    def drop(self, cid: str) -> None:
        self.members.pop(cid, None)


ROOMS: dict[str, Room] = {}


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=25, max_msg_size=64 * 1024)
    await ws.prepare(request)

    room: Room | None = None
    cid: str | None = None

    try:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    data = json.loads(msg.data)
                except Exception:
                    continue
                if not isinstance(data, dict):
                    continue
                t = data.get("t")

                if t == "ping":
                    await ws.send_str(json.dumps({
                        "t": "pong", "id": data.get("id"),
                        "c": data.get("c"), "s": now_ms(),
                    }))
                    continue

                if t == "hello":
                    if room is not None:
                        continue
                    code = str(data.get("room", "")).strip().upper()[:12]
                    if not (4 <= len(code) <= 12) or any(ch not in ROOM_ALPHABET for ch in code):
                        await ws.send_str(json.dumps({"t": "error", "msg": "房间码不合法（4-12位字母数字）"}, ensure_ascii=False))
                        continue
                    cid = str(data.get("cid") or "").strip()[:32] or f"u{now_ms()}"
                    name = str(data.get("name") or "").strip()[:16] or "听友"

                    room = ROOMS.get(code)
                    if room is None:
                        room = ROOMS[code] = Room(code)

                    old = room.members.get(cid)
                    room.members[cid] = {
                        "name": name,
                        "ws": ws,
                        "lock": asyncio.Lock(),
                        "state": old.get("state") if old else None,
                        "state_at": old.get("state_at", 0) if old else 0,
                    }
                    await room.send(cid, {
                        "t": "welcome",
                        "cid": cid,
                        "room": room.info(),
                        "now": room.now_public(),
                        "s": now_ms(),
                    })
                    await room.broadcast(room.info(), skip=cid)
                    continue

                if room is None or cid is None:
                    continue

                if t == "pick":
                    """任一人点歌：{track:{track_id,title,artist,duration_ms}}"""
                    tr = data.get("track")
                    if not isinstance(tr, dict):
                        continue
                    tid = str(tr.get("track_id") or "").strip()
                    if not tid:
                        continue
                    m = room.members.get(cid) or {}
                    ts = now_ms()
                    room.now = {
                        "track_id": tid,
                        "title": str(tr.get("title") or "")[:80],
                        "artist": str(tr.get("artist") or "")[:80],
                        "duration_ms": int(tr.get("duration_ms") or 0),
                        "by": cid,
                        "by_name": m.get("name") or "听友",
                        "epoch_ms": ts,
                        "paused": False,
                        "paused_pos_ms": 0,
                        "pick_ms": ts,
                    }
                    await room.push_now()

                elif t == "pause":
                    n = room.now
                    if n and not n.get("paused"):
                        pos = max(0, now_ms() - n["epoch_ms"])
                        if n.get("duration_ms"):
                            pos = min(pos, n["duration_ms"])
                        n["paused"] = True
                        n["paused_pos_ms"] = int(pos)
                        await room.push_now()

                elif t == "resume":
                    n = room.now
                    if n and n.get("paused"):
                        n["epoch_ms"] = now_ms() - int(n.get("paused_pos_ms") or 0)
                        n["paused"] = False
                        await room.push_now()

                elif t == "started":
                    """某端汽水音乐真正开始出声了：at = 这首歌第 0 秒对应的服务器时间（毫秒）。
                    服务器把时间线往后推到最晚的那个人，其他人超前就微暂停等一下。"""
                    n = room.now
                    try:
                        at = int(data.get("at") or 0)
                    except Exception:
                        at = 0
                    if n and not n.get("paused") and at > 0:
                        # 只接受「同一首」的上报：最多比点歌时间晚 20 秒、且比当前 epoch 靠后
                        if at <= n["epoch_ms"] + 20000 and at > n["epoch_ms"]:
                            n["epoch_ms"] = at
                            await room.push_now()

                elif t == "my_state":
                    st = data.get("state")
                    m = room.members.get(cid)
                    if m is None or not isinstance(st, dict):
                        continue
                    m["state"] = st
                    m["state_at"] = now_ms()
                    await room.broadcast({
                        "t": "my_state", "cid": cid,
                        "state": st, "at": m["state_at"],
                    }, skip=cid)

            elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.ERROR):
                break
    finally:
        if room is not None and cid is not None:
            m = room.members.get(cid)
            if m is not None and m["ws"] is ws:
                room.drop(cid)
                if room.members:
                    await room.broadcast(room.info())
                else:
                    ROOMS.pop(room.code, None)
    return ws


async def index(request: web.Request) -> web.Response:
    return web.Response(
        text="同频听 同步服务器运行中。\n把客户端的「服务器地址」填成 ws://<这个IP>:<端口>/ws 即可。\n",
        content_type="text/plain",
        charset="utf-8",
    )


async def health(request: web.Request) -> web.Response:
    return web.json_response({
        "ok": True,
        "rooms": {
            code: {
                "members": len(r.members),
                "now": r.now_public(),
            }
            for code, r in ROOMS.items()
        },
        "clients": sum(len(r.members) for r in ROOMS.values()),
        "s": now_ms(),
    })


def build_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    app.router.add_get("/ws", ws_handler)
    return app


def main() -> None:
    ap = argparse.ArgumentParser(description="同频听 同步服务器")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8790)
    args = ap.parse_args()
    print(f"同频听 同步服务器 listening on {args.host}:{args.port}  (ws path: /ws)")
    web.run_app(build_app(), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()