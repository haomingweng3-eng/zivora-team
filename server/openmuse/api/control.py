from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from work_agent_sdk import BrowserService

from openmuse.api.common import open_session, own_chat, utility_chat
from openmuse.auth import CurrentUser, websocket_user
from openmuse.db import User
from openmuse.nodes import device_snapshot, online
from openmuse.state import app_state


logger = logging.getLogger("openmuse")
router = APIRouter()

POINTER = {"left_click", "double_click", "right_click", "mouse_move"}
ACTIONS = POINTER | {"left_click_drag", "scroll", "type", "key", "navigate"}


class LiveViewError(Exception):
    pass


def _browser_args(action: str, message: dict[str, Any]) -> dict[str, Any]:
    if action == "left_click_drag":
        return {
            "from": {"type": "coordinate", "x": int(message["startX"]), "y": int(message["startY"])},
            "target": {"type": "coordinate", "x": int(message["x"]), "y": int(message["y"])},
        }
    if action in POINTER:
        return {"target": {"type": "coordinate", "x": int(message["x"]), "y": int(message["y"])}}
    if action == "scroll":
        return {
            "target": {"type": "coordinate", "x": int(message["x"]), "y": int(message["y"])},
            "scroll_direction": str(message.get("direction") or "down"),
            "scroll_amount": max(1, min(int(message.get("amount") or 3), 10)),
        }
    if action == "navigate":
        return {"url": str(message["url"])[:2000]}
    return {"text": str(message.get("text") or "")[:2000]}


def _computer_args(action: str, message: dict[str, Any]) -> dict[str, Any]:
    if action == "left_click_drag":
        return {
            "start_coordinate": [int(message["startX"]), int(message["startY"])],
            "coordinate": [int(message["x"]), int(message["y"])],
        }
    if action in POINTER:
        return {"coordinate": [int(message["x"]), int(message["y"])]}
    if action == "scroll":
        return {
            "coordinate": [int(message["x"]), int(message["y"])],
            "scroll_direction": str(message.get("direction") or "down"),
            "scroll_amount": max(1, min(int(message.get("amount") or 3), 10)),
        }
    return {"text": str(message.get("text") or "")[:2000]}


@router.get("/api/control/status/{chat_id}")
async def browser_status(chat_id: str, user: User = CurrentUser):
    chat = own_chat(user, chat_id)
    runner = app_state().runner
    assert runner is not None
    available = (await device_snapshot(user))["capabilities"]["browser"]
    attached = available and runner.service(BrowserService).attached(chat.id)
    return {"available": available, "browser": "attached" if attached else "idle" if available else "unavailable"}


@router.post("/api/control/wake/{chat_id}")
async def wake_browser(chat_id: str, user: User = CurrentUser):
    chat = own_chat(user, chat_id)
    if not (await browser_status(chat_id, user))["available"]:
        raise HTTPException(409, "工作电脑浏览器当前不可用。")
    session = await open_session(chat)
    resource = await session.browser()
    if resource is None:
        raise HTTPException(409, "该对话没有配置工作浏览器。")
    try:
        async with asyncio.timeout(38):
            context = await resource.browser_context()
            await context.tab(resource.owner)
    except Exception as error:
        raise HTTPException(503, "工作浏览器暂时打不开，请重试。") from error
    return {"ok": True}


@router.websocket("/api/control")
async def control(websocket: WebSocket):
    user = await websocket_user(websocket)
    if user is None:
        await websocket.close(code=4401)
        return

    params = websocket.query_params
    target = params.get("target")
    mode = params.get("mode", "control")
    watching = mode == "watch"
    if mode not in ("control", "watch"):
        await websocket.close(code=4400)
        return
    if target not in ("computer", "browser"):
        await websocket.close(code=4400)
        return

    state = app_state()
    runner = state.runner
    assert runner is not None
    chat_id = params.get("chat_id")
    if watching and not chat_id:
        await websocket.close(code=4400)
        return
    chat = state.db.chat(chat_id) if chat_id else await utility_chat(user)
    if chat is None or chat.user_id != user.id:
        await websocket.close(code=4404)
        return

    session = await runner.session(chat.id)
    work_id = params.get("work_id")
    request_id = None if watching else params.get("request_id")
    takeover = None
    if request_id:
        pending = {item.id: item for item in await session.pending()}
        request = pending.get(request_id)
        if request is None or request.type != "Takeover" or request.data.get("target") != target:
            await websocket.close(code=4409)
            return
        if work_id is not None and work_id != request.session_id:
            await websocket.close(code=4409)
            return
        work_id = request.session_id
        takeover = request
    elif target == "browser":
        # The conversation is the UI container, but its pending handoff can
        # belong to the background worker that opened the page.
        candidates = [
            item for item in await session.pending()
            if item.type == "Takeover" and item.data.get("target") == target
            and (work_id is None or item.session_id == work_id)
        ]
        takeover = max(candidates, key=lambda item: item.created_at, default=None)
        if takeover is not None:
            work_id = takeover.session_id

    viewed_session = session
    if work_id is not None and work_id != chat.id:
        viewed_session = next((child for child in await session.children() if child.id == work_id), None)
        if viewed_session is None:
            await websocket.close(code=4404)
            return
    elif work_id is None:
        async def has_resource(candidate) -> bool:
            try:
                resource = await (candidate.computer() if target == "computer" else candidate.browser())
                return resource is not None
            except Exception:
                return False

        if not await has_resource(viewed_session):
            for child in reversed(await session.children()):
                if await has_resource(child):
                    viewed_session = child
                    break

    await websocket.accept()
    snapshot = await device_snapshot(user)
    if not snapshot["capabilities"]["screen" if target == "computer" else "browser"]:
        reason = {"paused": "工作电脑已暂停。", "offline": "工作电脑离线。", "unpaired": "工作电脑尚未配对。"}.get(
            snapshot["connection"], "当前设备未开放屏幕。" if target == "computer" else "当前设备未开放浏览器。"
        )
        await websocket.send_json({"type": "closed", "reason": reason})
        await websocket.close()
        return

    resource = await (viewed_session.computer() if target == "computer" else viewed_session.browser())
    if resource is None:
        await websocket.send_json({"type": "closed", "reason": "Not available in this chat"})
        await websocket.close()
        return

    on_computer = target == "computer"
    to_args = _computer_args if on_computer else _browser_args
    finished = False

    async def push_frames() -> None:
        for attempt in range(2):
            try:
                await _push_frames()
                if on_computer:
                    return
                error = LiveViewError("工作电脑画面已断开。")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error = exc
            logger.info("Live view interrupted: %s", error)
            if on_computer or attempt or not online(user):
                reason = str(error) if isinstance(error, LiveViewError) else "工作电脑连接中断，请重试。"
                with contextlib.suppress(Exception):
                    await websocket.send_json({"type": "closed", "reason": reason, "retryable": watching and online(user)})
                    await websocket.close()
                return
            await websocket.send_json({"type": "phase", "phase": "reconnecting_browser"})
            await asyncio.sleep(0.4)

    async def open_tab() -> None:
        context = await resource.browser_context()
        tab = await context.tab(resource.owner)
        if takeover is None or tab.page.url != "about:blank":
            return
        previous_url = takeover.data.get("url") or ""
        previous = urlsplit(previous_url)
        if previous.scheme in {"https", "http"} and previous.hostname and not (
            previous.username or previous.password or previous.query
        ):
            # A Runner restart can discard tab ownership while preserving the
            # browser profile. Restore the pending page only when actually viewed.
            async with state.browser_handoff.agent_action(user.id, resource.owner) if watching else contextlib.nullcontext():
                if tab.page.url == "about:blank":
                    await resource.perform("navigate", {"url": previous_url, "tab_id": tab.id})

    async def _push_frames() -> None:
        last_meta = None
        last_cursor = None
        last_tab_id = None
        last_image = None
        if on_computer:
            frames = resource.watch(max_fps=3, max_size=(1280, 800))
        else:
            loop = asyncio.get_running_loop()
            started = loop.time()
            await websocket.send_json({"type": "phase", "phase": "opening_browser"})
            try:
                await asyncio.wait_for(open_tab(), 45)
            except TimeoutError:
                raise LiveViewError("The browser didn't start in time. Check the device log.") from None
            except Exception as error:
                logger.warning("Failed to launch browser: %s", error)
                raise LiveViewError("Couldn't start the browser on your computer. Check the device log.") from None
            await websocket.send_json({
                "type": "phase", "phase": "waiting_for_frame", "startup_ms": round((loop.time() - started) * 1000),
            })
            frames = resource.watch(
                # Same-tab viewers share the first screencast, including across handoff.
                max_size=(1440, 900), quality=82, max_fps=6,
            )
        frames = frames.__aiter__()
        first = True
        while True:
            try:
                # CDP emits only when the page changes. After the first frame,
                # browser.follow monitors the actual transport and tab lifecycle.
                timeout = 30 if first else (120 if on_computer else None)
                frame = await asyncio.wait_for(frames.__anext__(), timeout)
            except StopAsyncIteration:
                return
            except TimeoutError:
                raise LiveViewError("No picture from your computer. Try again.") from None
            first = False
            if on_computer:
                meta = {
                    "type": "frame",
                    "width": frame.width,
                    "height": frame.height,
                    "coord_width": frame.real_width,
                    "coord_height": frame.real_height,
                }
            else:
                meta = {
                    "type": "frame",
                    "width": frame.width,
                    "height": frame.height,
                    "coord_width": frame.viewport_width,
                    "coord_height": frame.viewport_height,
                    "url": frame.url,
                    "title": frame.title,
                }
            if meta != last_meta:
                await websocket.send_json(meta)
                last_meta = meta
            if not on_computer:
                if frame.cursor != last_cursor or frame.tab_id != last_tab_id:
                    cursor = frame.cursor
                    if cursor is None:
                        await websocket.send_json({"type": "cursor", "visible": False})
                    else:
                        x, y, seq, clicks = cursor
                        await websocket.send_json({"type": "cursor", "x": x, "y": y, "seq": seq, "clicks": clicks})
                    last_cursor, last_tab_id = cursor, frame.tab_id
                if frame.image is last_image:
                    continue
                last_image = frame.image
            await websocket.send_bytes(frame.image)

    pushing: asyncio.Task | None = None
    browser_claimed = False
    try:
        if not on_computer and not watching:
            browser_claimed = await state.browser_handoff.claim(user.id)
            if not browser_claimed:
                await websocket.send_json({"type": "closed", "reason": "浏览器正在由另一个客户端接管"})
                await websocket.close()
                return
        if on_computer and not watching:
            # Hold until the user hands back; a dropped connection releases it below.
            await resource.take_control(timeout=1800)
        pushing = asyncio.create_task(push_frames())
        while True:
            message = await websocket.receive_json()
            kind = message.get("type")
            if kind == "done":
                finished = True
                break
            if kind == "ping":
                if on_computer and not watching:
                    await resource.keep_control()
                # A static page may produce no new image for minutes.
                await websocket.send_json({"type": "pong"})
                continue
            if kind != "input":
                continue
            if watching:
                await websocket.send_json({"type": "error", "message": "当前为只读画面，请进入接管后操作"})
                continue
            action = str(message.get("action"))
            if action not in ACTIONS or (on_computer and action == "navigate"):
                await websocket.send_json({"type": "error", "message": f"Unsupported action: {action}"})
                continue
            try:
                await resource.user_input(action, to_args(action, message))
            except (KeyError, TypeError, ValueError) as error:
                await websocket.send_json({"type": "error", "message": f"Invalid input: {error}"})
            except PermissionError as error:
                await websocket.send_json({"type": "error", "message": str(error)})
            except Exception as error:
                logger.info("User action failed: %s", error)
                await websocket.send_json({"type": "error", "message": "That didn't work. Try again."})
    except WebSocketDisconnect:
        pass
    except Exception as error:
        logger.warning("Takeover connection error: %s", error)
        with contextlib.suppress(Exception):
            await websocket.send_json({"type": "closed", "reason": "Lost connection to your computer"})
    finally:
        if browser_claimed:
            state.browser_handoff.release(user.id)
        if pushing is not None:
            pushing.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await pushing
        if on_computer and not watching:
            with contextlib.suppress(Exception):
                await resource.release_control()

    if finished and request_id and not watching:
        try:
            await session.answer(request_id, {"done": True}).queued()
            await websocket.send_json({"type": "handed_back"})
        except Exception:
            logger.info("Handoff no longer pending or client disconnected", exc_info=True)
    with contextlib.suppress(Exception):
        await websocket.close()
