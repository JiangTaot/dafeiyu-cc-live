"""Bilibili Live Danmaku Bridge using bilibili-api-python."""
from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable, Optional

from bilibili_api.live import LiveDanmaku


class BiliDanmuBridge:
    def __init__(self, on_event: Callable[[str, str, str], Awaitable[None]]) -> None:
        self.on_event = on_event
        self.room_id: int = 0
        self.status: str = "disconnected"  # disconnected | connecting | connected | error
        self.error: str = ""
        self._client: Optional[LiveDanmaku] = None
        self._task: Optional[asyncio.Task] = None
        self._last_like_ts: float = 0.0

    async def connect(self, room_id: int) -> None:
        await self.disconnect()
        self.room_id = int(room_id)
        self.status = "connecting"
        self.error = ""

        room = LiveDanmaku(self.room_id)

        @room.on("DANMU_MSG")
        async def _on_danmu(event: dict[str, Any]) -> None:
            try:
                info = event["data"]["info"]
                text = str(info[1]).strip()
                user = str(info[2][1]).strip() or "B站观众"
                if text:
                    await self.on_event("danmu", user, text)
            except Exception as e:
                print(f"[BiliDanmu] Parse danmu error: {e}")

        @room.on("SEND_GIFT")
        async def _on_gift(event: dict[str, Any]) -> None:
            try:
                d = event["data"]["data"]
                user = str(d.get("uname") or "B站老板")
                gift_name = str(d.get("giftName") or "礼物")
                num = int(d.get("num") or 1)
                await self.on_event("gift", user, f"{gift_name} x{num}")
            except Exception as e:
                print(f"[BiliDanmu] Parse gift error: {e}")

        @room.on("LIKE_INFO_V3_CLICK")
        async def _on_like(event: dict[str, Any]) -> None:
            try:
                now = time.time()
                if now - self._last_like_ts < 8.0:
                    return
                self._last_like_ts = now
                d = event["data"]["data"]
                user = str(d.get("uname") or "热心观众")
                await self.on_event("like", user, "点赞支持")
            except Exception as e:
                print(f"[BiliDanmu] Parse like error: {e}")

        @room.on("VERIFICATION_SUCCESSFUL")
        async def _on_verified(_event: dict[str, Any]) -> None:
            self.status = "connected"
            print(f"[BiliDanmu] Connected to room {self.room_id}")

        self._client = room

        async def _runner() -> None:
            try:
                self.status = "connected"
                await room.connect()
            except asyncio.CancelledError:
                pass
            except Exception as e:
                self.status = "error"
                self.error = str(e)
                print(f"[BiliDanmu] Error: {e}")

        self._task = asyncio.create_task(_runner())

    async def disconnect(self) -> None:
        if self._client is not None:
            try:
                await self._client.disconnect()
            except Exception:
                pass
            self._client = None
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except Exception:
                pass
            self._task = None
        self.status = "disconnected"
        self.error = ""
