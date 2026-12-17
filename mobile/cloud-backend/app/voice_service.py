"""Speech I/O and resumable voice turns on the normal run engine."""
import asyncio
import base64
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException

from .runner import CloudRunManager


def spoken_summary(text: str) -> str:
    text = re.sub(r"\x60{3}[\s\S]*?\x60{3}", "代码详见对话。", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "链接见对话", text)
    text = " ".join(re.sub(r"[*_#>|~\x60]", " ", text).split())
    return text if len(text) <= 320 else text[:300] + "。其余内容请查看对话。"


def _windows_mp3(text: str) -> bytes:
    # Synthesize to memory only, never to the workstation's speakers.
    import lameenc
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    try:
        voice = win32com.client.Dispatch("SAPI.SpVoice")
        stream = win32com.client.Dispatch("SAPI.SpMemoryStream")
        stream.Format.Type = 18  # 16 kHz, 16-bit mono
        voice.AudioOutputStream = stream
        voice.Speak(text, 16)  # literal text
        encoder = lameenc.Encoder()
        encoder.set_channels(1)
        encoder.set_in_sample_rate(16000)
        encoder.set_bit_rate(64)
        return bytes(encoder.encode(bytes(stream.GetData())) + encoder.flush())
    finally:
        pythoncom.CoUninitialize()


def _api(config):
    root = config["base_url"].rstrip("/").removesuffix("/chat/completions")
    host = urlparse(root).hostname or ""
    domestic = host.endswith((".aliyuncs.com", ".deepseek.com", ".bigmodel.cn", ".moonshot.cn", ".volces.com"))
    return root, httpx.AsyncClient(timeout=3, trust_env=not domestic,
                                   headers={"Authorization": "Bearer " + config["api_key"]})


async def transcribe_audio(config, filename: str, data: bytes) -> str:
    mime = {".webm": "audio/webm", ".wav": "audio/wav", ".m4a": "audio/mp4",
            ".ogg": "audio/ogg", ".mp4": "audio/mp4"}.get(Path(filename).suffix.lower())
    if not mime or not data or not config["api_key"]:
        return ""
    root, client = _api(config)
    async with client:
        if "dashscope" in (urlparse(root).hostname or ""):
            url = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
            audio = {"type": "input_audio", "input_audio": {"data": url}}
            response = await client.post(root + "/chat/completions", json={
                "model": os.getenv("GROKBOT_ASR_MODEL", "qwen3-asr-flash"),
                "messages": [{"role": "user", "content": [audio]}], "stream": False,
            })
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"].strip()
        response = await client.post(root + "/audio/transcriptions",
                                     files={"file": (filename, data, mime)},
                                     data={"model": os.getenv("GROKBOT_ASR_MODEL", "whisper-1")})
        response.raise_for_status()
        return response.json()["text"].strip()


async def synthesize_speech(config, text: str, voice: str = "") -> bytes:
    provider = os.getenv("GROKBOT_TTS_PROVIDER", "edge")
    try:
        async with asyncio.timeout(5 if provider == "windows" else 2.5):
            if provider == "openai":
                root, client = _api(config)
                async with client:
                    reply = await client.post(root + "/audio/speech", json={
                        "model": os.getenv("GROKBOT_TTS_MODEL", "tts-1"), "voice": voice or "alloy",
                        "input": text, "response_format": "mp3",
                    })
                    reply.raise_for_status()
                    audio = reply.content
            elif provider == "windows":
                return await asyncio.to_thread(_windows_mp3, text)
            else:
                import edge_tts
                stream = edge_tts.Communicate(text, voice or "zh-CN-XiaoxiaoNeural",
                                              connect_timeout=2, receive_timeout=2)
                audio = b"".join([part["data"] async for part in stream.stream() if part["type"] == "audio"])
            if audio.startswith(b"ID3") or (len(audio) > 2 and audio[0] == 255 and audio[1] & 224 == 224):
                return audio
            raise ValueError("未收到有效 MP3")
    except Exception:
        if sys.platform == "win32" and provider != "windows":
            return await asyncio.wait_for(asyncio.to_thread(_windows_mp3, text), 2.5)
        raise


def turn_result(runner: CloudRunManager, run_id: str) -> dict:
    run = runner.db.get_run(run_id)
    if not run:
        raise HTTPException(404, "任务不存在")
    message = runner.db.run_message(run_id)
    return {"ok": run["status"] not in ("failed", "cancelled", "interrupted"),
            "status": run["status"], "run_id": run_id, "steps": run["steps"],
            "message_id": message["id"] if message else None,
            "summary": spoken_summary(message["content"]) if message else run["active_tool"]}


async def voice_turn(runner: CloudRunManager, thread_id: str, bot_id: str, text: str) -> dict:
    thread = runner.db.get_thread(thread_id)
    if not thread or thread["bot_id"] != bot_id or not runner.db.get_bot(bot_id):
        raise HTTPException(404, "对话与机器人不匹配")
    if not text.strip():
        raise HTTPException(422, "未听到语音")
    if runner.active_run_for_thread(thread_id):
        raise HTTPException(409, "当前对话仍有任务，请先返回对话处理")
    result = await runner.submit_user_message(thread_id, bot_id, text.strip(), voice=True)
    ctx = runner.active_run_for_thread(thread_id)
    if ctx and ctx.task:
        await asyncio.wait({ctx.task}, timeout=2.0)
    return {**turn_result(runner, result["run_id"]), "user_message_id": result["message"]["id"]}
