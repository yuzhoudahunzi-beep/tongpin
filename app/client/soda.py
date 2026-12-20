# -*- coding: utf-8 -*-
"""汽水音乐（SodaMusic）· 一起听专用模块

两件事：
  1. 解析汽水音乐分享链接/分享文案 → track_id + 歌名 + 歌手 + 时长
     分享短链（https://qishui.douyin.com/s/xxxx/）302 跳转后带 track_id；
     分享页 https://music.douyin.com/qishui/share/track?track_id=xxx 的 HTML 里带
     "artists":[...],"duration":<ms>,"name":"<歌名>"，不需要登录。
  2. 让本机汽水音乐直接播某一首：
     汽水注册了 luna:// 协议（HKCU\\Software\\Classes\\luna），
     luna://luna.com/playing?track_id=<id>&media_type=track 会切到这首歌并从头播。
     （查看自 D:\\Soda Music\\3.9.0\\resources\\app.asar 里 deeplink 路由代码）

另外提供 SodaReader：不用 SMTC，用「进程 + 音频会话 + UI Automation 时间文本」读本机汽水音乐的
当前进度（汽水窗口里有 "00:29 / 04:05" 这样的 Text 节点）。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
import urllib.request

IS_WIN = sys.platform == "win32"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
SHARE_PAGE = "https://music.douyin.com/qishui/share/track?track_id={tid}"
DEEPLINK = "luna://luna.com/playing?track_id={tid}&media_type=track"

_URL_RE = re.compile(r"https?://[^\s<>\"'，。；、）】\)]+")
_TID_RE = re.compile(r"[?&]track_id=(\d{6,})")
_BARE_SHORT_RE = re.compile(r"(?:qishui\.douyin\.com/s/|v\.douyin\.com/)[A-Za-z0-9]+")
_TRACK_RE = re.compile(r'"artists":\[(.*?)\],"duration":(\d+),"name":"((?:[^"\\]|\\.)*)"')
_NAME_RE = re.compile(r'"name":"((?:[^"\\]|\\.)*)"')
_OG_TITLE_RE = re.compile(r'property="og:title" content="([^"]*)"')


def _unescape(s: str) -> str:
    try:
        return json.loads('"' + s.replace('"', '\\"') + '"')
    except Exception:
        try:
            return json.loads('"' + s + '"')
        except Exception:
            return s


def _get(url: str, timeout: float = 12.0) -> tuple[str, str]:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        try:
            html = raw.decode("utf-8")
        except Exception:
            html = raw.decode("utf-8", "ignore")
        return r.geturl() or url, html


def extract_track_id(text: str) -> str:
    """从分享文案/链接里拿 track_id。拿不到返回空串。"""
    t = (text or "").strip()
    if not t:
        return ""
    m = _TID_RE.search(t)
    if m:
        return m.group(1)
    # 各种短链：qishui.douyin.com/s/xxxx  /  v.douyin.com/xxxx
    cand = None
    m = _URL_RE.search(t)
    if m and ("douyin.com" in m.group(0) or "qishui" in m.group(0)):
        cand = m.group(0)
    if cand is None:
        m = _BARE_SHORT_RE.search(t)
        if m:
            cand = "https://" + m.group(0)
    if not cand:
        return ""
    try:
        final, _ = _get(cand, timeout=10.0)
        m = _TID_RE.search(final)
        if m:
            return m.group(1)
    except Exception:
        pass
    return ""


def resolve_share(text: str) -> dict:
    """分享文案 → {track_id, title, artist, duration_ms}。失败抛 ValueError。"""
    tid = extract_track_id(text)
    if not tid:
        raise ValueError("没在文本里找到汽水音乐分享链接（在汽水音乐里：歌曲右侧 ⋯ → 分享 → 复制链接）")
    title, artist, dur = "", "", 0
    html = ""
    try:
        _, html = _get(SHARE_PAGE.format(tid=tid), timeout=12.0)
    except Exception:
        html = ""
    m = _TRACK_RE.search(html)
    if m:
        blob, dur_s, name_s = m.group(1), m.group(2), m.group(3)
        title = _unescape(name_s)
        dur = int(dur_s or 0)
        nm = _NAME_RE.search(blob)
        if nm:
            artist = _unescape(nm.group(1))
    if not title:
        m = _OG_TITLE_RE.search(html)
        if m:
            t = _unescape(m.group(1))
            t = re.sub(r"@汽水音乐\s*$", "", t).strip().strip("《》")
            title = t
    if not title:
        title = f"汽水音乐 {tid[-6:]}"
    return {"track_id": tid, "title": title.strip(), "artist": artist.strip(), "duration_ms": int(dur or 0)}


def play_track(track_id: str) -> tuple[bool, str]:
    """用 luna:// deep link 让本机汽水音乐切到这首歌并从头播。"""
    if not IS_WIN:
        return False, "只有 Windows 支持控制汽水音乐"
    url = DEEPLINK.format(tid=str(track_id).strip())
    try:
        os.startfile(url)  # noqa: S606  (ShellExecute)
        return True, ""
    except Exception as e1:
        try:
            import subprocess
            subprocess.Popen(["cmd", "/c", "start", "", url], shell=False,
                             creationflags=0x08000000)
            return True, ""
        except Exception:
            return False, f"拉起汽水音乐失败：{type(e1).__name__}: {e1}（确认已安装汽水音乐）"


# ---------------------------------------------------------------- 读取本机汽水状态
_TIME_PAIR_RE = re.compile(r"^\s*(\d{1,3}):(\d{2})\s*/\s*(\d{1,3}):(\d{2})\s*$")
_TIME_ONE_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?$")


def _t2ms(mm: str, ss: str) -> int:
    return (int(mm) * 60 + int(ss)) * 1000


# 临时过渡用的一首歌（当要切的就是本机正在放的那首时，先用它把汽水「顶」走，再切回目标歌）
DUMMY_TRACK_ID = "7701299646333765675"      # 罗定八景


def send_escape(hwnd: int) -> bool:
    """给汽水窗口发一个 ESC：deeplink 会打开「歌曲详情页」（没有底部进度条），ESC 退回主界面。"""
    if not IS_WIN:
        return False
    import ctypes
    try:
        u32 = ctypes.windll.user32
        u32.PostMessageW(hwnd, 0x0100, 0x1B, 0)
        u32.PostMessageW(hwnd, 0x0101, 0x1B, 0)
        return True
    except Exception:
        return False


class SodaReader:
    """不用 SMTC：进程名 + 音频会话判在播，UIA 读 "00:29 / 04:05" 时间文本。"""

    kind = "win"
    platform = "汽水音乐"
    platform_key = "qishui"

    def __init__(self):
        self.available = IS_WIN
        self.err: str | None = None
        self.detail = ""
        self.active = None
        self.caps = {"play": True, "pause": True, "seek": False}

        self._pos = 0.0
        self._ts = 0.0
        self._playing = False
        self._dur = 0
        self._uia_pos: int | None = None
        self._uia_dur = 0
        self._uia_t = 0.0
        self._uia_title = ""
        self._uia_artist = ""
        self._uia_next = 0.0
        self._uia_fail = 0
        self._uia_miss = 0
        self._uia_disabled = False
        self._last_uia = None
        self._peak_on_t = 0.0

    # -------- 找窗口 / 音频（线程里跑，避免卡事件循环）
    def _soda_windows(self) -> list[dict]:
        """汽水音乐的所有顶层窗口（含隐藏到托盘的）。优先 Chrome_WidgetWin_1 主窗口。"""
        if not IS_WIN:
            return []
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        out: list[dict] = []
        try:
            import psutil
            pids = set()
            for p in psutil.process_iter(["pid", "name"]):
                try:
                    if (p.info["name"] or "").lower() == "sodamusic.exe":
                        pids.add(int(p.info["pid"]))
                except Exception:
                    pass
        except Exception:
            pids = set()

        def _cb(h, l):
            try:
                pid = wintypes.DWORD(0)
                u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if pids and pid.value not in pids:
                    return True
                cls = ctypes.create_unicode_buffer(128)
                u32.GetClassNameW(h, cls, 128)
                if cls.value != "Chrome_WidgetWin_1":
                    return True
                r = wintypes.RECT()
                u32.GetWindowRect(h, ctypes.byref(r))
                out.append({
                    "hwnd": int(h), "pid": int(pid.value),
                    "visible": bool(u32.IsWindowVisible(h)),
                    "area": max(0, r.right - r.left) * max(0, r.bottom - r.top),
                    "rect": (r.left, r.top, r.right, r.bottom),
                })
            except Exception:
                pass
            return True

        try:
            u32.EnumWindows(WNDENUMPROC(_cb), 0)
        except Exception:
            pass
        return out

    def _scan(self) -> dict:
        wins = self._soda_windows()
        # 优先：可见的窗口中面积最大的；没有可见的就取任意主窗口
        vis = [w for w in wins if w.get("visible")]
        win = max(vis, key=lambda w: w.get("area", 0)) if vis else (max(wins, key=lambda w: w.get("area", 0)) if wins else None)
        states = {}
        try:
            import winmedia as wm
            states = wm.audio_states()
        except Exception:
            pass
        playing = False
        for pid, st in (states or {}).items():
            if pid and st == 1:
                try:
                    import winmedia as wm
                    if wm.process_name(pid).lower() == "sodamusic.exe":
                        playing = True
                        break
                except Exception:
                    pass
        # 汽水暂停后音频会话仍然 ACTIVE，光看会话状态分不出「在播/暂停」→ 用音频峰值（静音=暂停）
        peak = None
        try:
            from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
            m = 0.0; found = False
            for s in AudioUtilities.GetAllSessions():
                try:
                    if s.Process and s.Process.name().lower() == "sodamusic.exe":
                        found = True
                        v = s._ctl.QueryInterface(IAudioMeterInformation).GetPeakValue()
                        m = max(m, float(v))
                except Exception:
                    pass
            if found:
                peak = m
        except Exception:
            peak = None
        if peak is not None:
            playing = peak > 0.00025      # 以音频峰值为准（会话状态在暂停时仍是 ACTIVE，不可靠）
        return {"win": win, "playing": playing, "peak": peak, "n_soda_win": len(wins)}

    # -------- UIA 读时间文本 + 歌名歌手
    @staticmethod
    def _uia_probe(hwnd: int) -> dict:
        res = {"pos_ms": None, "dur_ms": 0, "title": "", "artist": "", "err": "", "nodes": 0, "time_rect": None}
        try:
            import uiautomation as auto
        except Exception as e:
            res["err"] = f"没装 uiautomation: {e}"
            return res
        try:
            root = auto.ControlFromHandle(hwnd)
            if root is None:
                res["err"] = "ControlFromHandle 返回空"
                return res
            items: list[tuple] = []
            stack = [(root, 0)]
            n = 0
            while stack and n < 700:
                c, d = stack.pop()
                n += 1
                try:
                    ct = c.ControlTypeName
                except Exception:
                    ct = ""
                try:
                    nm = (c.Name or "").strip()
                except Exception:
                    nm = ""
                if nm:
                    try:
                        r = c.BoundingRectangle
                        rect = (int(r.left), int(r.top), int(r.right), int(r.bottom))
                    except Exception:
                        rect = (0, 0, 0, 0)
                    items.append((ct, nm, rect))
                if d < 16:
                    try:
                        stack.extend((ch, d + 1) for ch in c.GetChildren())
                    except Exception:
                        pass
            res["nodes"] = n
            # 1) 时间文本：优先 "00:29 / 04:05"
            for ct, nm, rect in items:
                if rect[2] <= rect[0]:
                    continue
                if ct and ct != "TextControl":
                    continue      # 排除「8 00:00 / 00:00 极高 音效」这类分组文本
                m = _TIME_PAIR_RE.match(nm)
                if m:
                    res["pos_ms"] = _t2ms(m.group(1), m.group(2))
                    res["dur_ms"] = _t2ms(m.group(3), m.group(4))
                    res["time_rect"] = rect
                    break
            # 2) 歌名 / 歌手：播放条左侧「关注」按钮为锚点
            #    歌名 = 关注正上方的 Text；歌手 = 关注左侧同高的 Hyperlink
            anchors = [it for it in items if it[0] == "TextControl" and it[1] in ("关注", "已关注") and it[2][2] > it[2][0]]
            if anchors:
                a = max(anchors, key=lambda it: it[2][1])   # 最靠下的那个
                al, at, ar, ab = a[2]
                acy = (at + ab) / 2
                best_artist = ""
                for ct, nm, rect in items:
                    if ct != "HyperlinkControl" or rect[2] <= rect[0]:
                        continue
                    cy = (rect[1] + rect[3]) / 2
                    if abs(cy - acy) <= 14 and rect[2] <= al + 6 and len(nm) <= 30:
                        if not best_artist or rect[0] < 0:
                            best_artist = nm
                best_title = ""
                best_bottom = -1
                for ct, nm, rect in items:
                    if ct != "TextControl" or rect[2] <= rect[0] or nm in ("关注", "已关注"):
                        continue
                    if rect[3] <= at + 2 and rect[3] >= at - 48 and abs(rect[0] - al) <= 130 and 0 < len(nm) <= 60:
                        if not _TIME_ONE_RE.match(nm) and rect[3] > best_bottom:
                            best_bottom = rect[3]
                            best_title = nm
                res["title"] = best_title
                res["artist"] = best_artist
        except Exception as e:
            res["err"] = f"{type(e).__name__}: {e}"
        return res

    def _uia_tick(self, hwnd: int, force: bool = False) -> None:
        now = time.time() * 1000
        if not force and now < self._uia_next:
            return
        self._uia_next = now + (2500 if self._uia_miss < 3 else 6000)
        st = self._uia_probe(hwnd)
        self._last_uia = st
        if st.get("err"):
            self._uia_fail += 1
            if self._uia_fail >= 3:
                self._uia_disabled = False   # UIA 时好时坏：不永久停用，只是拉长间隔
                self._uia_fail = 0
            return
        if st.get("pos_ms") is not None:
            p = int(st["pos_ms"]); d = int(st.get("dur_ms") or 0)
            if d and p > d + 5000:   # 兼容 mm:ss 跨小时的怪文本
                p = 0
            if self._uia_pos is not None and p < self._uia_pos - 1500 and d == self._uia_dur:
                # 进度回跳但总时长没变：可能单曲循环 / 被拖回去了 → 接受读数
                pass
            self._uia_pos = p
            self._uia_dur = d
            self._uia_t = now
            self._uia_miss = 0
        else:
            self._uia_miss += 1
        if st.get("title"):
            self._uia_title = st["title"]
            self._uia_artist = st.get("artist") or ""

    async def read(self) -> dict | None:
        if not self.available:
            self.detail = "只有 Windows 能用"
            return None
        try:
            sc = await asyncio.to_thread(self._scan)
        except Exception as e:
            self.detail = f"扫描失败: {e}"
            return None
        win = sc.get("win")
        now = time.time() * 1000
        # 在播判定：优先看音频峰值（暂停时峰值为 0），拿不到峰值再退回音频会话状态
        peak = sc.get("peak")
        if peak is not None:
            if peak > 0.0004:
                self._peak_on_t = now
            playing = (now - self._peak_on_t) < 1300
        else:
            playing = bool(sc.get("playing"))
        if win is not None and not self._uia_disabled and win.get("visible"):
            # UIA 遍历有点重，放线程里跑（窗口缩到托盘/隐藏时 Chromium 会关掉无障碍树，就不白费力气）
            try:
                await asyncio.to_thread(self._uia_tick, win["hwnd"])
            except Exception:
                pass

        # 自建时钟
        if self._ts <= 0:
            self._ts = now
        if playing and self._playing:
            self._pos += now - self._ts
        self._ts = now
        if playing and not self._playing:
            # 刚恢复播放：若 UIA 有读数以它为准
            if self._uia_pos is not None and (now - self._uia_t) < 4000:
                self._pos = float(self._uia_pos)
        self._playing = playing

        pos_src = "clock"
        if self._uia_pos is not None and (now - self._uia_t) < 3500:
            if playing:
                self._pos = float(self._uia_pos) + max(0.0, now - self._uia_t)
            else:
                self._pos = float(self._uia_pos)
            pos_src = "uia"
        dur = int(self._uia_dur or 0)
        pos = max(0.0, self._pos)
        if dur:
            pos = min(pos, float(dur))
        if not playing and win is None:
            self.detail = "没发现汽水音乐在运行"
        else:
            self.detail = ""
        out = {
            "platform_key": "qishui",
            "platform": "汽水音乐",
            "app_id": "SodaMusic.exe",
            "title": self._uia_title,
            "artist": self._uia_artist,
            "album": "",
            "duration_ms": dur,
            "position_ms": int(pos),
            "ts_ms": int(now),
            "status": "playing" if playing else "paused",
            "is_playing": playing,
            "pos_source": pos_src,
            "win_title": "",
            "soda_window": bool(win and win.get("visible")),
            "win_hidden": bool(win and not win.get("visible")),
            "uia_ok": bool(self._uia_pos is not None and (now - self._uia_t) < 3500),
            "uia_nodes": (self._last_uia or {}).get("nodes", 0),
        }
        return out

    def local_pos_now(self, state: dict | None) -> float | None:
        if not state:
            return None
        p = float(state.get("position_ms") or 0)
        if state.get("is_playing"):
            p += max(0.0, time.time() * 1000 - float(state.get("ts_ms") or 0))
        return max(0.0, p)

    # ---------------------------------------------------------------- 播放/暂停控制
    # 这台机器上媒体键（VK_MEDIA_PLAY_PAUSE）对汽水音乐没反应、UIA 里也没有按钮节点，
    # 但汽水窗口可以被 PostMessage 鼠标点击：播放/暂停按钮就在「底部居中、和时间文本同高」，
    # 即 client x = 窗口宽/2，client y = 时间文本「00:29 / 04:05」的垂直中线。
    def _click_play(self, hwnd: int) -> bool:
        if not IS_WIN:
            return False
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        st = None
        for _ in range(2):
            st = self._last_uia if (self._last_uia and self._last_uia.get("time_rect")) else self._uia_probe(hwnd)
            if st and st.get("time_rect"):
                break
        tr = (st or {}).get("time_rect")
        wr = wintypes.RECT()
        if not u32.GetWindowRect(hwnd, ctypes.byref(wr)):
            return False
        ww = wr.right - wr.left
        wh = wr.bottom - wr.top
        cx = ww // 2
        if tr:
            cy = int((tr[1] + tr[3]) // 2 - wr.top)
        else:
            # 无障碍树读不到（窗口在托盘里/被挂起）：按窗口底部布局估：播放键在「底部居中，距底 54px(100%缩放)」
            dpi = 96
            try:
                dpi = int(u32.GetDpiForWindow(hwnd)) or 96
            except Exception:
                pass
            cy = wh - int(round(54 * dpi / 96.0))
        if not (0 < cx < ww and 0 < cy < wh):
            return False
        lp = ((cy & 0xFFFF) << 16) | (cx & 0xFFFF)
        u32.PostMessageW(hwnd, 0x0200, 0, lp)      # WM_MOUSEMOVE
        u32.PostMessageW(hwnd, 0x0201, 1, lp)      # WM_LBUTTONDOWN
        time.sleep(0.06)
        u32.PostMessageW(hwnd, 0x0202, 0, lp)      # WM_LBUTTONUP
        return True

    @staticmethod
    def _curr_playing(sc: dict) -> bool:
        pk = sc.get("peak")
        if pk is not None:
            return pk > 0.0003        # 暂停时峰值恒为 0；极安静的前奏也能有 0.0004+
        return bool(sc.get("playing"))

    async def set_playing(self, want: bool) -> bool:
        """让本机汽水音乐 播放/暂停。返回是否成功切到目标状态。"""
        if not self.available:
            return False
        try:
            for _ in range(2):
                sc = await asyncio.to_thread(self._scan)
                if self._curr_playing(sc) == bool(want):
                    self._playing = bool(want)
                    return True
                win = sc.get("win")
                if not win:
                    return False
                ok = await asyncio.to_thread(self._click_play, win["hwnd"])
                if not ok:
                    return False
                # 等它真的切过去（峰值从有→0 或从 0→有），最多 2 秒
                t0 = time.time()
                while time.time() - t0 < 2.0:
                    await asyncio.sleep(0.12)
                    sc2 = await asyncio.to_thread(self._scan)
                    if self._curr_playing(sc2) == bool(want):
                        self._playing = bool(want)
                        return True
            return False
        except Exception:
            return False


# ---------------------------------------------------------------- 诊断
def probe() -> None:
    if not IS_WIN:
        print("× 不是 Windows")
        return
    import winmedia as wm
    print("== 汽水音乐窗口 ==")
    for w in wm.list_windows():
        proc = wm.process_name(w["pid"])
        if proc.lower() == "sodamusic.exe":
            print("  ", {k: w[k] for k in ("pid", "title", "hwnd", "area")}, proc)
    print("== 音频会话（汽水） ==")
    st = wm.audio_states()
    for pid, s in st.items():
        try:
            if wm.process_name(pid).lower() == "sodamusic.exe":
                print("  ", pid, "正在出声" if s == 1 else "没出声")
        except Exception:
            pass
    r = SodaReader()
    print("scan:", r._scan())
    w = r._scan().get("win")
    if w:
        t0 = time.time()
        print("uia:", asyncio.run(asyncio.to_thread(r._uia_probe, w["hwnd"])))
        print("uia 耗时 %.2fs" % (time.time() - t0))


if __name__ == "__main__":
    probe()