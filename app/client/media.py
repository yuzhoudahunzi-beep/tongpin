# -*- coding: utf-8 -*-
"""媒体读取器选择：SMTC / 窗口识别 / 自动（先 SMTC，读不到再窗口识别）"""
from __future__ import annotations


class HybridMedia:
    """auto：SMTC 能读到就用 SMTC；读不到就用窗口识别（winmedia）"""
    kind = "auto"

    def __init__(self, aliases: dict | None = None, use_uia: bool = True):
        from smtc import SMTCMedia
        from winmedia import WinMedia
        self.smtc = SMTCMedia(aliases)
        self.win = WinMedia(aliases, use_uia=use_uia)
        self.available = bool(self.smtc.available or self.win.available)
        self.err = ""
        if not self.available:
            self.err = self.smtc.err or self.win.err or "没有可用的媒体识别方式"
        self.caps = {"play": False, "pause": False, "seek": False}
        self.active: str | None = None
        self.detail = ""

    @property
    def backend(self):
        if self.active == "smtc":
            return self.smtc
        if self.active == "win":
            return self.win
        return None

    def _switch(self, name: str) -> None:
        if self.active != name:
            self.active = name
        b = self.backend
        if b is not None:
            self.caps = dict(b.caps)

    async def read(self):
        s = None
        if self.smtc.available:
            try:
                s = await self.smtc.read()
            except Exception:
                s = None
        if s:
            self._switch("smtc")
            self.detail = ""
            return s
        w = None
        if self.win.available:
            try:
                w = await self.win.read()
            except Exception:
                w = None
        if w:
            self._switch("win")
            self.detail = self.win.detail or ""
            return w
        # 都没读到
        if self.win.available:
            self.detail = self.win.detail or ""
        return None

    async def play(self) -> bool:
        b = self.backend
        return bool(await b.play()) if b is not None else False

    async def pause(self) -> bool:
        b = self.backend
        return bool(await b.pause()) if b is not None else False

    async def seek(self, ms: int) -> bool:
        b = self.backend
        return bool(await b.seek(ms)) if b is not None else False

    def calibrate(self, pos_ms: float) -> None:
        b = self.backend
        fn = getattr(b, "calibrate", None) if b is not None else None
        if fn:
            fn(pos_ms)


def build_media(mode: str, aliases: dict | None = None, use_uia: bool = True):
    """mode: auto | smtc | win"""
    from smtc import SMTCMedia
    from winmedia import WinMedia
    if mode == "smtc":
        return SMTCMedia(aliases)
    if mode == "win":
        m = WinMedia(aliases, use_uia=use_uia)
        m.caps["seek"] = False
        return m
    return HybridMedia(aliases, use_uia=use_uia)