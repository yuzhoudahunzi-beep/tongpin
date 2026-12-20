#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同频听 · 一起听（v2.0）

一起听 = 房间里任何一个人点歌，所有人的汽水音乐同时切到同一首并一起从头播。

工作方式：
  1. 点歌：在汽水音乐里「分享 → 复制链接」→ 粘贴进同频听 → 解析出 track_id + 歌名 + 歌手 + 时长
  2. 同步：服务器把「现在播哪首」写进房间状态并广播 → 每台电脑调用 luna:// deep link
           （luna://luna.com/playing?track_id=xxx&media_type=track）让本机汽水音乐切歌、从头播
  3. 对齐：各端汽水真正开始出声后上报「第 0 秒对应的服务器时间」→ 服务器把时间线推到最后开始的那位
           → 超前的人用媒体键「暂停 drift 毫秒再继续」微调对齐（汽水没有可拖的进度条，这样不用拖）
  4. 读取本机进度：不用 SMTC —— 进程名 + 音频会话判定在播，UI Automation 读汽水窗口里的 "00:29 / 04:05"

界面是本地网页：http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import sys
import time
import uuid
import webbrowser
from pathlib import Path

from aiohttp import ClientSession, WSMsgType, web

HERE = Path(__file__).resolve().parent
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    RES_DIR = Path(sys._MEIPASS)
else:
    RES_DIR = HERE.parent
WEB_DIR = RES_DIR / "web"
CONFIG_DIR = Path.home() / ".tongpin"
CONFIG_FILE = CONFIG_DIR / "config.json"

DEFAULT_CONFIG = {
    "server": "ws://127.0.0.1:8790/ws",
    "name": "",
    "auto_align": True,
    "threshold_ms": 900,
    "aliases": {},
}

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ROOM_RE = re.compile(r"^[A-Z0-9]{4,12}$")


# ---------------------------------------------------------------- 小工具
def now_ms() -> float:
    return time.time() * 1000


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        if CONFIG_FILE.exists():
            cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass
    return cfg


def save_config(cfg: dict) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def fmt_time(ms: float | None) -> str:
    if ms is None:
        return "--:--"
    s = max(0.0, ms / 1000.0)
    return f"{int(s // 60):02d}:{int(s % 60):02d}"


def new_room_code(n: int = 5) -> str:
    return "".join(random.choice(CODE_ALPHABET) for _ in range(n))


def local_ips() -> list[str]:
    """本机局域网 IP（给朋友填服务器地址用）"""
    import socket
    ips: list[str] = []
    try:
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sk.settimeout(0.5)
        sk.connect(("223.5.5.5", 80))
        ips.append(sk.getsockname()[0])
        sk.close()
    except Exception:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except Exception:
        pass
    return [ip for ip in ips if ip and not ip.startswith("127.")]


# ---------------------------------------------------------------- 主程序
class App:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.cfg = load_config()
        self.name = (args.name or self.cfg.get("name") or "听友")[:16]
        self.server = args.server or self.cfg.get("server") or DEFAULT_CONFIG["server"]
        self.threshold = max(900, int(self.cfg.get("threshold_ms", 900)))
        self.auto_align = bool(self.cfg.get("auto_align", True))
        self.cid = "c" + uuid.uuid4().hex[:10]

        # 连接状态
        self.room_code: str | None = None
        self.ws = None
        self.ws_task: asyncio.Task | None = None
        self.connected = False
        self.conn_err = ""
        self.offset_ms = 0.0          # 服务器时钟 - 本机时钟
        self.rtt_ms = 0
        self.ping_samples: list[tuple[float, float]] = []
        self.pings: dict[int, float] = {}

        # 房间状态
        self.members: list[dict] = []
        self.room_now: dict | None = None
        self.room_now_s: float = 0.0

        # 本机状态
        self.local: dict | None = None
        self.last_sent_ms = 0.0
        self.poll_err = ""

        # 一起听 跟随/对齐 状态
        self.applied_track: str = ""
        self.applied_pick_ms: int = 0
        self.follow_task: asyncio.Task | None = None
        self.align_hold_until = 0.0
        self.align_cooldown_until = 0.0
        self.align_lock = asyncio.Lock()
        self.drift_ms: float | None = None
        self.my_paused_ok = True
        self.note = ""
        self.action_log: list[str] = []

        # 内置同步服务器
        self.local_server_running = False
        self.local_server_port = 0
        self.local_server_err = ""
        self.local_urls: list[str] = []
        self._sync_runner = None

        # 媒体读取器（汽水音乐）
        self.media = self._make_media()
        self.media_err = ""

    def _make_media(self):
        try:
            from soda import SodaReader
            return SodaReader()
        except Exception as e:  # pragma: no cover
            self.media_err = f"加载汽水音乐识别模块失败: {e}"
            return None

    def log(self, text: str) -> None:
        self.action_log.append(f"{time.strftime('%H:%M:%S')} {text}")
        self.action_log = self.action_log[-8:]

    # ------------------------------------------------------------ 内置同步服务器
    async def start_local_server(self, port: int = 8790) -> None:
        if not self.cfg.get("local_server", True):
            return
        try:
            from sync_server import build_app as build_sync_app
            runner = web.AppRunner(build_sync_app())
            await runner.setup()
            site = web.TCPSite(runner, "0.0.0.0", port)
            try:
                await site.start()
            except OSError:
                await runner.cleanup()
                self.local_server_err = f"{port} 端口被占用，未开启内置服务器（可能已经开着一个同频听）"
                return
            self._sync_runner = runner
            self.local_server_running = True
            self.local_server_port = port
            self.local_urls = [f"ws://{ip}:{port}/ws" for ip in local_ips()]
        except Exception as e:
            self.local_server_err = f"{type(e).__name__}: {e}"

    # ------------------------------------------------------------ 本地轮询 + 上报
    async def poll_local(self) -> None:
        while True:
            try:
                if self.media is not None and getattr(self.media, "available", True):
                    self.local = await self.media.read()
                else:
                    self.local = None
            except Exception as e:
                self.poll_err = f"{type(e).__name__}: {e}"
            await self.maybe_push()
            await asyncio.sleep(0.25)

    def local_pos_now(self) -> float | None:
        l = self.local
        if not l:
            return None
        p = float(l.get("position_ms") or 0)
        if l.get("is_playing"):
            p += max(0.0, now_ms() - float(l.get("ts_ms") or now_ms()))
        dur = l.get("duration_ms") or 0
        if dur:
            p = min(p, float(dur))
        return max(0.0, p)

    def server_now(self) -> float:
        return now_ms() + self.offset_ms

    def room_pos_now(self) -> float | None:
        n = self.room_now
        if not n:
            return None
        if n.get("paused"):
            pos = float(n.get("paused_pos_ms") or 0)
        else:
            pos = self.server_now() - float(n.get("epoch_ms") or 0)
        dur = n.get("duration_ms") or 0
        if dur:
            pos = min(pos, float(dur))
        return max(0.0, pos)

    async def maybe_push(self) -> None:
        if not (self.connected and self.ws is not None and self.room_code):
            return
        t = now_ms()
        if t - self.last_sent_ms < 1000:
            return
        self.last_sent_ms = t
        l = self.local or {}
        state = {
            "pos_ms": int(self.local_pos_now() or 0),
            "playing": bool(l.get("is_playing")),
            "uia": bool(l.get("uia_ok")),
            "drift_ms": None if self.drift_ms is None else int(self.drift_ms),
            "track_id": self.applied_track,
        }
        try:
            await self.ws.send_json({"t": "my_state", "state": state})
        except Exception:
            pass

    # ------------------------------------------------------------ WebSocket
    async def ws_loop(self) -> None:
        backoff = 1.0
        try:
            while True:
                try:
                    async with ClientSession() as http:
                        async with http.ws_connect(self.server, heartbeat=20, timeout=8) as ws:
                            self.ws = ws
                            self.connected = True
                            self.conn_err = ""
                            backoff = 1.0
                            await ws.send_json({
                                "t": "hello", "room": self.room_code,
                                "name": self.name, "cid": self.cid,
                            })
                            ping_task = asyncio.create_task(self.ping_loop(ws))
                            try:
                                async for msg in ws:
                                    if msg.type == WSMsgType.TEXT:
                                        try:
                                            self.on_msg(json.loads(msg.data))
                                        except Exception:
                                            pass
                                    elif msg.type == WSMsgType.ERROR:
                                        break
                            finally:
                                ping_task.cancel()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    self.conn_err = f"{type(e).__name__}: {e}"
                finally:
                    self.connected = False
                    self.ws = None
                    self.members = []
                await asyncio.sleep(backoff)
                backoff = min(backoff * 1.6, 8.0)
        except asyncio.CancelledError:
            return

    async def ping_loop(self, ws) -> None:
        i = 0
        try:
            while True:
                t0 = now_ms()
                self.pings[i] = t0
                if len(self.pings) > 24:
                    for k in list(self.pings)[:-12]:
                        self.pings.pop(k, None)
                await ws.send_json({"t": "ping", "id": i, "c": t0})
                i += 1
                await asyncio.sleep(2)
        except asyncio.CancelledError:
            return
        except Exception:
            return

    def on_msg(self, d: dict) -> None:
        t = d.get("t")
        if t == "pong":
            c = d.get("c")
            if not c:
                return
            t1 = now_ms()
            rtt = t1 - c
            off = d.get("s", 0) - (c + t1) / 2
            self.ping_samples.append((rtt, off))
            if len(self.ping_samples) > 12:
                self.ping_samples.pop(0)
            best = sorted(self.ping_samples, key=lambda x: x[0])[:4]
            self.offset_ms = sum(o for _, o in best) / len(best)
            self.rtt_ms = int(min(r for r, _ in best))

        elif t == "welcome":
            self._apply_room(d.get("room") or {})
            self.room_now = d.get("now")
            self.room_now_s = d.get("s", 0)
            self.log(f"进入房间 {self.room_code}")
            self._maybe_follow()

        elif t == "room":
            self._apply_room(d)

        elif t == "now":
            self.room_now = d.get("now")
            self.room_now_s = d.get("s", 0)
            self._maybe_follow()

        elif t == "my_state":
            for m in self.members:
                if m.get("cid") == d.get("cid"):
                    m["state"] = d.get("state")
                    m["state_at"] = d.get("at", 0)

    def _apply_room(self, room: dict) -> None:
        self.room_code = room.get("code") or self.room_code
        self.members = room.get("members") or []

    def _maybe_follow(self) -> None:
        """房间当前歌曲和本机已跟随的不一样 → 让本机汽水音乐切歌。"""
        n = self.room_now
        if not n or not n.get("track_id"):
            return
        tid = str(n.get("track_id"))
        pk_ms = n.get("pick_ms") or n.get("epoch_ms") or 0
        # 同一首歌被重新点了一次（pick_ms 变了）也算新的点歌 → 要重头放
        if tid == self.applied_track and pk_ms == self.applied_pick_ms:
            return
        if self.follow_task is not None and not self.follow_task.done():
            self.follow_task.cancel()
        self.applied_track = tid
        self.applied_pick_ms = pk_ms
        self.drift_ms = None
        self.align_hold_until = now_ms() + 9000
        self.align_cooldown_until = 0.0
        self.follow_task = asyncio.create_task(self.follow_track(dict(n)))

    # ------------------------------------------------------------ 跟着切歌
    async def follow_track(self, track: dict) -> None:
        import soda as soda_mod
        tid = str(track.get("track_id") or "")
        title = track.get("title") or ""
        dur = int(track.get("duration_ms") or 0)
        self.note = f"正在让本机汽水音乐切到《{title}》…"
        # 要切的就是本机正在放的那首、而且已经播了一段：汽水对同一首歌的 deeplink 不会重头放，
        # 先切到一首临时歌把它「顶」走，再切回目标歌 → 保证从头出声
        try:
            loc = self.local or {}
            same = ((loc.get("title") or "") == title and dur
                    and abs(int(loc.get("duration_ms") or 0) - dur) < 3000)
            if same and int(loc.get("position_ms") or 0) > 6000:
                dummy = soda_mod.DUMMY_TRACK_ID if soda_mod.DUMMY_TRACK_ID != tid else "7564407178364667944"
                await asyncio.to_thread(soda_mod.play_track, dummy)
                self.log("目标歌正在本机播着 → 先临时切走再切回，保证从头播")
                t0 = now_ms()
                while now_ms() - t0 < 4000:
                    sc0 = await asyncio.to_thread(self.media._scan) if self.media is not None else None
                    if sc0 and sc0.get("peak") is not None and sc0["peak"] <= 0.0004:
                        break
                    await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        ok, msg = await asyncio.to_thread(soda_mod.play_track, tid)
        if not ok:
            self.note = msg
            self.log("切歌失败：" + msg)
            return
        self.log(f"呼出汽水音乐 →《{title}》- {track.get('artist', '')}")
        # 等本机汽水真的开始出声：
        #   切歌时旧歌先停（音频峰值掉到 0）→ 新歌出声（峰值起来）的那一刻 = 这首歌第 0 秒
        #   用峰值（每 40ms 采一次）比读界面上的秒数准得多。界面可读时顺便用 UIA 读数兜底。
        t_fire = now_ms()
        reported = False
        saw_silence = False
        last_uia_try = 0.0
        esc_sent = False
        retried = False
        try:
            while now_ms() - t_fire < 25000:
                if self.applied_track != tid:
                    return
                sc = None
                try:
                    if self.media is not None:
                        sc = await asyncio.to_thread(self.media._scan)
                except Exception:
                    sc = None
                peak = None if sc is None else sc.get("peak")
                now = now_ms()
                # deeplink 会把汽水带到「歌曲详情页」（没有底部进度条）→ 约 2.4 秒后发 ESC 退回主界面
                if not esc_sent and now - t_fire >= 2400:
                    esc_sent = True
                    win = (sc or {}).get("win")
                    if win and win.get("hwnd"):
                        await asyncio.to_thread(soda_mod.send_escape, win["hwnd"])
                if peak is not None:
                    if peak <= 0.0004:
                        saw_silence = True
                    elif saw_silence and peak > 0.0008:
                        at = int(self.server_now())
                        reported = True
                        await self._send({"t": "started", "at": at})
                        self.log(f"本机汽水开始出声（点歌后 {int(now - t_fire)}ms）已上报")
                        break
                # 兜底：没看到静音间隙（比如上一首无缝接过去）→ 看界面读数
                if (not reported) and saw_silence is False and esc_sent and now - last_uia_try > 700:
                    last_uia_try = now
                    st = None
                    try:
                        if self.media is not None:
                            self.media._uia_next = 0
                            st = await self.media.read()
                            if st:
                                self.local = st
                    except Exception:
                        st = None
                    if st and st.get("is_playing") and st.get("pos_source") == "uia":
                        pos = float(st.get("position_ms") or 0)
                        if pos < 8000:
                            at = int(self.server_now() - pos)
                            if at > 0:
                                reported = True
                                await self._send({"t": "started", "at": at})
                                self.log(f"本机汽水开始出声（界面读数 {pos / 1000:.1f}s）已上报")
                                break
                # 汽水 8 秒了还没切过去 → 再补发一次 deeplink；补发后还是没动静就提示用户
                if (not reported) and now - t_fire > 8000:
                    lt = (self.local or {}).get("title") or ""
                    if lt and lt != title and title not in lt and lt not in title:
                        if not retried:
                            retried = True
                            await asyncio.to_thread(soda_mod.play_track, tid)
                            t_fire = now_ms()
                            esc_sent = False
                            self.log("汽水还没切过去 → 补发一次切歌请求")
                        else:
                            self.note = f"汽水音乐没能切到《{title}》：把汽水音乐关掉重开一次再点歌（也可能是会员歌曲放不了）"
                            self.log(self.note)
                            return
                await asyncio.sleep(0.04)
        except asyncio.CancelledError:
            raise
        if not esc_sent:
            try:
                sc1 = await asyncio.to_thread(self.media._scan) if self.media is not None else None
                win = (sc1 or {}).get("win")
                if win and win.get("hwnd"):
                    await asyncio.to_thread(soda_mod.send_escape, win["hwnd"])
            except Exception:
                pass
        if not reported:
            self.log("没检测到汽水音乐开始出声（可能窗口被挡住/没登录），下一轮再对齐")
        self.align_hold_until = max(self.align_hold_until, now_ms() + 2000)

    async def _send(self, payload: dict) -> bool:
        ws = self.ws
        if ws is None or not self.connected:
            return False
        try:
            await ws.send_json(payload)
            return True
        except Exception:
            return False

    # ------------------------------------------------------------ 对齐
    async def align_loop(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            try:
                await self.align_tick()
            except asyncio.CancelledError:
                return
            except Exception as e:
                self.note = f"对齐异常：{type(e).__name__}: {e}"

    async def set_local_playing(self, want: bool) -> bool:
        """让本机汽水音乐 播放/暂停（点击窗口里的播放/暂停按钮）；返回是否达到目标状态。"""
        if self.media is None:
            return False
        try:
            ok = await self.media.set_playing(want)
        except Exception:
            return False
        try:
            st = await self.media.read()
            if st:
                self.local = st
        except Exception:
            pass
        return bool(ok)

    async def align_tick(self) -> None:
        if not self.connected or not self.room_code:
            return
        n = self.room_now
        if not n or not n.get("track_id"):
            return
        l = self.local or {}
        # 1) 跟房间的 暂停/继续
        if n.get("paused"):
            self.drift_ms = None
            if l.get("is_playing") and self.auto_align:
                ok = await self.set_local_playing(False)
                if ok:
                    self.log("房间暂停 → 我也暂停")
            self.note = "已暂停（房间同步）"
            return
        # 房间在播：如果我这边被暂停了 → 继续
        if (not l.get("is_playing")) and l.get("soda_window") and self.auto_align and now_ms() > self.align_hold_until:
            ok = await self.set_local_playing(True)
            if ok:
                self.log("房间继续播 → 我也继续")

        if self.follow_task is not None and not self.follow_task.done():
            return
        if now_ms() < self.align_hold_until:
            return
        target = self.room_pos_now()
        my = self.local_pos_now()
        if target is None:
            return
        if not l.get("is_playing"):
            self.note = "汽水音乐这边还没在播——如果没自动打开，手动点开一次汽水音乐"
            return
        if my is None:
            return
        drift = my - target
        self.drift_ms = drift
        if abs(drift) <= self.threshold:
            self.note = "已对齐"
            return
        if not self.auto_align:
            self.note = f"偏差 {drift / 1000:+.2f}s（自动对齐已关）"
            return
        if now_ms() < self.align_cooldown_until or self.align_lock.locked():
            return
        async with self.align_lock:
            await self.do_align(drift)

    async def do_align(self, drift_ms: float) -> None:
        n = self.room_now
        if not n or n.get("paused"):
            return
        self.align_cooldown_until = now_ms() + 2500
        if drift_ms > 0:
            # 我超前了 → 暂停 drift 毫秒再继续
            if drift_ms > 6000:
                self.note = f"你超前 {drift_ms / 1000:.1f}s 太多，在汽水里点一下「下一首」再切回（或等下一首切歌）"
                self.align_cooldown_until = now_ms() + 6000
                return
            ok = await self.set_local_playing(False)
            if not ok:
                self.note = "没能暂停本机汽水音乐，请手动点一下暂停再继续"
                return
            delay = drift_ms
            await asyncio.sleep(max(0.0, delay - 130) / 1000.0)
            tgt = self.room_pos_now() or 0
            dur = float(n.get("duration_ms") or 0)
            # 房间还在播、且歌没播完 → 继续
            if n.get("paused"):
                return
            if dur and tgt >= dur - 300:
                self.note = "这首歌快播完了，等下一首"
                return
            ok2 = await self.set_local_playing(True)
            if ok2:
                self.log(f"超前 {int(drift_ms)}ms → 微暂停对齐")
                self.note = "已对齐"
                self.drift_ms = 0.0
        else:
            # 我落后了：汽水没有可拖的进度条 → 提示手动
            target = self.room_pos_now() or 0
            if abs(drift_ms) <= self.threshold * 1.6:
                self.note = "已对齐"
                self.align_cooldown_until = now_ms() + 3000
                return
            self.note = (f"你落后 {-drift_ms / 1000:.2f}s：把汽水进度条手动拖到 {fmt_time(target)} 附近，"
                         f"或者等下一首切歌就会自动对齐")
            self.align_cooldown_until = now_ms() + 5000

    async def manual_align(self) -> None:
        self.align_hold_until = 0.0
        self.align_cooldown_until = 0.0
        self.drift_ms = None

    async def calibrate(self) -> None:
        """「我校准好了」：把当前本机读数当作起点重新上报（只用于 UIA 读不到时的兜底）"""
        l = self.local
        if not l or not self.room_now:
            return
        if not l.get("is_playing"):
            return
        pos = float(l.get("position_ms") or 0)
        at = int(self.server_now() - pos)
        await self._send({"t": "started", "at": at})
        self.align_hold_until = now_ms() + 1200
        self.log(f"手动校准：我的进度 = {fmt_time(pos)}")

    # ------------------------------------------------------------ 点歌
    async def pick(self, text: str) -> tuple[bool, str]:
        import soda as soda_mod
        if not self.connected or not self.room_code:
            return False, "还没进入房间"
        text = (text or "").strip()
        if not text:
            return False, "把汽水音乐的分享链接粘贴进来"
        try:
            track = await asyncio.to_thread(soda_mod.resolve_share, text)
        except ValueError as e:
            return False, str(e)
        except Exception as e:
            return False, f"解析分享链接失败：{type(e).__name__}: {e}"
        if not track.get("title"):
            return False, "没解析出歌名，换一个链接试试"
        self.log(f"点歌：《{track['title']}》- {track.get('artist', '')}")
        ok = await self._send({"t": "pick", "track": track})
        if not ok:
            return False, "发送点歌失败（和服务器断开连接了）"
        return True, ""

    async def toggle_pause(self) -> None:
        if not self.connected or not self.room_now:
            return
        if self.room_now.get("paused"):
            await self._send({"t": "resume"})
        else:
            await self._send({"t": "pause"})

    # ------------------------------------------------------------ 进/退房
    async def join(self, room: str, name: str | None = None) -> tuple[bool, str]:
        room = (room or "").strip().upper()
        if not ROOM_RE.match(room):
            return False, "房间码是 4-12 位字母或数字"
        if name and name.strip():
            self.name = name.strip()[:16]
        await self.leave()
        self.room_code = room
        self.ws_task = asyncio.create_task(self.ws_loop())
        self.cfg["name"] = self.name
        save_config(self.cfg)
        return True, ""

    async def leave(self) -> None:
        if self.ws_task is not None:
            self.ws_task.cancel()
            try:
                await self.ws_task
            except (asyncio.CancelledError, Exception):
                pass
            self.ws_task = None
        self.room_code = None
        self.connected = False
        self.ws = None
        self.members = []
        self.room_now = None
        self.applied_track = ""
        self.drift_ms = None

    # ------------------------------------------------------------ 状态快照
    def snapshot(self) -> dict:
        n = self.room_now
        l = self.local
        now_out = None
        if n:
            now_out = dict(n)
            now_out["pos_ms"] = self.room_pos_now()
            mine = l or {}
            now_out["my_playing"] = bool(mine.get("is_playing"))
        return {
            "version": "2.0.0",
            "me": {"cid": self.cid, "name": self.name},
            "conn": {
                "connected": self.connected,
                "server": self.server,
                "rtt_ms": self.rtt_ms,
                "err": self.conn_err,
            },
            "room": {
                "code": self.room_code,
                "members": [
                    {
                        "cid": m.get("cid"), "name": m.get("name"),
                        "me": m.get("cid") == self.cid,
                        "state": m.get("state"),
                    }
                    for m in self.members
                ],
            },
            "now": now_out,
            "local": dict(l) if l else None,
            "local_pos_ms": self.local_pos_now(),
            "drift_ms": self.drift_ms,
            "threshold_ms": self.threshold,
            "auto_align": self.auto_align,
            "note": self.note,
            "log": self.action_log[-5:],
            "soda_ok": bool(l is not None and (l.get("soda_window") or l.get("is_playing"))),
            "settings": {
                "name": self.name, "server": self.server,
                "auto_align": self.auto_align, "threshold_ms": self.threshold,
            },
            "local_server": {
                "running": self.local_server_running,
                "port": self.local_server_port,
                "urls": self.local_urls,
                "err": self.local_server_err,
            },
            "t": int(now_ms()),
        }

    # ------------------------------------------------------------ HTTP
    def make_web_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/", self.h_index)
        app.router.add_get("/style.css", self.h_static("style.css", "text/css"))
        app.router.add_get("/app.js", self.h_static("app.js", "application/javascript"))
        app.router.add_get("/api/state", self.h_state)
        app.router.add_post("/api/join", self.h_join)
        app.router.add_post("/api/leave", self.h_leave)
        app.router.add_post("/api/pick", self.h_pick)
        app.router.add_post("/api/toggle_pause", self.h_toggle_pause)
        app.router.add_post("/api/align", self.h_align)
        app.router.add_post("/api/calibrate", self.h_calibrate)
        app.router.add_post("/api/settings", self.h_settings)
        app.router.add_post("/api/new_code", self.h_new_code)
        return app

    def h_static(self, filename: str, ctype: str):
        async def handler(request: web.Request) -> web.Response:
            p = WEB_DIR / filename
            if not p.exists():
                return web.Response(status=404, text="missing " + filename)
            return web.Response(body=p.read_bytes(), content_type=ctype, charset="utf-8",
                                headers={"Cache-Control": "no-store"})
        return handler

    async def h_index(self, request: web.Request) -> web.Response:
        p = WEB_DIR / "index.html"
        if not p.exists():
            return web.Response(status=500, text="找不到 web/index.html")
        return web.Response(body=p.read_bytes(), content_type="text", charset="utf-8",
                            headers={"Cache-Control": "no-store"})

    async def h_state(self, request: web.Request) -> web.Response:
        return web.json_response(self.snapshot())

    async def _json_body(self, request: web.Request) -> dict:
        try:
            return await request.json()
        except Exception:
            return {}

    async def h_join(self, request: web.Request) -> web.Response:
        b = await self._json_body(request)
        room = b.get("room") or ""
        if b.get("new"):
            room = new_room_code()
        ok, msg = await self.join(room, b.get("name"))
        if not ok:
            return web.json_response({"ok": False, "msg": msg}, status=400)
        return web.json_response({"ok": True, "room": self.room_code})

    async def h_leave(self, request: web.Request) -> web.Response:
        await self.leave()
        return web.json_response({"ok": True})

    async def h_pick(self, request: web.Request) -> web.Response:
        b = await self._json_body(request)
        ok, msg = await self.pick(b.get("text") or "")
        if not ok:
            return web.json_response({"ok": False, "msg": msg}, status=200)
        return web.json_response({"ok": True})

    async def h_toggle_pause(self, request: web.Request) -> web.Response:
        await self.toggle_pause()
        return web.json_response({"ok": True})

    async def h_align(self, request: web.Request) -> web.Response:
        asyncio.create_task(self.manual_align())
        return web.json_response({"ok": True})

    async def h_calibrate(self, request: web.Request) -> web.Response:
        asyncio.create_task(self.calibrate())
        return web.json_response({"ok": True})

    async def h_settings(self, request: web.Request) -> web.Response:
        b = await self._json_body(request)
        if "auto_align" in b:
            self.auto_align = bool(b["auto_align"])
            self.cfg["auto_align"] = self.auto_align
        if "threshold_ms" in b:
            try:
                self.threshold = max(80, min(3000, int(b["threshold_ms"])))
                self.cfg["threshold_ms"] = self.threshold
            except Exception:
                pass
        if b.get("name"):
            self.name = str(b["name"]).strip()[:16] or self.name
            self.cfg["name"] = self.name
        if b.get("server"):
            srv = str(b["server"]).strip()
            if srv != self.server:
                self.server = srv
                self.cfg["server"] = srv
                if self.room_code:
                    await self.join(self.room_code)
        save_config(self.cfg)
        return web.json_response({"ok": True})

    async def h_new_code(self, request: web.Request) -> web.Response:
        return web.json_response({"code": new_room_code()})


# ---------------------------------------------------------------- 入口
async def amain(args: argparse.Namespace) -> None:
    app_state = App(args)
    if getattr(args, "local_server", True):
        await app_state.start_local_server(getattr(args, "sync_port", 8790))
    runner = web.AppRunner(app_state.make_web_app())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", args.port)
    await site.start()

    url = f"http://127.0.0.1:{args.port}"
    safe_print(f"同频听 已启动 → {url}")
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    poll_task = asyncio.create_task(app_state.poll_local())
    align_task = asyncio.create_task(app_state.align_loop())
    if args.room:
        await app_state.join(args.room, args.name)

    stop_evt = getattr(args, "stop_event", None)
    try:
        if stop_evt is not None:
            await stop_evt.wait()
        else:
            await asyncio.Event().wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        poll_task.cancel()
        align_task.cancel()
        await app_state.leave()
        await runner.cleanup()
        if app_state._sync_runner is not None:
            try:
                await app_state._sync_runner.cleanup()
            except Exception:
                pass


def main() -> None:
    ap = argparse.ArgumentParser(description="同频听 · 一起听（v2）")
    ap.add_argument("--port", type=int, default=8765, help="本地网页界面端口（默认 8765）")
    ap.add_argument("--server", default=None, help="同步服务器地址")
    ap.add_argument("--room", default=None, help="启动后直接进这个房间")
    ap.add_argument("--name", default=None, help="你的昵称")
    ap.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    ap.add_argument("--sync-port", type=int, default=8790, help="内置同步服务器端口（默认 8790）")
    ap.add_argument("--no-local-server", dest="local_server", action="store_false",
                    help="不启动内置同步服务器")
    ap.add_argument("--no-tray", action="store_true", help="不显示托盘图标")
    args = ap.parse_args()

    global _QUIET
    _QUIET = bool(getattr(sys, "frozen", False)) or args.no_browser
    _fix_stdio()

    url = f"http://127.0.0.1:{args.port}"
    if _instance_alive(args.port):
        try:
            webbrowser.open(url)
        except Exception:
            pass
        return

    if getattr(sys, "frozen", False) and not args.no_tray:
        run_desktop(args)
        return

    try:
        asyncio.run(amain(args))
    except KeyboardInterrupt:
        safe_print("\n已退出")


_QUIET = False


def _fix_stdio() -> None:
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            try:
                setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
            except Exception:
                pass


def safe_print(*a) -> None:
    if _QUIET:
        return
    try:
        print(*a)
    except Exception:
        pass


def _instance_alive(port: int) -> bool:
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1.2) as r:
            if r.status != 200:
                return False
            data = json.loads(r.read().decode("utf-8", "ignore") or "{}")
            return "settings" in data and "room" in data
    except Exception:
        return False


def _tray_image():
    try:
        from PIL import Image
        ico = RES_DIR / "icon.ico"
        if ico.exists():
            return Image.open(ico).convert("RGBA")
    except Exception:
        pass
    try:
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(228, 87, 46, 255))
        d.ellipse((22, 14, 42, 34), fill=(255, 255, 255, 255))
        d.rectangle((30, 30, 34, 50), fill=(255, 255, 255, 255))
        return img
    except Exception:
        return None


def run_desktop(args: argparse.Namespace) -> None:
    """桌面版：后台线程跑服务，主线程跑托盘图标"""
    import threading
    port = args.port
    url = f"http://127.0.0.1:{port}"
    loop = asyncio.new_event_loop()
    stop_evt = asyncio.Event()
    args.stop_event = stop_evt

    def _runner():
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(amain(args))
        except Exception:
            pass

    th = threading.Thread(target=_runner, name="tongpin-core", daemon=True)
    th.start()

    for _ in range(30):
        if _instance_alive(port):
            break
        time.sleep(0.2)
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    try:
        import pystray
        img = _tray_image()

        def _open(icon=None, item=None):
            webbrowser.open(url)

        def _quit(icon=None, item=None):
            try:
                loop.call_soon_threadsafe(stop_evt.set)
            except Exception:
                pass
            try:
                icon.stop()
            except Exception:
                pass

        menu = pystray.Menu(
            pystray.MenuItem("打开同频听界面", _open, default=True),
            pystray.MenuItem("退出同频听", _quit),
        )
        icon = pystray.Icon("tongpin", img, "同频听 · 一起听", menu)
        icon.run()
    except Exception:
        try:
            th.join()
        except KeyboardInterrupt:
            pass
    try:
        th.join(timeout=1.5)
    except Exception:
        pass


if __name__ == "__main__":
    main()