"""C.C. 直播间本地测试主服务（aiohttp 单进程）。

端口: http://127.0.0.1:8788
- /       : 透明舞台页（可直接作为 OBS 浏览器源）
- /admin  : 本地测试中控台（模拟弹幕 / 礼物 / 点赞 / 切换大脑与语音）
- /ws     : WebSocket 实时推送动作状态、气泡与语音
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, Optional, Set, Tuple

from aiohttp import WSMsgType, web

from bili_danmu import BiliDanmuBridge
from brain import CCBrain
from voice import VoiceSynthesizer
from ziwei import (
    ZiweiLogger,
    detect_dimension,
    fetch_ziwei_chart_and_interpret,
    has_explicit_birth_datetime,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
PET_ASSETS_DIR = ROOT_DIR / "pet_assets"
AUDIO_DIR = ROOT_DIR / "app" / "audio_cache"
LOGS_DIR = ROOT_DIR / "logs"
CONFIG_PATH = Path(__file__).resolve().parent / "config.json"

ALLOWED_HOSTS = {"127.0.0.1:8788", "localhost:8788"}
ALLOWED_ORIGINS = {"http://127.0.0.1:8788", "http://localhost:8788"}
MAX_USER_LEN = 32
MAX_TEXT_LEN = 160
MAX_QUEUE_SIZE = 12
BILI_USER_COOLDOWN_SEC = 5.0
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")


def sanitize_text(raw: Any, max_len: int) -> str:
    s = _CTRL_RE.sub(" ", str(raw or "")).strip()
    if len(s) > max_len:
        s = s[:max_len]
    return s


async def parse_json_body(req: web.Request) -> Tuple[Optional[Dict[str, Any]], Optional[web.Response]]:
    try:
        data = await req.json()
        if not isinstance(data, dict):
            return None, web.json_response({"ok": False, "error": "请求体必须是 JSON 对象"}, status=400)
        return data, None
    except Exception:
        return None, web.json_response({"ok": False, "error": "无效的 JSON 请求体"}, status=400)


@web.middleware
async def security_middleware(req: web.Request, handler):
    # 1. Host header allowlist (mitigates DNS Rebinding)
    host = (req.headers.get("Host") or "").lower().strip()
    if host and host not in ALLOWED_HOSTS:
        return web.json_response({"ok": False, "error": "Forbidden host"}, status=403)

    # 2. Origin check for state-changing requests and WebSocket (mitigates CSRF / CSWSH)
    origin = (req.headers.get("Origin") or "").rstrip("/").lower()
    if req.path == "/ws" or req.method not in ("GET", "HEAD", "OPTIONS"):
        if origin and origin not in ALLOWED_ORIGINS:
            return web.json_response({"ok": False, "error": "Forbidden origin"}, status=403)
        # Block cross-site simple-form POSTs to /api/* (require JSON or same-origin)
        if req.path.startswith("/api/") and req.method == "POST":
            ctype = (req.headers.get("Content-Type") or "").lower()
            sec_fetch_site = (req.headers.get("Sec-Fetch-Site") or "").lower()
            if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
                return web.json_response({"ok": False, "error": "Cross-site request blocked"}, status=403)
            if req.can_read_body and ctype and "application/json" not in ctype:
                return web.json_response({"ok": False, "error": "Content-Type must be application/json"}, status=415)

    resp = await handler(req)
    # 3. Security headers (SAMEORIGIN allows /admin iframe to embed /)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


def load_config() -> Dict[str, Any]:
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"bili_room_id": 0, "auto_connect": False}


def save_config(cfg: Dict[str, Any]) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


class LiveAppState:
    def __init__(self) -> None:
        self.brain = CCBrain()
        self.voice = VoiceSynthesizer(AUDIO_DIR)
        self.clients: Set[web.WebSocketResponse] = set()
        self.queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        self.logs: Deque[Dict[str, Any]] = deque(maxlen=50)
        self.current_state: str = "idle"
        self.worker_task: asyncio.Task | None = None
        self.bili = BiliDanmuBridge(self.on_bili_event)
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        self.ziwei_log = ZiweiLogger(LOGS_DIR)
        # Bilibili live compliance guardrails for Ziwei easter egg
        self.ziwei_enabled: bool = True
        self.ziwei_cooldown_sec: int = 180  # default 3 min anti-spam CD
        self.last_ziwei_ts: float = 0.0
        # Per-user anti-spam tracking for Bilibili danmu
        self._user_last_ts: Dict[str, float] = {}
        self._recent_danmu: Deque[Tuple[float, str]] = deque(maxlen=20)

    def _load_today_logs(self) -> None:
        jsonl_path = LOGS_DIR / f"chat_{time.strftime('%Y-%m-%d')}.jsonl"
        if not jsonl_path.exists():
            return
        try:
            lines = jsonl_path.read_text(encoding="utf-8").splitlines()
            for line in lines[-50:]:
                if line.strip():
                    self.logs.appendleft(json.loads(line))
        except Exception as e:
            print(f"[Logs] Load today logs error: {e}")

    async def on_bili_event(self, kind: str, user: str, text: str) -> None:
        user = sanitize_text(user, MAX_USER_LEN) or "B站观众"
        text = sanitize_text(text, MAX_TEXT_LEN)
        if not text:
            return
        now = time.time()
        if kind == "danmu":
            # Per-user rate limit & short-window duplicate suppression
            last_ts = self._user_last_ts.get(user, 0.0)
            if now - last_ts < BILI_USER_COOLDOWN_SEC:
                return
            if any(now - ts < 10.0 and msg == text for ts, msg in self._recent_danmu):
                return
            self._user_last_ts[user] = now
            if len(self._user_last_ts) > 500:
                cutoff = now - 60.0
                self._user_last_ts = {u: t for u, t in self._user_last_ts.items() if t >= cutoff}
            self._recent_danmu.append((now, text))
        # Drop queued items if queue grows too large during spam
        if self.queue.qsize() >= 4:
            return
        await self.queue.put({"kind": kind, "user": user, "text": text})

    async def broadcast(self, payload: Dict[str, Any]) -> None:
        msg = json.dumps(payload, ensure_ascii=False)
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_str(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    def add_log(self, kind: str, user: str, text: str, reply: str = "", tts_engine: str = "") -> None:
        entry = {
            "time": time.strftime("%H:%M:%S"),
            "kind": kind,
            "user": user,
            "text": text,
            "reply": reply,
            "tts": tts_engine,
        }
        self.logs.appendleft(entry)
        try:
            date_str = time.strftime("%Y-%m-%d")
            txt_path = LOGS_DIR / f"chat_{date_str}.log"
            jsonl_path = LOGS_DIR / f"chat_{date_str}.jsonl"
            with txt_path.open("a", encoding="utf-8") as f:
                f.write(
                    f"[{date_str} {entry['time']}] [{kind}] {user}: {text} -> C.C.({tts_engine}): {reply}\n"
                )
            with jsonl_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as e:
            print(f"[Logs] Write log error: {e}")

    async def worker_loop(self) -> None:
        while True:
            event = await self.queue.get()
            try:
                kind = event.get("kind", "danmu")
                user = event.get("user", "观众")
                text = event.get("text", "")

                # 1. Check for explicit Ziwei birth datetime with compliance guardrails
                if kind == "danmu" and has_explicit_birth_datetime(text):
                    # 1a. Soft-refuse medical/death/gambling/stock-prediction queries
                    _sensitive = ("生病", "癌症", "绝症", "手术", "活多久", "生死", "死", "血光", "灾祸", "赌博", "彩票", "中奖", "炒股", "暴富", "发横财")
                    if any(k in text for k in _sensitive):
                        reply = "生病去找医生，投资和生活得靠自己理性判断，可别指望传统文化星象图鉴替你做决定。"
                        audio_file, tts_used = await self.voice.speak(reply)
                        self.add_log("danmu", user, text, reply, tts_used)
                        self.current_state = "sigh"
                        await self.broadcast(
                            {
                                "type": "speak",
                                "kind": "danmu",
                                "user": user,
                                "danmu": text,
                                "reply": reply,
                                "state": "sigh",
                                "audio_url": f"/audio/{audio_file}",
                                "tts_engine": tts_used,
                            }
                        )
                        continue

                    # 1b. Check toggle & cooldown (anti-spam guardrail)
                    cd_left = int(max(0, self.ziwei_cooldown_sec - (time.time() - self.last_ziwei_ts)))
                    if not self.ziwei_enabled:
                        reply = "现在不翻星象图鉴，先陪我随便聊点别的吧。"
                        audio_file, tts_used = await self.voice.speak(reply)
                        self.add_log("danmu", user, text, reply, tts_used)
                        self.current_state = "talk"
                        await self.broadcast(
                            {
                                "type": "speak",
                                "kind": "danmu",
                                "user": user,
                                "danmu": text,
                                "reply": reply,
                                "state": "talk",
                                "audio_url": f"/audio/{audio_file}",
                                "tts_engine": tts_used,
                            }
                        )
                        continue
                    if self.ziwei_cooldown_sec > 0 and cd_left > 0:
                        reply = f"星象图鉴刚才已经看过了，歇一歇再翻，等大约{max(1, (cd_left + 29) // 30 * 30)}秒后再来找我聊吧。"
                        audio_file, tts_used = await self.voice.speak(reply)
                        self.add_log("danmu", user, text, reply, tts_used)
                        self.current_state = "talk"
                        await self.broadcast(
                            {
                                "type": "speak",
                                "kind": "danmu",
                                "user": user,
                                "danmu": text,
                                "reply": reply,
                                "state": "talk",
                                "audio_url": f"/audio/{audio_file}",
                                "tts_engine": tts_used,
                            }
                        )
                        continue

                    dim = detect_dimension(text)
                    # Immediately show thinking state while querying https://ziwei.jtworld.cn
                    self.current_state = "think"
                    await self.broadcast(
                        {
                            "type": "ziwei_thinking",
                            "user": user,
                            "danmu": text,
                            "dimension": dim,
                        }
                    )
                    res = await fetch_ziwei_chart_and_interpret(text, dim)
                    if res:
                        self.last_ziwei_ts = time.time()
                        birth, chart, summary, site_interp = res
                        reply = await self.brain.reply_ziwei(
                            user=user,
                            danmu=text,
                            dimension=dim,
                            summary=summary,
                            site_interpretation=site_interp,
                        )
                        audio_file, tts_used = await self.voice.speak(reply)
                        chart_id = self.ziwei_log.log_reading(
                            user=user,
                            danmu=text,
                            birth=birth,
                            dimension=dim,
                            summary=summary,
                            site_interpretation=site_interp,
                            cc_reply=reply,
                        )
                        self.add_log("ziwei", user, text, reply, tts_used)
                        target_state = "talk"
                        self.current_state = target_state
                        await self.broadcast(
                            {
                                "type": "speak",
                                "kind": "ziwei",
                                "user": user,
                                "danmu": text,
                                "reply": reply,
                                "state": target_state,
                                "audio_url": f"/audio/{audio_file}",
                                "tts_engine": tts_used,
                                "ziwei": {
                                    "chart_id": chart_id,
                                    "user": user,
                                    "dimension": dim,
                                    "summary": summary,
                                    "site_interpretation": site_interp,
                                    "chart": chart,
                                },
                            }
                        )
                        continue
                    else:
                        await self.broadcast({"type": "ziwei_thinking_done"})

                # Auto-capture audience feedback after a recent Ziwei reading
                if kind == "danmu":
                    self.ziwei_log.maybe_log_feedback(user, text)

                # 2. Normal AI reply
                reply = await self.brain.reply(user=user, text=text, event_type=kind)

                # 3. Synthesize TTS audio
                audio_file, tts_used = await self.voice.speak(reply)
                self.add_log(kind, user, text, reply, tts_used)

                # 4. Switch pet animation state based on event/danmu/reply
                target_state = pick_action_state(kind, text, reply)
                self.current_state = target_state

                await self.broadcast(
                    {
                        "type": "speak",
                        "kind": kind,
                        "user": user,
                        "danmu": text,
                        "reply": reply,
                        "state": target_state,
                        "audio_url": f"/audio/{audio_file}",
                        "tts_engine": tts_used,
                    }
                )
            except Exception as e:
                print(f"[Worker] Error: {e}")
            finally:
                self.queue.task_done()


def pick_action_state(kind: str, danmu: str, reply: str) -> str:
    """Choose a C.C. animation state matching the event, danmu, and reply."""
    combined = f"{danmu} {reply}"
    if kind in ("gift", "like"):
        if any(k in combined for k in ("披萨", "芝士", "投喂")):
            return "pizza"
        if any(k in combined for k in ("火箭", "舰长", "提督", "总督", "超跑", "大礼")):
            return "dance"
        if kind == "gift":
            return "bow"
        return "happy"
    if any(k in combined for k in ("披萨", "芝士", "饿")):
        return "pizza"
    if any(k in combined for k in ("你好", "哈喽", "早安", "晚安", "晚上好", "拜拜", "欢迎", "来了")):
        return "wave"
    if any(k in combined for k in ("谢谢", "感谢", "辛苦了", "老板大气")):
        return "bow"
    if any(k in combined for k in ("转圈", "转个圈", "展示", "真好看")):
        return "spin"
    if any(k in combined for k in ("666", "牛逼", "起飞", "好耶", "太强了", "绝了")):
        return "jump"
    if any(k in combined for k in ("哈哈", "笑死", "段子", "冷笑话", "偷笑")):
        return "giggle"
    if any(k in combined for k in ("晕", "离谱", "看懵", "头大", "好复杂", "什么鬼")):
        return "dizzy"
    if any(k in combined for k in ("跳舞", "摇摆", "庆祝", "开心死了", "音乐")):
        return "dance"
    if any(k in combined for k in ("可爱", "喜欢你", "表白", "好看", "老婆", "漂亮", "害羞")):
        return "shy"
    if any(k in combined for k in ("生气", "哼", "讨厌", "欺负", "傲娇", "坏蛋")):
        return "tsundere"
    if any(k in combined for k in ("吓", "哇", "突然", "鬼", "爆炸", "震惊")):
        return "scared"
    if any(k in combined for k in ("伸懒腰", "歇会", "放松", "久坐")):
        return "stretch"
    if any(k in combined for k in ("有人吗", "张望", "在哪", "看看")):
        return "lookaround"
    if any(k in combined for k in ("跑步", "跑起来", "冲鸭", "运动", "小跑")):
        return "run"
    if any(k in combined for k in ("困", "睡觉", "打盹", "好累", "哈欠")):
        return "sleepy"
    if any(k in combined for k in ("笨蛋", "无语", "叹气", "拿你没办法", "烦人")):
        return "sigh"
    if any(k in combined for k in ("共犯", "秘密", "魔女", "Geass", "geass", "嘿嘿", "呵呵")):
        return "smug"
    if any(k in combined for k in ("思考", "为什么", "怎么", "难道", "好奇", "问你")):
        return "think"
    return "talk"


def build_app() -> web.Application:
    app = web.Application(
        middlewares=[security_middleware],
        client_max_size=64 * 1024,  # 64 KB max request body
    )
    state = LiveAppState()
    app["live"] = state

    async def on_startup(_app: web.Application) -> None:
        state.worker_task = asyncio.create_task(state.worker_loop())
        cfg = load_config()
        saved_room = int(cfg.get("bili_room_id") or 0)
        if saved_room > 0 and cfg.get("auto_connect", True):
            await state.bili.connect(saved_room)

    async def on_cleanup(_app: web.Application) -> None:
        await state.bili.disconnect()
        if state.worker_task:
            state.worker_task.cancel()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    async def index(_req: web.Request) -> web.StreamResponse:
        return web.FileResponse(
            STATIC_DIR / "stage.html",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )

    async def admin(_req: web.Request) -> web.StreamResponse:
        return web.FileResponse(STATIC_DIR / "admin.html")

    async def ws_handler(req: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(req)
        state.clients.add(ws)
        await ws.send_str(
            json.dumps({"type": "state", "state": state.current_state}, ensure_ascii=False)
        )
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except Exception:
                        continue
                    if isinstance(data, dict) and data.get("type") == "playback_done":
                        state.current_state = "idle"
                        await state.broadcast({"type": "state", "state": "idle"})
        finally:
            state.clients.discard(ws)
        return ws

    async def api_danmu(req: web.Request) -> web.Response:
        data, err = await parse_json_body(req)
        if err:
            return err
        user = sanitize_text(data.get("user") or "热心观众", MAX_USER_LEN) or "热心观众"
        text = sanitize_text(data.get("text"), MAX_TEXT_LEN)
        if not text:
            return web.json_response({"ok": False, "error": "弹幕内容不能为空"}, status=400)
        if state.queue.qsize() >= MAX_QUEUE_SIZE:
            return web.json_response({"ok": False, "error": "播报队列已满，请稍后再试"}, status=429)
        await state.queue.put({"kind": "danmu", "user": user, "text": text})
        return web.json_response({"ok": True})

    async def api_event(req: web.Request) -> web.Response:
        data, err = await parse_json_body(req)
        if err:
            return err
        kind = str(data.get("kind") or "gift").strip()
        if kind not in ("gift", "like", "danmu"):
            return web.json_response({"ok": False, "error": "不支持的事件类型"}, status=400)
        user = sanitize_text(data.get("user") or "神秘老板", MAX_USER_LEN) or "神秘老板"
        text = sanitize_text(data.get("text") or "豪华披萨", MAX_TEXT_LEN) or "豪华披萨"
        if state.queue.qsize() >= MAX_QUEUE_SIZE:
            return web.json_response({"ok": False, "error": "播报队列已满，请稍后再试"}, status=429)
        await state.queue.put({"kind": kind, "user": user, "text": text})
        return web.json_response({"ok": True})

    async def api_set_state(req: web.Request) -> web.Response:
        data, err = await parse_json_body(req)
        if err:
            return err
        s = data.get("state", "idle")
        if s not in (
            "idle", "talk", "happy", "run", "run_left", "run_right",
            "pizza", "sigh", "smug", "sleepy", "think",
            "stretch", "lookaround", "tsundere", "shy", "scared", "dance",
            "wave", "bow", "giggle", "jump", "dizzy", "spin",
        ):
            s = "idle"
        state.current_state = s
        await state.broadcast({"type": "state", "state": s})
        return web.json_response({"ok": True, "state": s})

    async def api_roam(req: web.Request) -> web.Response:
        data, err = await parse_json_body(req)
        if err:
            return err
        enabled = bool(data.get("enabled", True))
        await state.broadcast({"type": "roam", "enabled": enabled})
        return web.json_response({"ok": True, "enabled": enabled})

    async def api_status(_req: web.Request) -> web.Response:
        cfg = load_config()
        return web.json_response(
            {
                "ok": True,
                "state": state.current_state,
                "llm_provider": state.brain.provider,
                "has_deepseek_key": bool(state.brain.deepseek_key),
                "tts_engine": state.voice.engine,
                "bili_room": state.bili.room_id or int(cfg.get("bili_room_id") or 0),
                "bili_status": state.bili.status,
                "bili_error": state.bili.error,
                "logs": list(state.logs),
                "clients": len(state.clients),
                "ziwei_enabled": state.ziwei_enabled,
                "ziwei_cooldown_sec": state.ziwei_cooldown_sec,
                "ziwei_cd_left": int(max(0, state.ziwei_cooldown_sec - (time.time() - state.last_ziwei_ts))) if state.last_ziwei_ts > 0 else 0,
            }
        )

    async def api_bili_connect(req: web.Request) -> web.Response:
        data, err = await parse_json_body(req)
        if err:
            return err
        raw = str(data.get("room_id") or "").strip()
        if not raw.isdigit() or len(raw) > 15:
            return web.json_response({"ok": False, "error": "请输入纯数字 B站房间号"}, status=400)
        rid = int(raw)
        save_config({"bili_room_id": rid, "auto_connect": True})
        await state.bili.connect(rid)
        return web.json_response({"ok": True, "room_id": rid})

    async def api_bili_disconnect(_req: web.Request) -> web.Response:
        cfg = load_config()
        cfg["auto_connect"] = False
        save_config(cfg)
        await state.bili.disconnect()
        return web.json_response({"ok": True})

    async def api_settings(req: web.Request) -> web.Response:
        data, err = await parse_json_body(req)
        if err:
            return err
        if "llm_provider" in data and data["llm_provider"] in ("deepseek", "ollama"):
            state.brain.provider = data["llm_provider"]
        if "tts_engine" in data and data["tts_engine"] in ("auto", "qwen3_tts", "edge_tts"):
            state.voice.engine = data["tts_engine"]
        return web.json_response(
            {
                "ok": True,
                "llm_provider": state.brain.provider,
                "tts_engine": state.voice.engine,
            }
        )

    async def api_ziwei_logs(_req: web.Request) -> web.Response:
        return web.json_response({"ok": True, "records": state.ziwei_log.list_recent(30)})

    async def api_ziwei_feedback(req: web.Request) -> web.Response:
        data, err = await parse_json_body(req)
        if err:
            return err
        chart_id = sanitize_text(data.get("chart_id"), 64)
        user = sanitize_text(data.get("user") or "观众", MAX_USER_LEN) or "观众"
        feedback = sanitize_text(data.get("feedback"), MAX_TEXT_LEN)
        sentiment = str(data.get("sentiment") or "neutral").strip()
        if sentiment not in ("positive", "negative", "neutral"):
            sentiment = "neutral"
        if not chart_id or not feedback:
            return web.json_response({"ok": False, "error": "缺少 chart_id 或反馈内容"}, status=400)
        fb = state.ziwei_log.log_feedback(
            chart_id=chart_id, user=user, feedback_text=feedback, sentiment=sentiment, source="admin_manual"
        )
        return web.json_response({"ok": True, "feedback": fb})

    async def api_ziwei_clear(_req: web.Request) -> web.Response:
        await state.broadcast({"type": "ziwei_clear"})
        return web.json_response({"ok": True})

    async def api_ziwei_settings(req: web.Request) -> web.Response:
        data, err = await parse_json_body(req)
        if err:
            return err
        if "enabled" in data:
            state.ziwei_enabled = bool(data["enabled"])
            if not state.ziwei_enabled:
                await state.broadcast({"type": "ziwei_clear"})
        if "cooldown_sec" in data:
            try:
                cd = int(data["cooldown_sec"])
            except (TypeError, ValueError):
                return web.json_response({"ok": False, "error": "冷却时间必须为整数"}, status=400)
            state.ziwei_cooldown_sec = max(0, min(3600, cd))
        return web.json_response(
            {
                "ok": True,
                "ziwei_enabled": state.ziwei_enabled,
                "ziwei_cooldown_sec": state.ziwei_cooldown_sec,
            }
        )

    app.router.add_get("/", index)
    app.router.add_get("/admin", admin)
    app.router.add_get("/ws", ws_handler)
    app.router.add_post("/api/danmu", api_danmu)
    app.router.add_post("/api/event", api_event)
    app.router.add_post("/api/state", api_set_state)
    app.router.add_post("/api/roam", api_roam)
    app.router.add_get("/api/status", api_status)
    app.router.add_post("/api/settings", api_settings)
    app.router.add_post("/api/bili/connect", api_bili_connect)
    app.router.add_post("/api/bili/disconnect", api_bili_disconnect)
    app.router.add_get("/api/ziwei/logs", api_ziwei_logs)
    app.router.add_post("/api/ziwei/feedback", api_ziwei_feedback)
    app.router.add_post("/api/ziwei/clear", api_ziwei_clear)
    app.router.add_post("/api/ziwei/settings", api_ziwei_settings)
    app.router.add_static("/pet_assets", PET_ASSETS_DIR)
    app.router.add_static("/audio", AUDIO_DIR)
    return app


if __name__ == "__main__":
    print("==========================================")
    print("  C.C. AI 虚拟主播直播间 · 本地测试版")
    print("  透明舞台 (OBS浏览器源): http://127.0.0.1:8788/")
    print("  本地测试中控台:          http://127.0.0.1:8788/admin")
    print("==========================================")
    web.run_app(build_app(), host="127.0.0.1", port=8788, print=None)
