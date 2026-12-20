# -*- coding: utf-8 -*-
"""Windows 备用媒体识别（不用 SMTC）

四层拼出来：
  1. 平台：枚举可见窗口 → 窗口所属进程名（cloudmusic.exe / QQMusic.exe / SodaMusic.exe / kugou…）
  2. 歌名/歌手：窗口标题（播放器一般写成「歌名 - 歌手 - 平台名」）
  3. 在播/暂停：Core Audio 音频会话状态（这个进程正在出声 = 在播）
  4. 进度：优先从播放器窗口的 UI Automation 里读时间文本 / 进度条（uiautomation，可选）；
           读不到就用「自建时钟」——盯住歌名变化和播放/暂停切换，从 0 自己数
  5. 控制：媒体键（播放/暂停）做暂停/继续；进度条若能从 UIA 拿到就尝试拖，否则靠「我校准好了」

依赖（都可选，缺了自动退化）：
    pycaw + psutil   → 音频会话状态（播放/暂停判定）
    uiautomation     → 窗口里的时间文本 / 进度条
"""
from __future__ import annotations

import asyncio
import re
import sys
import time

from smtc import PLATFORM_NAMES, detect_platform

IS_WIN = sys.platform == "win32"

# ---------------------------------------------------------------- Windows API
if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def list_windows() -> list[dict]:
        """所有可见、带标题的顶层窗口：{hwnd, pid, title, area}"""
        out: list[dict] = []

        def _cb(hwnd, lparam):
            try:
                if not _user32.IsWindowVisible(hwnd):
                    return True
                n = _user32.GetWindowTextLengthW(hwnd)
                if n <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(n + 1)
                _user32.GetWindowTextW(hwnd, buf, n + 1)
                title = buf.value.strip()
                if not title:
                    return True
                pid = wintypes.DWORD(0)
                _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                r = wintypes.RECT()
                _user32.GetWindowRect(hwnd, ctypes.byref(r))
                out.append({
                    "hwnd": int(hwnd), "pid": int(pid.value), "title": title,
                    "area": max(0, r.right - r.left) * max(0, r.bottom - r.top),
                })
            except Exception:
                pass
            return True

        try:
            _user32.EnumWindows(_WNDENUMPROC(_cb), 0)
        except Exception:
            pass
        return out

    def process_name(pid: int) -> str:
        try:
            import psutil
            return psutil.Process(pid).name()
        except Exception:
            pass
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return ""
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            ok = _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
            _kernel32.CloseHandle(h)
            if ok:
                return buf.value.rsplit("\\", 1)[-1]
        except Exception:
            pass
        return ""

    def audio_states() -> dict[int, int]:
        """pid -> 1 正在出声 / 0 没出声。拿不到 pycaw 就返回 {}。"""
        try:
            from pycaw.pycaw import AudioUtilities
        except Exception:
            return {}
        out: dict[int, int] = {}
        try:
            for s in AudioUtilities.GetAllSessions():
                try:
                    pid = int(s.ProcessId)
                    st = int(getattr(s, "State", 0))
                except Exception:
                    continue
                if st == 1:
                    out[pid] = 1
                elif pid not in out:
                    out[pid] = 0
        except Exception:
            pass
        return out

    VK_MEDIA_PLAY_PAUSE = 0xB3

    def send_play_pause_key() -> None:
        _user32.keybd_event(VK_MEDIA_PLAY_PAUSE, 0, 0, 0)
        time.sleep(0.03)
        _user32.keybd_event(VK_MEDIA_PLAY_PAUSE, 0, 2, 0)

else:  # 非 Windows：给空实现，模块能正常 import

    def list_windows() -> list[dict]:
        return []

    def process_name(pid: int) -> str:
        return ""

    def audio_states() -> dict[int, int]:
        return {}

    def send_play_pause_key() -> None:
        pass


# ---------------------------------------------------------------- 标题解析
_PLAT_SUFFIXES = ("网易云音乐", "qq音乐", "汽水音乐", "酷狗音乐", "酷狗", "cloudmusic", "qqmusic", "sodamusic")
_SPLIT_RE = re.compile(r"\s*[-—–|]\s*|\s*——\s*")


def parse_title(title: str, key: str = "") -> tuple[str, str]:
    """'晴天 - 周杰伦 - 网易云音乐' -> ('晴天', '周杰伦')"""
    t = (title or "").strip()
    changed = True
    while changed and t:
        changed = False
        low = t.lower()
        for suf in _PLAT_SUFFIXES:
            s = suf.lower()
            if low.endswith(s):
                t = t[: len(t) - len(s)].strip(" -—–|·")
                changed = True
                break
    if not t:
        return "", ""
    # 纯平台名（首页标题）→ 没歌
    if t.lower() in {p.lower() for p in PLAT_NAMES_SET}:
        return "", ""
    parts = [p.strip() for p in _SPLIT_RE.split(t) if p.strip()]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " / ".join(parts[1:])


PLAT_NAMES_SET = set(PLATFORM_NAMES.values())


def _norm(s: str | None) -> str:
    return "".join((s or "").lower().split())


def _t2ms(txt: str) -> int | None:
    """'01:23' / '1:02:03' -> ms"""
    try:
        parts = [int(x) for x in txt.split(":")]
    except Exception:
        return None
    if len(parts) == 2:
        return (parts[0] * 60 + parts[1]) * 1000
    if len(parts) == 3:
        return (parts[0] * 3600 + parts[1] * 60 + parts[2]) * 1000
    return None


_TIME_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?$")


# ---------------------------------------------------------------- UIA 读取
def uia_probe(hwnd: int, max_nodes: int = 300, max_depth: int = 7) -> dict:
    """在窗口的 UIA 树里找时间文本与 Slider。返回 {'times': [...], 'sliders': [...]}"""
    res = {"times": [], "sliders": [], "err": ""}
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
        stack = [(root, 0)]
        n = 0
        while stack and n < max_nodes:
            c, d = stack.pop()
            n += 1
            try:
                ct = c.ControlTypeName
            except Exception:
                ct = ""
            if ct == "TextControl":
                try:
                    nm = (c.Name or "").strip()
                except Exception:
                    nm = ""
                if _TIME_RE.match(nm):
                    res["times"].append(nm)
            elif ct == "SliderControl":
                try:
                    p = c.GetRangeValuePattern()
                    if p is not None:
                        res["sliders"].append({
                            "value": float(p.Value), "max": float(p.Maximum), "min": float(p.Minimum),
                        })
                except Exception:
                    pass
            if d < max_depth:
                try:
                    stack.extend((ch, d + 1) for ch in c.GetChildren())
                except Exception:
                    pass
    except Exception as e:
        res["err"] = f"UIA 遍历异常: {type(e).__name__}: {e}"
    return res


# ---------------------------------------------------------------- 主类
class WinMedia:
    kind = "win"

    def __init__(self, extra_aliases: dict | None = None, use_uia: bool = True):
        self.extra = extra_aliases or {}
        self.err: str | None = None
        self.detail = ""
        self.available = IS_WIN
        if not IS_WIN:
            self.err = "窗口识别只在 Windows 上可用"
        self.caps = {"play": True, "pause": True, "seek": False}
        self.use_uia = use_uia
        self._uia_disabled = not use_uia

        # 自建时钟
        self._sig = None
        self._pos = 0.0
        self._t = 0.0
        self._playing = False

        # UIA
        self._uia_ok = False
        self._uia_pos: int | None = None
        self._uia_dur = 0
        self._uia_slider_secs = False   # slider 的 max 是否≈歌曲秒数（能用来拖进度）
        self._uia_next = 0.0
        self._uia_fail = 0
        self._uia_miss = 0

        self._last: dict | None = None
        self._proc_cache: dict[int, str] = {}
        self._proc_cache_t = 0.0

    # ------------------------------------------------------------ 扫描
    def _scan(self):
        wins = list_windows()
        if not wins:
            return None
        now = time.time()
        if now - self._proc_cache_t > 3.0 or not self._proc_cache:
            cache: dict[int, str] = {}
            for w in wins:
                pid = w["pid"]
                if pid not in cache:
                    cache[pid] = process_name(pid)
                w["proc"] = cache[pid]
            self._proc_cache = cache
            self._proc_cache_t = now
        else:
            for w in wins:
                w["proc"] = self._proc_cache.get(w["pid"], "")

        states = audio_states()
        cands = []
        for w in wins:
            key = detect_platform(w["proc"], self.extra)
            if key == "other":
                continue
            pl = states.get(w["pid"]) if states else None
            has_song = 1 if parse_title(w["title"], key)[0] else 0
            cands.append(((1 if pl == 1 else 0, has_song, w["area"]), w, key, pl))
        if not cands:
            return None
        cands.sort(key=lambda x: x[0], reverse=True)
        _, w, key, pl = cands[0]
        return w, key, pl

    # ------------------------------------------------------------ UIA
    def _uia_read(self, hwnd: int) -> None:
        st = uia_probe(hwnd)
        if st.get("err"):
            self._uia_fail += 1
            if self._uia_fail >= 2:
                self._uia_disabled = True
                self.detail = "UIA 读不了，已停用：" + st["err"]
            return
        times = st["times"]
        pos_ms = dur_ms = None
        if len(times) >= 2:
            secs = sorted({_t2ms(x) for x in times if _t2ms(x) is not None})
            if len(secs) >= 2:
                best = None
                for i in range(len(secs) - 1):
                    a, b = secs[i], secs[i + 1]
                    if 0 <= a < b:
                        cand = (b, a)     # 取「总时长最大」的那一对
                        if best is None or cand[0] > best[0]:
                            best = cand
                if best:
                    dur_ms, pos_ms = best
        sliders = st["sliders"]
        if sliders:
            # 找最像「播放进度条」的 slider：max 在 30~7200 之间、且不等于常见音量刻度
            cand = [s for s in sliders if 30 <= s["max"] <= 7200 and s["max"] not in (50, 100, 200)]
            if cand:
                s = cand[0]
                if dur_ms and abs(s["max"] * 1000 - dur_ms) <= 5000:
                    self._uia_slider_secs = True
                    if pos_ms is None:
                        pos_ms = int(s["value"] * 1000)
                        dur_ms = int(s["max"] * 1000)
                elif pos_ms is None and dur_ms is None:
                    # 只有 slider 没有时间文本：value/max 也许就是进度（按秒）——不确定，不用
                    pass

        if pos_ms is not None and dur_ms and 0 <= pos_ms <= dur_ms + 1000:
            self._uia_ok = True
            self._uia_pos = pos_ms
            self._uia_dur = dur_ms
            self.caps["seek"] = bool(self._uia_slider_secs)
            self._uia_miss = 0
        else:
            self._uia_miss += 1
            if self._uia_miss >= 3:
                self._uia_ok = False
                self._uia_pos = None
                self._uia_dur = 0
                self._uia_slider_secs = False
                self.caps["seek"] = False

    # ------------------------------------------------------------ 读
    async def read(self) -> dict | None:
        if not self.available:
            return None
        now = time.time() * 1000
        res = self._scan()
        if res is None:
            self._sig = None
            self._playing = False
            self._last = None
            self.detail = "没发现 网易云/QQ音乐/汽水/酷狗 的窗口（窗口最小化到托盘时也读不到）"
            return None
        w, key, pl = res
        title, artist = parse_title(w["title"], key)
        is_playing = (pl == 1) if pl is not None else bool(title)

        if not title:
            if self._last and self._last.get("platform_key") == key and self._last.get("title"):
                title = self._last["title"]
                artist = self._last.get("artist", "")
            else:
                self.detail = f"{PLATFORM_NAMES.get(key, key)} 的窗口标题里没读到歌名：「{w['title'][:40]}」"
                self._sig = None
                self._last = None
                return None

        sig = (key, _norm(title), _norm(artist))
        if sig != self._sig:
            self._sig = sig
            self._pos = 0.0
            self._t = now
            self._playing = is_playing
            self._uia_next = 0.0
            self._uia_ok = False
            self._uia_pos = None
            self._uia_dur = 0
            self._uia_slider_secs = False
            self.caps["seek"] = False
            self._uia_miss = 0
            self._uia_fail = 0
        else:
            if self._playing:
                self._pos += now - self._t
            self._t = now
            self._playing = is_playing

        # UIA 校正（每 2 秒一次；始终读不到就放慢到每 6 秒）
        if not self._uia_disabled and now >= self._uia_next:
            self._uia_next = now + (6000 if self._uia_miss >= 3 else 2000)
            try:
                self._uia_read(w["hwnd"])
            except Exception as e:
                self._uia_fail += 1
                if self._uia_fail >= 2:
                    self._uia_disabled = True
                    self.detail = f"UIA 异常已停用: {e}"

        dur = self._uia_dur if self._uia_ok else 0
        if self._uia_ok and self._uia_pos is not None and is_playing:
            # 用界面读数校正自建时钟
            self._pos = float(self._uia_pos)
            self._t = now
        pos = self._pos
        if dur:
            pos = min(pos, float(dur))

        self.detail = ""
        out = {
            "platform_key": key,
            "platform": PLATFORM_NAMES.get(key, "其他应用"),
            "app_id": w["proc"] or "",
            "title": title,
            "artist": artist,
            "album": "",
            "duration_ms": int(dur),
            "position_ms": int(max(0, pos)),
            "ts_ms": int(now),
            "status": "playing" if is_playing else "paused",
            "is_playing": bool(is_playing),
            "pos_source": "uia" if self._uia_ok else "clock",
            "win_title": w["title"][:80],
        }
        self._last = out
        return out

    # ------------------------------------------------------------ 控
    async def _toggle_if_needed(self, want_play: bool) -> bool:
        if not self.available:
            return False
        res = self._scan()
        if res is None:
            return False
        w, key, pl = res
        if pl is None:
            # 没有音频会话数据：盲发一次，信它成功了
            send_play_pause_key()
            await asyncio.sleep(0.35)
            return True
        if (pl == 1) == want_play:
            return True
        send_play_pause_key()
        await asyncio.sleep(0.4)
        res2 = self._scan()
        pl2 = res2[2] if res2 else None
        ok = (pl2 == 1) == want_play
        if not ok:
            self.err = "媒体键没让播放器切换状态（可能被别的程序占用）"
            self.caps["play"] = False
            self.caps["pause"] = False
        return ok

    async def play(self) -> bool:
        return await self._toggle_if_needed(True)

    async def pause(self) -> bool:
        return await self._toggle_if_needed(False)

    async def seek(self, ms: int) -> bool:
        """只有 UIA 找到「秒数刻度」的进度条时才可用；这里只是占位，实际由 uia_seek 处理"""
        return False

    # ------------------------------------------------------------ 时钟校准
    def calibrate(self, pos_ms: float) -> None:
        """用户说「我已经和房主对齐了」→ 把自建时钟拨到 pos_ms"""
        self._pos = float(pos_ms)
        self._t = time.time() * 1000


# ---------------------------------------------------------------- 诊断
def probe() -> None:
    """打印窗口/进程/音频会话/UIA 候选，排查「识别不到」用"""
    if not IS_WIN:
        print("× 不是 Windows，窗口识别不可用")
        return
    print("== 可见窗口（带标题） ==")
    for w in list_windows():
        proc = process_name(w["pid"])
        key = detect_platform(proc, {})
        mark = "  <<<" if key != "other" else ""
        print(f"  pid={w['pid']:<6} proc={proc!r:<28} title={w['title'][:70]!r}{mark}")
    print()
    print("== 音频会话 ==")
    st = audio_states()
    if not st:
        print("  （pycaw 没装 or 读不到；pip install pycaw psutil）")
    for pid, s in st.items():
        print(f"  pid={pid:<6} {'正在出声' if s == 1 else '没出声'}  proc={process_name(pid)!r}")
    print()
    print("== 音乐窗口标题解析 + UIA 候选 ==")
    for w in list_windows():
        proc = process_name(w["pid"])
        key = detect_platform(proc, {})
        if key == "other":
            continue
        t, a = parse_title(w["title"], key)
        print(f"  [{PLATFORM_NAMES.get(key)}] proc={proc!r} title={w['title']!r}")
        print(f"      解析为 → 歌名={t!r} 歌手={a!r}")
        st = uia_probe(w["hwnd"])
        print(f"      UIA 时间文本={st['times'][:10]} sliders={st['sliders'][:4]} err={st['err'] or '-'}")