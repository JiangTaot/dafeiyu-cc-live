"""TTS Voice Synthesis: supports local Qwen3-TTS server (127.0.0.1:8789) with edge-tts fallback."""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Tuple

import aiohttp
import edge_tts

CC_VOICE_INSTRUCT = (
    "参考动漫女性角色声优野上由加奈配音C.C.的声线：清冷从容的中低音域少女御姐音，"
    "声音干净通透、吐字清晰饱满、无杂音，语速平稳优雅，带一丝神秘慵懒感。"
)


class VoiceSynthesizer:
    def __init__(self, audio_dir: Path) -> None:
        self.audio_dir = audio_dir
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self.engine: str = "auto"  # "auto" | "qwen3_tts" | "edge_tts"
        self.qwen_tts_url: str = "http://127.0.0.1:8789"
        self.edge_voice: str = "zh-CN-XiaoxiaoNeural"

    async def speak(self, text: str) -> Tuple[str, str]:
        """Return (filename, engine_used)."""
        ts = int(time.time() * 1000)

        if self.engine in ("auto", "qwen3_tts"):
            wav_name = await self._try_qwen3_tts(text, ts)
            if wav_name:
                return wav_name, "qwen3_tts"

        mp3_name = f"tts_{ts}.mp3"
        out_path = self.audio_dir / mp3_name
        comm = edge_tts.Communicate(
            text, voice=self.edge_voice, rate="-6%", pitch="-8Hz"
        )
        await comm.save(str(out_path))
        self._cleanup_old()
        return mp3_name, "edge_tts"

    async def _try_qwen3_tts(self, text: str, ts: int) -> str:
        try:
            async with aiohttp.ClientSession() as sess:
                async with sess.get(
                    f"{self.qwen_tts_url}/health",
                    timeout=aiohttp.ClientTimeout(total=1.5),
                ) as h:
                    if h.status != 200:
                        return ""
                async with sess.post(
                    f"{self.qwen_tts_url}/speak",
                    json={
                        "text": text,
                        "instruct": CC_VOICE_INSTRUCT,
                        "language": "Chinese",
                    },
                    timeout=aiohttp.ClientTimeout(total=45),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        raw_path = str(data.get("path") or "").strip()
                        src_wav = Path(raw_path) if raw_path else None
                        if (
                            src_wav
                            and src_wav.is_file()
                            and src_wav.suffix.lower() in (".wav", ".mp3", ".ogg")
                            and 0 < src_wav.stat().st_size <= 20 * 1024 * 1024
                        ):
                            head = src_wav.read_bytes()[:4]
                            if head in (b"RIFF", b"OggS") or head[:3] == b"ID3" or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
                                dst_name = f"tts_{ts}{src_wav.suffix.lower()}"
                                dst_path = self.audio_dir / dst_name
                                if src_wav.resolve() != dst_path.resolve():
                                    shutil.copy2(src_wav, dst_path)
                                self._cleanup_old()
                                return dst_name
        except Exception:
            pass
        return ""

    def _cleanup_old(self, keep: int = 30) -> None:
        files = sorted(
            [p for p in self.audio_dir.iterdir() if p.is_file()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for p in files[keep:]:
            try:
                p.unlink()
            except OSError:
                pass
