"""Multimodal image generation tool (OpenAI-compatible API + clean local Pillow visual poster fallback)."""
from __future__ import annotations

import base64
import io
import os
import textwrap
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx
from pydantic import Field
from work_agent_sdk import CustomMessage, ToolError, tool

from openmuse import cards
from openmuse.files import save_upload
from openmuse.state import app_state


async def _resolve_user_id(ctx: Any) -> int:
    chat = app_state().db.chat(ctx.root_id)
    if chat is None:
        raise ToolError("当前对话未绑定用户。", code="no_user")
    return chat.user_id


def _load_font(size: int):
    from PIL import ImageFont

    for path in (
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/Helvetica.ttc",
    ):
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _render_local_poster(
    title: str,
    subtitle: str,
    prompt: str,
    *,
    size: tuple[int, int] = (1280, 720),
    style: str = "ocean",
) -> bytes:
    """Render a crisp, minimal Zivora visual poster/card via Pillow when no cloud image API key is set."""
    from PIL import Image, ImageDraw

    palettes = {
        "ocean": ((12, 22, 34), (16, 62, 76), (56, 189, 178), (242, 247, 250)),
        "light": ((248, 249, 251), (229, 236, 244), (0, 104, 97), (18, 24, 33)),
        "warm": ((26, 20, 18), (74, 42, 30), (245, 158, 11), (252, 246, 238)),
        "minimal": ((16, 16, 20), (34, 36, 44), (148, 163, 184), (244, 245, 247)),
    }
    bg_top, bg_bot, accent, fg = palettes.get(style, palettes["ocean"])
    w, h = size
    img = Image.new("RGB", (w, h), bg_top)
    draw = ImageDraw.Draw(img)

    # Smooth vertical gradient
    for y in range(h):
        ratio = y / max(1, h - 1)
        r = int(bg_top[0] + (bg_bot[0] - bg_top[0]) * ratio)
        g = int(bg_top[1] + (bg_bot[1] - bg_top[1]) * ratio)
        b = int(bg_top[2] + (bg_bot[2] - bg_top[2]) * ratio)
        draw.line([(0, y), (w, y)], fill=(r, g, b))

    # Subtle geometric glow circles
    draw.ellipse((w - 380, -120, w + 120, 380), outline=accent, width=3)
    draw.ellipse((w - 300, -40, w + 40, 300), outline=accent, width=1)
    draw.rounded_rectangle((72, 68, 186, 102), radius=17, fill=accent)

    font_tag = _load_font(20)
    font_title = _load_font(54)
    font_sub = _load_font(28)
    font_body = _load_font(22)

    draw.text((92, 74), "ZIVORA", fill=bg_top, font=font_tag)

    y_cursor = 148
    heading = (title or prompt[:36]).strip()
    for line in textwrap.wrap(heading, width=18)[:3]:
        draw.text((72, y_cursor), line, fill=fg, font=font_title)
        y_cursor += 70

    if subtitle.strip():
        y_cursor += 12
        for line in textwrap.wrap(subtitle.strip(), width=34)[:3]:
            draw.text((72, y_cursor), line, fill=accent, font=font_sub)
            y_cursor += 42

    y_cursor += 24
    draw.line([(72, y_cursor), (w - 72, y_cursor)], fill=accent, width=2)
    y_cursor += 28
    for line in textwrap.wrap(prompt.strip(), width=44)[:6]:
        draw.text((72, y_cursor), line, fill=fg, font=font_body)
        y_cursor += 36

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


@tool(
    description=(
        "Generate an image or visual poster PNG and attach it inline in the chat and Library. "
        "Uses OpenAI-compatible /images/generations when OPENMUSE_IMAGE_API_KEY or OPENAI_API_KEY is configured; "
        "otherwise falls back cleanly to a local high-craft visual poster card and states the rendering mode transparently."
    ),
)
async def generate_image(
    ctx,
    prompt: Annotated[str, Field(description="Visual description of the image or poster to create", min_length=2, max_length=1200)],
    title: Annotated[str, Field(description="Optional concise title for poster/card mode", max_length=80)] = "",
    subtitle: Annotated[str, Field(description="Optional subtitle or key highlight", max_length=140)] = "",
    aspect_ratio: Annotated[Literal["16:9", "1:1", "4:3"], Field(description="Image aspect ratio")] = "16:9",
    style: Annotated[Literal["ocean", "light", "warm", "minimal"], Field(description="Visual palette style for poster mode")] = "ocean",
) -> str:
    user_id = await _resolve_user_id(ctx)
    key = (os.environ.get("OPENMUSE_IMAGE_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    base = (os.environ.get("OPENMUSE_IMAGE_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    model = (os.environ.get("OPENMUSE_IMAGE_MODEL") or "gpt-image-1").strip()

    dims_map = {"16:9": (1280, 720), "1:1": (1024, 1024), "4:3": (1200, 900)}
    api_size_map = {"16:9": "1536x1024", "1:1": "1024x1024", "4:3": "1536x1024"}
    png_bytes: bytes | None = None
    mode_label = "本地视觉图卡渲染"

    if key:
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    f"{base}/images/generations",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"model": model, "prompt": prompt, "size": api_size_map[aspect_ratio], "n": 1},
                )
            if resp.status_code < 400:
                item = (resp.json().get("data") or [{}])[0]
                if item.get("b64_json"):
                    png_bytes = base64.b64decode(item["b64_json"])
                    mode_label = f"云端文生图 ({model})"
                elif item.get("url"):
                    async with httpx.AsyncClient(timeout=30.0) as client:
                        dl = await client.get(item["url"])
                        if dl.status_code < 400 and dl.content:
                            png_bytes = dl.content
                            mode_label = f"云端文生图 ({model})"
        except Exception:
            png_bytes = None

    if png_bytes is None:
        png_bytes = _render_local_poster(
            title=title or prompt[:32],
            subtitle=subtitle,
            prompt=prompt,
            size=dims_map[aspect_ratio],
            style=style,
        )

    safe_name = "".join(ch for ch in (title or "zivora-visual") if ch.isalnum() or ch in {"-", "_", " "}).strip()[:36] or "zivora-visual"
    filename = f"{safe_name.replace(' ', '_')}.png"
    saved = save_upload(user_id, filename, png_bytes, chat_id=ctx.root_id, from_agent=True)
    url = f"/api/uploads/{saved['id']}"
    caption = f"{mode_label} · {filename}"
    card = cards.file_preview(
        artifact_id=saved["id"],
        name=saved["name"],
        mime="image/png",
        size=saved["size"],
        url=url,
        caption=caption,
    )
    await ctx.add_message(
        CustomMessage(
            "openmuse.file",
            data={**saved, "card": card, "caption": caption},
            for_model=f"Generated image attached: {filename} ({mode_label}).",
        )
    )
    if mode_label == "本地视觉图卡渲染":
        return (
            f"已生成视觉图卡「{filename}」并附在对话中（{mode_label}，artifact_id={saved['id']}）。"
            "如需真实扩散模型生图，配置 OPENMUSE_IMAGE_API_KEY 后会自动切换。"
        )
    return f"已生成图片「{filename}」并附在对话中（{mode_label}，artifact_id={saved['id']}）。"
