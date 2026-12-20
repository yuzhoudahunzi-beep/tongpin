# -*- coding: utf-8 -*-
"""Windows SMTC（系统媒体传输控件）读取 + 播放控制。

Windows 10 1809+ 的每个播放器（网易云、QQ音乐、汽水音乐、酷狗音乐…）都会把
「当前播什么、播到第几秒、在播还是暂停」注册到系统里的 SMTC，这里统一读出来。

依赖：pip install winsdk   (或 winrt-Windows.Media.Control 等拆分包)
非 Windows / 没装依赖时 available=False，不会崩。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

PLATFORM_NAMES = {
    "netease": "网易云音乐",
    "qq": "QQ音乐",
    "qishui": "汽水音乐",
    "kugou": "酷狗音乐",
    "other": "其他应用",
}

# app id 子串匹配（小写）。用户可在 ~/.tongpin/config.json 的 aliases 里追加。
DEFAULT_KEYWORDS = {
    "netease": ("cloudmusic", "netease", "163music"),
    "qq": ("qqmusic",),
    "qishui": ("sodamusic", "qishui"),
    "kugou": ("kugou",),
}

STATUS_NAMES = {0: "closed", 1: "changing", 2: "stopped", 3: "playing", 4: "paused"}

# PlaybackStatus 枚举数值
_ST_PLAYING = 3
_ST_PAUSED = 4


def detect_platform(app_id: str, extra: dict | None = None) -> str:
    a = (app_id or "").lower()
    for key in ("netease", "qq", "qishui", "kugou"):
        kws = list(DEFAULT_KEYWORDS[key])
        kws += [str(x).lower() for x in (extra or {}).get(key, [])]
        for kw in kws:
            if kw and kw in a:
                return key
    return "other"


def _ms_from_span(v) -> int:
    """TimeSpan：pywinrt 里是 datetime.timedelta，winsdk 里是带 .duration 的对象。"""
    if v is None:
        return 0
    if isinstance(v, timedelta):
        return int(v.total_seconds() * 1000)
    d = getattr(v, "duration", None)
    if isinstance(d, timedelta):
        return int(d.total_seconds() * 1000)
    try:
        return int(float(v) / 10000)      # 100ns ticks -> ms
    except Exception:
        return 0


def _ms_from_dt(dt) -> int:
    if dt is None:
        return 0
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    try:
        return int(dt)
    except Exception:
        return 0


def _status_int(session) -> int:
    info = session.get_playback_info()
    st = info.playback_status
    v = getattr(st, "value", st)
    try:
        return int(v)
    except Exception:
        return 0


class SMTCMedia:
    """一个「媒体读取器」：read() 拿当前最可能的那个会话，play/pause/seek 控制它。"""

    kind = "smtc"

    def __init__(self, extra_aliases: dict | None = None):
        self.extra = extra_aliases or {}
        self.err: str | None = None
        self.available = True
        self._manager = None
        self._sess = None
        self.caps = {"play": True, "pause": True, "seek": False}
        try:
            from winsdk.windows.media.control import (  # noqa: F401
                GlobalSystemMediaTransportControlsSessionManager,
            )
        except Exception as e:  # 非 Windows 或没装 winsdk
            self.available = False
            self.err = f"未加载到 Windows 媒体接口（需要 Win10 1809+ 并 pip install winsdk）: {e}"

    # ------------------------------------------------------------------ 读
    async def _get_sessions(self):
        if self._manager is None:
            from winsdk.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as Manager,
            )
            self._manager = await Manager.request_async()
        return list(self._manager.get_sessions())

    async def read(self) -> dict | None:
        """返回当前活跃播放会话的状态；没有在播/暂停的会话时返回 None。"""
        if not self.available:
            return None
        try:
            sessions = await self._get_sessions()
        except Exception as e:
            self.err = f"读取媒体会话失败: {e}"
            return None

        best = None
        best_score = None
        for s in sessions:
            try:
                st = _status_int(s)
            except Exception:
                continue
            if st not in (_ST_PLAYING, _ST_PAUSED):
                continue
            try:
                app_id = s.source_app_user_model_id or ""
            except Exception:
                app_id = ""
            key = detect_platform(app_id, self.extra)
            score = (1 if st == _ST_PLAYING else 0, 1 if key != "other" else 0)
            if best_score is None or score > best_score:
                best, best_score = (s, st, key, app_id), score

        if best is None:
            self._sess = None
            return None

        s, st, key, app_id = best
        self._sess = s
        try:
            tl = s.get_timeline_properties()
        except Exception:
            tl = None

        title = artist = album = ""
        try:
            mp = await s.try_get_media_properties_async()
            if mp is not None:
                title = (mp.title or "").strip()
                artist = (mp.artist or "").strip()
                album = (getattr(mp, "album_title", "") or "").strip()
        except Exception:
            pass

        now = int(time.time() * 1000)
        start_ms = _ms_from_span(getattr(tl, "start_time", None)) if tl else 0
        end_ms = _ms_from_span(getattr(tl, "end_time", None)) if tl else 0
        position = _ms_from_span(getattr(tl, "position", None)) if tl else 0
        dur = max(0, end_ms - start_ms) if end_ms else 0
        if st == _ST_PLAYING and tl is not None:
            lu = _ms_from_dt(getattr(tl, "last_updated_time", None))
            if lu:
                position += max(0, now - lu)
        if dur:
            position = max(0, min(position, dur))
        else:
            position = max(0, position)

        if not title:
            title = "（未识别到歌名）"

        try:
            self.caps["seek"] = hasattr(s, "try_change_playback_position_async")
        except Exception:
            pass

        return {
            "platform_key": key,
            "platform": PLATFORM_NAMES.get(key, "其他应用"),
            "app_id": app_id,
            "title": title,
            "artist": artist,
            "album": album,
            "duration_ms": dur,
            "position_ms": int(position),
            "ts_ms": now,
            "status": STATUS_NAMES.get(st, "unknown"),
            "is_playing": st == _ST_PLAYING,
        }

    # ------------------------------------------------------------------ 控
    async def play(self) -> bool:
        s = self._sess
        if s is None:
            return False
        try:
            return bool(await s.try_play_async())
        except Exception as e:
            self.err = f"play: {e}"
            return False

    async def pause(self) -> bool:
        s = self._sess
        if s is None:
            return False
        try:
            return bool(await s.try_pause_async())
        except Exception as e:
            self.err = f"pause: {e}"
            return False

    async def seek(self, ms: int) -> bool:
        """把进度跳到 ms。参数是 100ns tick 的整数。不是所有播放器都支持。"""
        s = self._sess
        if s is None:
            return False
        fn = getattr(s, "try_change_playback_position_async", None)
        if fn is None:
            return False
        ms = max(0, int(ms))
        try:
            return bool(await fn(ms * 10000))
        except Exception as e:
            self.err = f"seek: {e}"
            return False


# ---------------------------------------------------------------------- 诊断
async def selftest() -> None:
    """打印系统里所有 SMTC 会话的原始信息，用来排查「识别不到」。"""
    try:
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )
    except Exception as e:
        print("× 加载 winsdk 失败：", e)
        print("  请确认系统是 Windows 10 1809 以上，并执行：pip install winsdk")
        return
    mgr = await Manager.request_async()
    sessions = list(mgr.get_sessions())
    print(f"共发现 {len(sessions)} 个媒体会话：\n")
    for i, s in enumerate(sessions):
        try:
            st = _status_int(s)
        except Exception:
            st = -1
        app_id = ""
        try:
            app_id = s.source_app_user_model_id or ""
        except Exception:
            pass
        key = detect_platform(app_id)
        print(f"[{i}] app_id = {app_id!r}")
        print(f"    识别为 = {PLATFORM_NAMES.get(key)} ({key})   状态 = {STATUS_NAMES.get(st, st)}")
        try:
            tl = s.get_timeline_properties()
            print(f"    position = {_ms_from_span(tl.position)}ms  end = {_ms_from_span(tl.end_time)}ms")
        except Exception as e:
            print("    timeline 读取失败:", e)
        try:
            mp = await s.try_get_media_properties_async()
            print(f"    title = {mp.title!r}  artist = {mp.artist!r}")
        except Exception as e:
            print("    media properties 读取失败:", e)
        try:
            print("    支持 seek =", hasattr(s, "try_change_playback_position_async"))
        except Exception:
            pass
        print()


if __name__ == "__main__":
    import asyncio
    asyncio.run(selftest())