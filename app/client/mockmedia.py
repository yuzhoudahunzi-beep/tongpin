# -*- coding: utf-8 -*-
"""模拟播放器：没有 Windows / 没装 winsdk 时用来跑通同步逻辑、做双端联调。

--mock            使用本模拟器
--mock-skew 1200 模拟「我比房主慢 1.2 秒」
--mock-no-seek   模拟「播放器不支持自动拖进度」
"""
from __future__ import annotations

import time

from smtc import PLATFORM_NAMES


def _now_ms() -> float:
    return time.time() * 1000


class MockMedia:
    kind = "mock"
    available = True

    def __init__(self, title="晴天", artist="周杰伦", platform_key="qishui",
                 duration_ms=269000, skew_ms=0, allow_seek=True, playing=True,
                 start_ms=0):
        self.title = title
        self.artist = artist
        self.platform_key = platform_key
        self.duration = duration_ms
        self.allow_seek = allow_seek
        self.playing = playing
        # skew_ms > 0：我比“房主时刻”晚 skew 毫秒开始（落后）
        # skew_ms < 0：我提前开始（超前）
        self.pos0 = float(start_ms)
        self.t0 = _now_ms() + skew_ms
        self.paused_pos = 0.0
        if not playing:
            self.playing = False
            self.paused_pos = 0.0
        self.err = None
        self.caps = {"play": True, "pause": True, "seek": allow_seek}
        self.calls = []

    # ---------------- 内部
    def _pos(self) -> float:
        if not self.playing:
            return self.paused_pos
        p = self.pos0 + max(0.0, _now_ms() - self.t0)
        return min(p, float(self.duration))

    # ---------------- 接口（与 SMTCMedia 相同）
    async def read(self):
        if not self.playing and self.paused_pos >= self.duration:
            return None
        p = self._pos()
        return {
            "platform_key": self.platform_key,
            "platform": PLATFORM_NAMES.get(self.platform_key, "其他应用"),
            "app_id": "MockSodaMusic.exe",
            "title": self.title,
            "artist": self.artist,
            "album": "最伟大的作品",
            "duration_ms": self.duration,
            "position_ms": int(p),
            "ts_ms": int(_now_ms()),
            "status": "playing" if self.playing else "paused",
            "is_playing": self.playing,
        }

    async def play(self):
        self.calls.append(("play", _now_ms()))
        if not self.playing:
            self.t0 = _now_ms()
            self.playing = True
        return True

    async def pause(self):
        self.calls.append(("pause", _now_ms()))
        if self.playing:
            self.paused_pos = self._pos()
            self.playing = False
        return True

    async def seek(self, ms):
        self.calls.append(("seek", ms))
        if not self.allow_seek:
            return False
        self.pos0 = max(0.0, min(float(ms), float(self.duration)))
        self.paused_pos = self.pos0
        self.t0 = _now_ms()
        return True