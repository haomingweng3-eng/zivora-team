"""Voice STT (/api/dictation) and TTS (/api/voice/tts) endpoints.

Auto-discovers:
- STT: explicit OPENMUSE_DICTATION_BIN/MODEL -> OpenAI-compatible /audio/transcriptions -> local `whisper` CLI
- TTS: OpenAI-compatible /audio/speech -> macOS native `say` + `ffmpeg` (MP3)
"""
from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from openmuse.auth import CurrentUser
from openmuse.db import User

router = APIRouter(prefix="/api")
_slot = asyncio.Lock()
_tts_slot = asyncio.Lock()
MAX_AUDIO_BYTES = 12 * 1024 * 1024
ALLOWED_AUDIO = {
    "audio/webm", "audio/ogg", "audio/mp4", "audio/wav",
    "audio/mpeg", "audio/mp3", "audio/m4a", "audio/x-m4a", "audio/aac",
}


def _custom_stt_engine() -> tuple[Path, Path] | None:
    executable = os.environ.get("OPENMUSE_DICTATION_BIN")
    model = os.environ.get("OPENMUSE_DICTATION_MODEL")
    if not executable or not model:
        return None
    binary, weights = Path(executable).expanduser(), Path(model).expanduser()
    if not binary.is_file() or not os.access(binary, os.X_OK) or not weights.is_file():
        return None
    return binary.resolve(), weights.resolve()


def _whisper_cli() -> Path | None:
    found = shutil.which("whisper")
    if found:
        return Path(found)
    for candidate in (
        Path.home() / "Library/Python/3.9/bin/whisper",
        Path.home() / "Library/Python/3.11/bin/whisper",
        Path.home() / "Library/Python/3.12/bin/whisper",
        Path("/opt/homebrew/bin/whisper"),
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def _openai_stt_config() -> tuple[str, str, str] | None:
    key = (os.environ.get("OPENMUSE_STT_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    if not key:
        return None
    base = (os.environ.get("OPENMUSE_STT_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    model = (os.environ.get("OPENMUSE_STT_MODEL") or "whisper-1").strip()
    return base, key, model


def _openai_tts_config() -> tuple[str, str, str] | None:
    key = (os.environ.get("OPENMUSE_TTS_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    if not key:
        return None
    base = (os.environ.get("OPENMUSE_TTS_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    model = (os.environ.get("OPENMUSE_TTS_MODEL") or "tts-1").strip()
    return base, key, model


def _stt_backend() -> str | None:
    if _custom_stt_engine() is not None:
        return "custom-local"
    if _openai_stt_config() is not None:
        return "openai-compat"
    if _whisper_cli() is not None:
        return "whisper-cli"
    return None


def _tts_backend() -> str | None:
    if _openai_tts_config() is not None:
        return "openai-compat"
    if shutil.which("say") and (shutil.which("ffmpeg") or shutil.which("afconvert")):
        return "macos-say"
    return None


@router.get("/dictation")
async def dictation_status(user: User = CurrentUser):
    stt = _stt_backend()
    tts = _tts_backend()
    return {
        "local": stt is not None,
        "stt_backend": stt,
        "tts": tts is not None,
        "tts_backend": tts,
    }


@router.post("/dictation")
async def transcribe(audio: UploadFile = File(...), user: User = CurrentUser):
    backend = _stt_backend()
    if backend is None:
        raise HTTPException(503, "语音转写未启用（未检测到本地 whisper 或 OpenAI 兼容语音密钥）")
    ctype = (audio.content_type or "audio/webm").split(";", 1)[0].strip().lower()
    if ctype and ctype not in ALLOWED_AUDIO and ctype != "application/octet-stream":
        raise HTTPException(415, f"不支持的音频格式：{ctype}")
    data = await audio.read(MAX_AUDIO_BYTES + 1)
    if not data:
        raise HTTPException(400, "没有收到音频")
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "这段录音太长，请分段输入")
    if _slot.locked():
        raise HTTPException(409, "上一段录音仍在转写")

    async with _slot:
        if backend == "openai-compat":
            base, key, model = _openai_stt_config()  # type: ignore[misc]
            ext = Path(audio.filename or "audio.webm").suffix or ".webm"
            async with httpx.AsyncClient(timeout=45.0) as client:
                resp = await client.post(
                    f"{base}/audio/transcriptions",
                    headers={"Authorization": f"Bearer {key}"},
                    data={"model": model, "language": "zh"},
                    files={"file": (f"recording{ext}", data, ctype or "audio/webm")},
                )
            if resp.status_code >= 400:
                raise HTTPException(502, f"云端转写失败（HTTP {resp.status_code}）")
            payload = resp.json()
            return {"text": str(payload.get("text") or "").strip(), "backend": backend}

        with TemporaryDirectory(prefix="orca-dictation-") as temporary:
            ext = Path(audio.filename or "recording.webm").suffix or ".webm"
            recording = Path(temporary) / f"recording{ext}"
            recording.write_bytes(data)
            target = recording
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg and ext.lower() not in {".wav"}:
                wav = Path(temporary) / "recording.wav"
                conv = await asyncio.create_subprocess_exec(
                    ffmpeg, "-y", "-i", str(recording), "-ar", "16000", "-ac", "1", str(wav),
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    await asyncio.wait_for(conv.wait(), timeout=20)
                except TimeoutError:
                    conv.kill()
                if wav.is_file() and wav.stat().st_size > 0:
                    target = wav

            if backend == "custom-local":
                binary, weights = _custom_stt_engine()  # type: ignore[misc]
                cmd = [
                    str(binary), str(target), "--model", str(weights), "--language", "zh",
                    "--device", "cpu", "--fp16", "False", "--threads", "4",
                    "--temperature", "0", "--output_format", "txt", "--output_dir", temporary,
                ]
            else:
                whisper_bin = _whisper_cli()
                assert whisper_bin is not None
                whisper_model = os.environ.get("OPENMUSE_WHISPER_MODEL", "base")
                cmd = [
                    str(whisper_bin), str(target), "--model", whisper_model, "--language", "zh",
                    "--fp16", "False", "--output_format", "txt", "--output_dir", temporary,
                ]
            process = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(process.wait(), timeout=60)
            except TimeoutError:
                raise HTTPException(504, "本地转写超时") from None
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            result = target.with_suffix(".txt")
            if process.returncode or not result.is_file():
                raise HTTPException(502, "本地转写失败")
            return {"text": result.read_text(encoding="utf-8").strip(), "backend": backend}


class TtsIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    voice: str = Field(default="Tingting", max_length=40)
    rate: int = Field(default=195, ge=110, le=320)


@router.post("/voice/tts")
async def synthesize_speech(body: TtsIn, user: User = CurrentUser):
    """Synthesize natural speech (MP3) for desktop & mobile voice replies."""
    backend = _tts_backend()
    if backend is None:
        raise HTTPException(503, "语音合成未启用")
    clean_text = " ".join(body.text.split())[:2000]
    if not clean_text:
        raise HTTPException(400, "文本为空")

    async with _tts_slot:
        if backend == "openai-compat":
            base, key, model = _openai_tts_config()  # type: ignore[misc]
            voice = body.voice if body.voice in {"alloy", "echo", "fable", "onyx", "nova", "shimmer"} else "nova"
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{base}/audio/speech",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"model": model, "voice": voice, "input": clean_text, "response_format": "mp3"},
                )
            if resp.status_code >= 400:
                raise HTTPException(502, f"云端语音合成失败（HTTP {resp.status_code}）")
            return Response(content=resp.content, media_type="audio/mpeg")

        with TemporaryDirectory(prefix="orca-tts-") as temporary:
            aiff = Path(temporary) / "reply.aiff"
            mp3 = Path(temporary) / "reply.mp3"
            safe_voice = "".join(ch for ch in body.voice if ch.isalnum() or ch in {" ", "-", "_"})[:32] or "Tingting"
            proc = await asyncio.create_subprocess_exec(
                "say", "-v", safe_voice, "-r", str(body.rate), "-o", str(aiff), clean_text,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=25)
            if proc.returncode != 0 or not aiff.is_file():
                # Retry once with default system voice in case requested voice isn't installed
                proc = await asyncio.create_subprocess_exec(
                    "say", "-r", str(body.rate), "-o", str(aiff), clean_text,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(proc.wait(), timeout=25)
            if proc.returncode != 0 or not aiff.is_file():
                raise HTTPException(502, "本机语音合成失败")

            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg:
                enc = await asyncio.create_subprocess_exec(
                    ffmpeg, "-y", "-i", str(aiff), "-codec:a", "libmp3lame", "-qscale:a", "4", str(mp3),
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(enc.wait(), timeout=20)
                if mp3.is_file() and mp3.stat().st_size > 0:
                    return Response(content=mp3.read_bytes(), media_type="audio/mpeg")
            return Response(content=aiff.read_bytes(), media_type="audio/aiff")
