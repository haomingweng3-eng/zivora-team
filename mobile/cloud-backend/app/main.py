"""FastAPI Server for Zivora Persistent Cloud Computer (REST + SSE + WebSockets)."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import mimetypes
import os
import secrets
import shutil
import weakref
from fastapi import Request
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from .routines import AutomationCreateReq, routine_fields

from .browser_handoff import PersistentCloudBrowser
from .browser_use_bridge import BrowserUseBridge
from .config import CloudSettings
from .storage import cleanup, storage_summary
from .voice_service import synthesize_speech, transcribe_audio, voice_turn, turn_result
from .workspace import excerpt, preview, tree, workspace_path
from .db import ApprovalConflict, Database, short_id
from .desktop_control import DesktopController
from .dsh_bridge import DshBridge
from .mcp_hub import McpHub
from .maintenance import exclusive
from .planner import CloudModelPlanner
from .runner import CloudRunManager, EventBus, PhoneBridgeHub
from .scheduler import AutomationScheduler
from .schedule_parser import parse_schedule
from .tunnel_manager import RemoteTunnelManager


def _email_status(db: Database) -> str:
    if not all(db.get_setting(key, "").strip() for key in ("email_user", "email_pass")):
        return "unconfigured"
    return "verified" if db.get_setting("email_verified", "") == "true" else "configured"


class AppContainer:
    def __init__(self, settings: CloudSettings) -> None:
        self.settings = settings
        self.db = Database(settings.db_path)
        self.vault = self.db.vault
        self.vault.remember(settings.default_api_key)
        self.vault.remember(settings.api_token)
        self.browser = PersistentCloudBrowser(
            profile_dir=settings.browser_profile_dir,
            headless=settings.browser_headless,
            executable_path=settings.browser_executable,
        )
        self.desktop = DesktopController()
        self.event_bus = EventBus(self.db)
        self.phone_bridge = PhoneBridgeHub(self.db)
        self.planner = CloudModelPlanner(settings, self.db)
        self.mcp_hub = McpHub(settings.data_dir / "mcp_servers.json", settings.workspace_dir, self.vault, settings.timezone)
        self.browser_use = BrowserUseBridge(self.browser, self.planner)
        self.dsh_bridge = DshBridge(settings, self.planner, self.mcp_hub)
        self.tunnel = RemoteTunnelManager(settings.data_dir, settings.port, settings.api_token)
        self.vault.remember(self.tunnel.ensure_token())
        self.runner = CloudRunManager(
            settings=settings,
            db=self.db,
            browser=self.browser,
            desktop=self.desktop,
            planner=self.planner,
            event_bus=self.event_bus,
            phone_bridge=self.phone_bridge,
            mcp_hub=self.mcp_hub,
            browser_use=self.browser_use,
            dsh_bridge=self.dsh_bridge,
        )
        self.scheduler = AutomationScheduler(self.db, self.runner)


# ---------- Pydantic Request Models ----------

class ProfileReq(BaseModel):
    profile_name: str | None = None
    profile_avatar_text: str | None = None
    profile_subtitle: str | None = None


class BotOptions(BaseModel):
    memory: list[str] | None = None
    connected_apps: list[str] | None = None
    default_project_id: str | None = None
    auto_review: bool = True
    model_override: str = ""


class BotCreateReq(BotOptions):
    name: str
    shape: str = "circle"
    color: str = "#111111"
    eye_tilt: float = 0.0
    system_prompt: str = ""


class BotUpdateReq(BotOptions):
    name: str | None = None
    shape: str | None = None
    color: str | None = None
    eye_tilt: float | None = None
    system_prompt: str | None = None


class ThreadPatchReq(BaseModel):
    title: str | None = None
    pinned: bool | None = None
    archived: bool | None = None


class ThreadCreateReq(BaseModel):
    title: str = "新对话"
    bot_id: str = "bot-guide"
    phone_task_id: UUID | None = None


class VaultRequest(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    category: Literal["generic", "api_key", "mcp_secret", "email", "website"] | None = None
    host_or_scope: str | None = Field(None, max_length=256)
    username: str | None = Field(None, max_length=256)
    secret: str | None = Field(None, max_length=8192)
    notes: str | None = Field(None, max_length=1000)


class VaultBlindFillReq(BaseModel):
    bot_id: str = "bot-guide"
    thread_id: str = ""
    message_id: str = ""
    vault_id: str = ""
    name: str = Field("", max_length=100)
    host_or_scope: str = Field("", max_length=256)
    username: str = Field("", max_length=256)
    password: str = Field("", max_length=8192)
    save_to_vault: bool = True
    submit: bool = True
    resume_takeover: bool = True


class CaptureQrReq(BaseModel):
    bot_id: str = "bot-guide"
    thread_id: str = ""
    caption: str = "登录二维码（点开放大或保存到相册即可扫码）"


class SkillAction(BaseModel):
    version: int
    bot_id: str
    parameters: dict[str, str] = Field(default_factory=dict)


class SkillPatch(BaseModel):
    version: int | None = None
    parameters_hint: str | None = None
    name: str | None = Field(None, min_length=1, max_length=80)
    description: str | None = Field(None, max_length=1000)
    trigger_hints: str | None = Field(None, max_length=1000)
    steps_md: str | None = Field(None, max_length=50000)
    enabled: bool | None = None
    requires_approval: bool | None = None
    bot_ids: list[str] | None = None


class SkillCreate(SkillPatch):
    name: str = Field(min_length=1, max_length=80)
    steps_md: str = Field(min_length=1, max_length=50000)


class RecordingReq(BaseModel):
    thread_id: str | None = None
    name: str = Field(min_length=1, max_length=80)
    trace: list[dict[str, Any]] = Field(min_length=1, max_length=200)
    bot_ids: list[str] = Field(default_factory=list)


class SpeechReq(BaseModel):
    text: str = Field(min_length=1, max_length=1500)
    voice: str = Field("", max_length=100)


class VoiceTurnReq(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    thread_id: str
    bot_id: str


class MessageSendReq(BaseModel):
    text: str
    client_message_id: str | None = Field(default=None, min_length=1, max_length=128)
    attachments: list[str] = []


class EmailEditReq(BaseModel):
    revision: int
    to: str | None = None
    cc: str | None = None
    subject: str | None = None
    body: str | None = None
    attachment_paths: list[str] | None = None


class ApprovalResolveReq(BaseModel):
    revision: int | None = None
    decision: Literal["approved", "rejected"]
    note: str = ""


class ProjectPatchReq(BaseModel):
    name: str | None = Field(None, min_length=1)
    description: str | None = None
    color: str | None = None
    pinned_memory_md: str | None = None
    bot_ids: list[str] | None = None


class ArtifactPatchReq(BaseModel):
    name: str | None = Field(None, min_length=1)
    project_id: str | None = None


class RegisterReq(BaseModel):
    rel_path: str
    project_id: str | None = None


class ProjectThreadReq(BaseModel):
    bot_id: str | None = None
    title: str = "新对话"


class ProjectCreateReq(BaseModel):
    bot_ids: list[str] | None = None
    pinned_memory_md: str = ""
    name: str
    description: str = ""
    color: str = "#007AFF"


class ScheduleReq(BaseModel):
    schedule_label: str = ""
    schedule_cron: str = ""


class AutomationPatchReq(BaseModel):
    enabled: bool | None = None
    title: str | None = None
    schedule_cron: str | None = None
    schedule_label: str | None = None
    prompt: str | None = None
    notify_mode: Literal["always", "on_change"] | None = None


class MemoryCreateReq(BaseModel):
    fact: str
    scope: str = "global"
    scope_id: str = ""


class ConfigUpdateReq(BaseModel):
    ask_before_sensitive: bool | None = None
    notify_important_only: bool | None = None
    base_url: str | None = None
    model: str | None = None
    vision_model: str | None = None
    api_key: str | None = None
    shell_approval: bool | None = None
    browser_engine: str | None = None
    agent_engine: str | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    email_user: str | None = None
    email_pass: str | None = None


class McpServerUpsertReq(BaseModel):
    id: str | None = None
    name: str
    description: str = ""
    category: str = "扩展工具"
    transport: str = "stdio"  # "stdio" | "streamable-http"
    command: str = ""
    args: list[str] = []
    url: str = ""
    headers: dict[str, str] = {}
    env: dict[str, str] = {}
    enabled: bool = True


class McpToggleReq(BaseModel):
    enabled: bool


def create_app(settings: CloudSettings | None = None) -> FastAPI:
    cfg = settings or CloudSettings.from_env()
    with exclusive(cfg.data_dir):
        container = AppContainer(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        with exclusive(cfg.data_dir):
            async with running():
                yield

    @asynccontextmanager
    async def running():
        container.db.mark_interrupted_runs_on_startup()
        with contextlib.suppress(OSError, ValueError):
            await asyncio.to_thread(skills.sync)
        await asyncio.to_thread(container.db.reindex_all)
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            status = await asyncio.to_thread(container.tunnel.status)
            print("Pair (LAN, 5 min):", status["lan_pairing_code"], flush=True)
        container.scheduler.start()
        warmup_task = asyncio.create_task(container.mcp_hub.warmup_enabled())
        tunnel_boot_task: asyncio.Task[Any] | None = None
        if os.environ.get("GROKBOT_AUTO_TUNNEL", "").lower() in ("1", "true", "yes"):
            async def _auto_tunnel():
                res = await container.tunnel.start_cloudflare_tunnel(wait_timeout=30.0)
                if res.get("ok"):
                    print("\n" + "=" * 62)
                    print("  [5G 远程穿透已就绪] 出门用 5G 也能安全直连这台电脑！")
                    print(f"  公网 HTTPS : {res.get('public_url')}")
                    print(f"  一键配对码 : {res.get('pairing_code')}")
                    print("  (在手机 App 设置页粘贴「一键配对码」即可自动填入并连接)")
                    print("=" * 62 + "\n", flush=True)
                else:
                    print(f"\n[5G 远程穿透启动失败] {res.get('error')}\n", flush=True)

            tunnel_boot_task = asyncio.create_task(_auto_tunnel())
        try:
            yield
        finally:
            if tunnel_boot_task is not None:
                tunnel_boot_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await tunnel_boot_task
            await container.tunnel.stop()
            warmup_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await warmup_task
            await container.scheduler.stop()
            await container.runner.playbooks.close()
            await container.browser.shutdown()
            container.db.close()

    app = FastAPI(title="Zivora Persistent Cloud Computer", version="1.0.0", lifespan=lifespan)
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    sockets = weakref.WeakKeyDictionary()

    def valid(supplied):
        return bool(supplied) and (secrets.compare_digest(supplied.encode(), container.tunnel.active_token.encode())
                                   or bool(container.db.device_for(supplied)))

    def check_auth(request: Request) -> str:
        auth = request.headers.get("authorization", "")
        supplied = auth[7:].strip() if auth.lower().startswith("bearer ") else request.query_params.get("token", "")
        if not valid(supplied):
            raise HTTPException(401, "Invalid API token")
        return supplied

    @app.post("/api/pair")
    async def pair(payload: dict):
        device = str(payload.get("device_id") or "").strip()
        if not 0 < len(device) <= 128 or not container.tunnel.redeem(str(payload.get("code"))):
            raise HTTPException(401, "配对码无效或已过期，请重新获取")
        token = secrets.token_urlsafe(32)
        container.db.register_device(token, device)
        return {"token": token}

    @app.post("/api/devices/reset")
    async def reset_devices(current: str = Depends(check_auth)):
        container.tunnel.reset_codes()
        container.db.reset_devices(current)
        for socket, credential in list(sockets.items()):
            if not valid(credential):
                container.phone_bridge.unregister(socket)
                with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                    await socket.close(code=4401)
        return {"ok": True}

    @app.get("/api/attention", dependencies=[Depends(check_auth)])
    def attention():
        return container.db.attention()

    @app.post("/api/notifications/{nid}/read", dependencies=[Depends(check_auth)])
    def mark_read(nid: str):
        container.db.read_notification(nid)
        return {"ok": True}

    # ---------- Health & Bootstrap ----------

    @app.get("/api/diagnostics", dependencies=[Depends(check_auth)])
    async def diagnostics():
        from .diagnostics import run_checks
        return await run_checks(container)

    @app.get("/api/health", dependencies=[Depends(check_auth)])
    async def health():
        llm = container.planner.current_config()
        servers = container.mcp_hub.list_servers()
        enabled_mcp = [s for s in servers if s["enabled"]]
        return {
            "ok": True,
            "service": "grokbot-cloud-computer",
            "has_api_key": bool(llm["api_key"]),
            "model": llm["model"],
            "vision_model": llm["vision_model"],
            "browser_engine": container.db.get_setting("browser_engine", "browser_use"),
            "browser_use_available": container.browser_use.is_available(),
            "agent_engine": container.db.get_setting("agent_engine", "native_mcp"),
            "dsh": container.dsh_bridge.status(),
            "tunnel": container.tunnel.status(pairing=False),
            "mcp_enabled_count": len(enabled_mcp),
            "mcp_tools_count": sum(s["tool_count"] for s in enabled_mcp),
            "browser": container.browser.status_summary(),
            "phone_connected": container.phone_bridge.connected_count > 0,
            "workspace": str(cfg.workspace_dir),
        }

    def bot_details(bot):
        memories = [m for m in container.db.list_memories("bot", bot["id"]) if m["scope"] == "bot"]
        return {**bot, "auto_review": bool(bot["auto_review"]), "memories": memories,
                "memory": [m["fact"] for m in memories], "connected_apps": json.loads(bot["connected_apps_json"])}

    @app.get("/api/profile", dependencies=[Depends(check_auth)])
    def get_profile():
        name = container.db.get_setting("profile_name") or "个人工作站"
        subtitle = container.db.get_setting("profile_subtitle", "Zivora")
        return {"profile_name": name,
                "profile_avatar_text": container.db.get_setting("profile_avatar_text") or name[:2],
                "profile_subtitle": "Zivora" if subtitle == "Grok Bot" else subtitle}

    @app.put("/api/profile", dependencies=[Depends(check_auth)])
    def put_profile(req: ProfileReq):
        for key, value in req.model_dump(exclude_none=True).items():
            container.db.set_setting(key, value.strip())
        return get_profile()

    @app.get("/api/system/storage", dependencies=[Depends(check_auth)])
    def get_storage():
        return storage_summary(cfg)

    @app.post("/api/system/cleanup", dependencies=[Depends(check_auth)])
    def cleanup_storage():
        return cleanup(cfg, container.db)

    def policies():
        return {key: container.db.get_setting(key, "true") == "true"
                for key in ("ask_before_sensitive", "notify_important_only")}

    @app.get("/api/bootstrap", dependencies=[Depends(check_auth)])
    async def bootstrap(view: str = "full"):
        if view == "summary":
            result = container.db.summary()
            for run in result["active_runs"]:
                ctx = container.runner.active_run_for_thread(run["thread_id"])
                run["partial"] = ctx.partial[-1000:] if ctx else ""
            ids = {t["bot_id"]: t["id"] for t in result["threads"] if t["kind"] == "bot"}
            keys = ("id", "name", "shape", "color", "eye_tilt", "status", "status_text", "updated_at", "is_primary")
            bots = [{**{k: b.get(k) for k in keys}, "thread_id": ids.get(b["id"])}
                    for b in container.db.list_bots()]
            return {**result, "bots": bots, "profile": get_profile()}
        storage = await asyncio.to_thread(get_storage)
        seq = container.db.last_event_seq()
        active_runs = container.db.active_runs()
        for run in active_runs:
            ctx = container.runner.active_run_for_thread(run["thread_id"])
            run["partial"] = ctx.partial if ctx else ""
        bots = [bot_details(b) for b in container.db.list_bots()]
        messages_by_bot: dict[str, list[dict[str, Any]]] = {}
        for b in bots:
            th = container.db.ensure_bot_thread(b["id"])
            b["thread_id"] = th["id"]
            messages_by_bot[b["id"]] = container.db.list_messages(th["id"], limit=80)

        quick_threads = container.db.list_threads(kind="quick")
        project_threads = container.db.list_threads(kind="project")
        for qt in quick_threads + project_threads:
            qt["messages"] = container.db.list_messages(qt["id"], limit=60)

        llm = container.planner.current_config()
        return {
            "bots": bots,
            "storage": storage,
            "profile": get_profile(),
            "messages_by_bot": messages_by_bot,
            "quick_threads": quick_threads,
            "project_threads": project_threads,
            "active_runs": active_runs,
            "last_seq": seq,
            "projects": container.db.list_projects(),
            "artifacts": container.db.list_artifacts(limit=100),
            "automations": container.db.list_automations(),
            "memories": container.db.list_memories(),
            "pending_approvals": container.db.list_pending_approvals(),
            "computer": container.browser.status_summary(),
            "mcp_servers": container.mcp_hub.list_servers(),
            "config": {
                "base_url": llm["base_url"],
                "model": llm["model"],
                "vision_model": llm["vision_model"],
                "has_api_key": bool(llm["api_key"]),
                **policies(),
                "shell_approval": container.db.get_setting("shell_approval", str(cfg.shell_approval_default).lower()) == "true",
                "browser_engine": container.db.get_setting("browser_engine", "browser_use"),
                "browser_use_available": container.browser_use.is_available(),
                "agent_engine": container.db.get_setting("agent_engine", "native_mcp"),
                "dsh_installed": container.dsh_bridge.status()["installed"],
                "email_status": _email_status(container.db),
                "email_configured": _email_status(container.db) != "unconfigured",
            },
        }

    # ---------- Config ----------

    @app.get("/api/config", dependencies=[Depends(check_auth)])
    async def get_config():
        llm = container.planner.current_config()
        return {
            "base_url": llm["base_url"],
            "model": llm["model"],
            "vision_model": llm["vision_model"],
            "has_api_key": bool(llm["api_key"]),
            **policies(),
            "shell_approval": container.db.get_setting("shell_approval", str(cfg.shell_approval_default).lower()) == "true",
            "browser_engine": container.db.get_setting("browser_engine", "browser_use"),
            "browser_use_available": container.browser_use.is_available(),
            "agent_engine": container.db.get_setting("agent_engine", "native_mcp"),
            "dsh_installed": container.dsh_bridge.status()["installed"],
            "tunnel": container.tunnel.status(pairing=False),
            "imap_host": container.db.get_setting("imap_host", ""),
            "smtp_host": container.db.get_setting("smtp_host", ""),
            "email_user": container.db.get_setting("email_user", ""),
            "email_status": _email_status(container.db),
            "email_configured": _email_status(container.db) != "unconfigured",
        }

    @app.put("/api/config", dependencies=[Depends(check_auth)])
    async def update_config(req: ConfigUpdateReq):
        if req.base_url is not None and req.base_url.strip():
            container.db.set_setting("llm_base_url", req.base_url.strip())
        if req.model is not None and req.model.strip():
            container.db.set_setting("llm_model", req.model.strip())
        if req.vision_model is not None and req.vision_model.strip():
            container.db.set_setting("llm_vision_model", req.vision_model.strip())
        if req.api_key is not None and req.api_key.strip():
            container.db.set_setting("llm_api_key", req.api_key.strip())
        for key in policies():
            value = getattr(req, key)
            if value is not None:
                container.db.set_setting(key, str(value).lower())
        if req.shell_approval is not None:
            container.db.set_setting("shell_approval", "true" if req.shell_approval else "false")
        if req.browser_engine is not None and req.browser_engine in ("browser_use", "builtin_cdp"):
            container.db.set_setting("browser_engine", req.browser_engine)
        if req.agent_engine is not None and req.agent_engine in ("native_mcp", "dsh"):
            container.db.set_setting("agent_engine", req.agent_engine)
        if any(getattr(req, key) is not None and str(getattr(req, key)).strip() != container.db.get_setting(key, "")
               for key in ("email_user", "imap_host", "smtp_host", "imap_port", "smtp_port")) or (req.email_pass or "").strip():
            container.db.set_setting("email_verified", "false")
        if req.imap_host is not None:
            container.db.set_setting("imap_host", req.imap_host.strip())
        if req.imap_port is not None:
            container.db.set_setting("imap_port", str(req.imap_port))
        if req.smtp_host is not None:
            container.db.set_setting("smtp_host", req.smtp_host.strip())
        if req.smtp_port is not None:
            container.db.set_setting("smtp_port", str(req.smtp_port))
        if req.email_user is not None:
            if req.email_user.strip() != container.db.get_setting("email_user", ""):
                container.db.set_setting("email_pass", "")
            container.db.set_setting("email_user", req.email_user.strip())
        if req.email_pass is not None and req.email_pass.strip():
            container.db.set_setting("email_pass", req.email_pass.strip())
        return await get_config()

    # ---------- Bots & Threads ----------

    @app.get("/api/bots", dependencies=[Depends(check_auth)])
    async def list_bots():
        return {"bots": [bot_details(b) for b in container.db.list_bots()]}

    @app.post("/api/bots", dependencies=[Depends(check_auth)])
    async def create_bot(req: BotCreateReq):
        bot = container.db.create_bot(**req.model_dump())
        bot["thread_id"] = f"thread-{bot['id']}"
        return {"bot": bot_details(bot)}

    @app.patch("/api/bots/{bot_id}", dependencies=[Depends(check_auth)])
    async def patch_bot(bot_id: str, req: BotUpdateReq):
        bot = container.db.update_bot(bot_id, **req.model_dump(exclude_unset=True))
        if not bot:
            raise HTTPException(status_code=404, detail="Bot not found")
        return {"bot": bot_details(bot)}

    @app.delete("/api/bots/{bot_id}", dependencies=[Depends(check_auth)])
    async def delete_bot(bot_id: str):
        if any(run["bot_id"] == bot_id for run in container.db.active_runs()):
            raise HTTPException(409, "请先停止该机器人的任务")
        ok = container.db.delete_bot(bot_id)
        if not ok:
            raise HTTPException(status_code=400, detail="Cannot delete primary or unknown bot")
        return {"ok": True}

    @app.post("/api/threads", dependencies=[Depends(check_auth)])
    async def create_thread(req: ThreadCreateReq):
        if not container.db.get_bot(req.bot_id):
            raise HTTPException(404, "Bot not found")
        task_id = str(req.phone_task_id) if req.phone_task_id else None
        th = container.db.create_quick_thread(req.title, req.bot_id, phone_task_id=task_id)
        if th["bot_id"] != req.bot_id:
            raise HTTPException(409, "该任务已绑定另一位工作电脑助手")
        container.event_bus.publish(th["id"], "thread.updated", {"thread": th})
        return {"thread": th}

    @app.get("/api/search", dependencies=[Depends(check_auth)])
    def search(q: str = Query(max_length=256), limit: int = Query(30, ge=1, le=100)):
        return container.db.search_all(q, limit)

    @app.get("/api/usage", dependencies=[Depends(check_auth)])
    def usage(days: int = Query(30, ge=1, le=3650)):
        return container.db.get_usage_summary(days)

    @app.patch("/api/threads/{thread_id}", dependencies=[Depends(check_auth)])
    async def patch_thread(thread_id: str, req: ThreadPatchReq):
        thread = container.db.update_thread(thread_id, **req.model_dump())
        if not thread:
            raise HTTPException(404, "Thread not found")
        container.event_bus.publish(thread_id, "thread.updated", {"thread": thread})
        return {"thread": thread}

    @app.delete("/api/threads/{thread_id}", dependencies=[Depends(check_auth)])
    async def delete_thread(thread_id: str):
        if container.runner.active_run_for_thread(thread_id):
            raise HTTPException(409, "请先停止当前任务")
        if not container.db.delete_thread(thread_id):
            raise HTTPException(404, "Thread not found")
        container.event_bus.publish(thread_id, "thread.deleted", {})
        return {"ok": True}

    @app.post("/api/threads/{thread_id}/clear", dependencies=[Depends(check_auth)])
    async def clear_thread(thread_id: str, confirm: bool = False):
        if not confirm:
            raise HTTPException(400, "请明确确认清空对话")
        if not container.db.get_thread(thread_id):
            raise HTTPException(404, "Thread not found")
        if container.runner.active_run_for_thread(thread_id) or any(
            run["thread_id"] == thread_id for run in container.db.active_runs()
        ):
            raise HTTPException(409, "请先停止当前任务")
        container.db.clear_thread_messages(thread_id)
        return {"ok": True}

    @app.get("/api/threads/{thread_id}/messages", dependencies=[Depends(check_auth)])
    async def get_thread_messages(thread_id: str, full: bool = False, limit: int = Query(40, ge=1, le=120),
                                  before_ts: float | None = None, before_id: str | None = None,
                                  around_id: str | None = None, after_id: str | None = None):
        if full:
            return {"messages": container.db.list_messages(thread_id, limit=-1)}
        if before_ts is not None and not before_id or sum(map(bool, (before_id, around_id, after_id))) > 1:
            raise HTTPException(400, "消息游标参数无效")
        try:
            return container.db.page(thread_id, limit, before_ts, before_id or after_id, around_id, bool(after_id))
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/api/threads/{thread_id}/messages")
    async def send_message(thread_id: str, req: MessageSendReq, credential: str = Depends(check_auth)):
        th = container.db.get_thread(thread_id)
        if not th:
            if thread_id.startswith("thread-"):
                bot_id = thread_id[len("thread-") :]
                th = container.db.ensure_bot_thread(bot_id)
            else:
                raise HTTPException(status_code=404, detail="Thread not found")
        res = await container.runner.submit_user_message(
            thread_id=th["id"],
            bot_id=th["bot_id"],
            text=req.text,
            attachments=req.attachments,
            client_message_id=req.client_message_id,
            phone_device=container.db.device_for(credential),
        )
        return res

    @app.get("/api/threads/{thread_id}/submissions/{client_message_id}", dependencies=[Depends(check_auth)])
    def execution_receipt(thread_id: str, client_message_id: str):
        # Resolve the original submission, even if many newer messages exist or the
        # connection broke before the phone received the HTTP acknowledgement.
        rid = container.db.submission_run(thread_id, client_message_id)
        if not rid:
            return {"accepted": False}
        run = container.db.get_run(rid)
        if not run or run["thread_id"] != thread_id:
            raise HTTPException(409, "已提交，暂时无法核实原执行结果")
        status = run["status"]
        result = {"accepted": True, "run_id": rid, "thread_id": thread_id, "status": status,
                  "outcome": run["outcome"], "reason": run["reason_code"]}
        if status == "completed":
            message = container.db.run_message(rid)
            if message:
                result["message"] = {"id": message["id"], "content": message["content"],
                                     "attachments": message["meta"].get("attachments", [])}
        return result

    @app.post("/api/runs/{run_id}/cancel", dependencies=[Depends(check_auth)])
    async def cancel_run(run_id: str):
        ok = await container.runner.cancel_run(run_id)
        return {"ok": ok, "run_id": run_id}

    @app.get("/api/vault", dependencies=[Depends(check_auth)])
    def vault_list():
        return {"entries": container.vault.entries()}

    @app.get("/api/vault/matches", dependencies=[Depends(check_auth)])
    def vault_matches(url: str = Query(default=""), bot_id: str = Query(default="bot-guide")):
        target_url = url.strip() or container.browser.for_bot(bot_id).status_summary().get("url", "")
        return {"url": target_url, "entries": container.vault.list_website_logins(target_url)}

    @app.post("/api/vault/blind-fill", dependencies=[Depends(check_auth)])
    async def vault_blind_fill(req: VaultBlindFillReq):
        browser = container.browser.for_bot(req.bot_id)
        current_url = browser.status_summary().get("url", "")
        saved_entry = None
        if req.vault_id.strip():
            try:
                saved_entry, username, password = container.vault.resolve_login_for_fill(req.vault_id.strip(), current_url)
            except KeyError as exc:
                raise HTTPException(404, str(exc))
            except ValueError as exc:
                raise HTTPException(400, str(exc))
        else:
            username = req.username.strip()
            password = req.password
            if not password and not username:
                raise HTTPException(400, "请输入账号或密码")
            if password:
                container.vault.remember(password)
            if req.save_to_vault and password:
                try:
                    saved_entry = container.vault.save_website_login(
                        name=req.name.strip(),
                        host_or_scope=req.host_or_scope.strip() or current_url,
                        username=username,
                        password=password,
                    )
                except ValueError as exc:
                    raise HTTPException(400, str(exc))

        fill_res = await browser.blind_fill_credentials(
            "vault-inline",
            username=username,
            password=password,
            submit=req.submit,
            bypass_agent_lock=True,
        )
        resumed = False
        tid = req.thread_id.strip() or f"thread-{req.bot_id}"
        if (fill_res.get("ok") or saved_entry) and req.resume_takeover:
            resumed = container.runner.notify_vault_filled(
                tid,
                page={"url": fill_res.get("url", ""), "title": fill_res.get("title", "")},
                saved_entry=saved_entry,
            )
        if req.message_id.strip() and (fill_res.get("ok") or saved_entry):
            container.db.update_message(
                req.message_id.strip(),
                meta={
                    "secureStoreCard": {
                        "id": req.message_id.strip(),
                        "site_url": req.host_or_scope.strip() or current_url,
                        "domain": (saved_entry or {}).get("host_or_scope") or req.host_or_scope.strip() or current_url,
                        "account_hint": username,
                        "status": "saved",
                        "bot_id": req.bot_id,
                        "thread_id": tid,
                        "saved_entry_id": (saved_entry or {}).get("id", ""),
                    }
                },
            )
        return {
            "ok": bool(fill_res.get("ok") or saved_entry),
            "filled_username": bool(fill_res.get("filled_username")),
            "filled_password": bool(fill_res.get("filled_password")),
            "submitted": bool(fill_res.get("submitted")),
            "switched_to_password_tab": bool(fill_res.get("switched_to_password_tab")),
            "resumed": resumed,
            "url": fill_res.get("url", ""),
            "title": fill_res.get("title", ""),
            "saved_entry": saved_entry,
            "error": "" if fill_res.get("ok") else (
                f"密码已安全加密保存，但{fill_res.get('error', '当前页面暂未找到密码框')}（Bot 将自动继续尝试填入）"
                if saved_entry else fill_res.get("error", "")
            ),
        }

    @app.post("/api/computer/capture-qr", dependencies=[Depends(check_auth)])
    async def computer_capture_qr(req: CaptureQrReq):
        browser = container.browser.for_bot(req.bot_id)
        cap = await browser.capture_qr_png(bypass_agent_lock=True)
        fname = short_id("qr") + ".png"
        out_path = container.runner.tools._safe_workspace_path(f"artifacts/{fname}")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(cap["png_bytes"])
        tid = req.thread_id.strip() or f"thread-{req.bot_id}"
        art = container.runner.tools.register_artifact(out_path, thread_id=tid, bot_id=req.bot_id)
        msg = container.db.add_message(
            thread_id=tid,
            bot_id=req.bot_id,
            role="bot",
            content=req.caption.strip() or cap.get("note", "登录二维码"),
            meta={"attachments": [art], "isInlineImage": True},
        )
        container.event_bus.publish(tid, "message.created", {"message": msg})
        return {"ok": True, "artifact": art, "cropped": bool(cap.get("cropped")), "note": cap.get("note", ""), "message": msg}

    def save_vault_entry(req, entry_id=None):
        try:
            return {"entry": container.vault.save(req.model_dump(exclude_none=True), entry_id)}
        except KeyError:
            raise HTTPException(404, "凭证不存在")
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @app.post("/api/vault", dependencies=[Depends(check_auth)])
    def vault_create(req: VaultRequest):
        return save_vault_entry(req)

    @app.patch("/api/vault/{entry_id}", dependencies=[Depends(check_auth)])
    def vault_edit(entry_id: str, req: VaultRequest):
        return save_vault_entry(req, entry_id)

    @app.delete("/api/vault/{entry_id}", dependencies=[Depends(check_auth)])
    def vault_delete(entry_id: str):
        try:
            container.vault.delete(entry_id)
            return {"ok": True}
        except KeyError:
            raise HTTPException(404, "凭证不存在")

    skills = container.runner.tools.skills

    @app.get("/api/skills", dependencies=[Depends(check_auth)])
    def list_skills(bot_id: str | None = None):
        return {"skills": skills.available(bot_id) if bot_id else skills.sync()}

    @app.post("/api/skills", dependencies=[Depends(check_auth)])
    def create_skill(req: SkillCreate):
        try:
            return {"skill": skills.save(req.model_dump(exclude_none=True))}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.patch("/api/skills/{skill_id}", dependencies=[Depends(check_auth)])
    def patch_skill(skill_id: str, req: SkillPatch):
        try:
            return {"skill": skills.save(req.model_dump(exclude_none=True), skill_id)}
        except KeyError as exc:
            raise HTTPException(404, "技能不存在") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.delete("/api/skills/{skill_id}", dependencies=[Depends(check_auth)])
    def delete_skill(skill_id: str):
        try:
            skills.delete(skill_id)
        except KeyError as exc:
            raise HTTPException(404, "技能不存在") from exc
        return {"ok": True}

    @app.post("/api/skills/from-recording", dependencies=[Depends(check_auth)])
    async def recording_skill(req: RecordingReq):
        try:
            bot_id = req.bot_ids[0] if req.bot_ids else "bot-guide"
            tid = req.thread_id or "thread-" + bot_id
            if (container.db.get_thread(tid) or {}).get("bot_id") != bot_id:
                raise HTTPException(400, "会话与机器人不匹配")
            skill = await skills.from_recording(container.runner.planner, req.name, req.trace, req.bot_ids)
            msg = container.db.add_message(tid, bot_id, "bot", "已保存示教草稿 · " + skill["name"],
                {"skillDraft": {k: skill[k] for k in ("id","name","version","parameters_hint")}})
            container.event_bus.publish(tid, "message.created", {"message": msg})
            return {"skill": skill}
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, "示教格式或名称无效，请检查是否重名") from exc

    @app.post("/api/skills/{skill_id}/{action}", dependencies=[Depends(check_auth)])
    async def skill_action(skill_id: str, action: Literal["trial", "activate"], req: SkillAction):
        row = next((s for s in skills.sync() if s["id"] == skill_id), None)
        if (not row or row["status"] != "draft" or row["version"] != req.version or
                not container.db.get_bot(req.bot_id) or (row["bot_ids"] and req.bot_id not in row["bot_ids"])):
            raise HTTPException(409, "请刷新技能版本并核对目标机器人")
        try:
            reason = await skills.check_recording(row, container.browser.for_bot(req.bot_id), req.parameters)
            result = "paused" if reason else ("activate" if action == "activate" else "passed")
            updated = container.db.skill_result(skill_id, req.version, result)
            return {"skill": updated, "reason": reason}
        except ApprovalConflict as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/voice/stt", dependencies=[Depends(check_auth)])
    async def stt(file: UploadFile = File(...)):
        data = await file.read(12 * 1024 * 1024 + 1)
        if len(data) > 12 * 1024 * 1024:
            raise HTTPException(413, "音频超过 12 MB")
        try:
            async with asyncio.timeout(3.5):
                text = await transcribe_audio(container.planner.current_config(), file.filename or "", data)
                if text:
                    return {"ok": True, "text": text}
        except Exception:
            pass
        return {"ok": False, "text": "", "fallback": "device", "error": "云端未能识别，请使用设备听写"}

    @app.post("/api/voice/tts", dependencies=[Depends(check_auth)])
    async def tts(req: SpeechReq):
        try:
            async with asyncio.timeout(5.5):
                data = await synthesize_speech(container.planner.current_config(), req.text, req.voice)
            return Response(data, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
        except Exception as exc:
            raise HTTPException(503, "暂时无法合成语音，请使用设备朗读") from exc

    @app.post("/api/voice/turn", dependencies=[Depends(check_auth)])
    async def speak_turn(req: VoiceTurnReq):
        return await voice_turn(container.runner, req.thread_id, req.bot_id, req.text)

    @app.get("/api/voice/turn/{run_id}", dependencies=[Depends(check_auth)])
    async def voice_status(run_id: str):
        return turn_result(container.runner, run_id)

    # ---------- SSE Streams (with after_seq catchup!) ----------

    @app.get("/api/threads/{thread_id}/stream", dependencies=[Depends(check_auth)])
    async def stream_thread(
        thread_id: str,
        after_seq: int = Query(default=0),
        credential: str = Depends(check_auth),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ):
        start_seq = after_seq
        if last_event_id and last_event_id.isdigit():
            start_seq = max(start_seq, int(last_event_id))

        async def gen():
            async for ev in container.event_bus.subscribe(after_seq=start_seq, thread_id=thread_id):
                if not valid(credential):
                    return
                yield f"id: {ev['seq']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/events/stream", dependencies=[Depends(check_auth)])
    async def stream_all_events(after_seq: int = Query(default=0), credential: str = Depends(check_auth)):
        async def gen():
            async for ev in container.event_bus.subscribe(after_seq=after_seq, thread_id=None):
                if not valid(credential):
                    return
                yield f"id: {ev['seq']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ---------- Approvals ----------

    async def change_email(card, revision, fields):
        if not card or not isinstance(card["args"], dict) or card["args"].get("tool") != "email_send":
            raise HTTPException(404, "未找到邮件草稿")
        try:
            args = await asyncio.to_thread(container.runner.tools.email_draft, {**card["args"], **fields})
            updated = container.db.revise_email(card["id"], revision, args)
        except ApprovalConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, OSError) as exc:
            raise HTTPException(409, "附件无法读取，请重新选择") from exc
        if updated["revision"] != card["revision"]:
            container.event_bus.publish(card["thread_id"], "approval.updated", {"approval": updated}, card["run_id"])
        return updated

    @app.patch("/api/approvals/{approval_id}/draft", dependencies=[Depends(check_auth)])
    async def edit_draft(approval_id: str, req: EmailEditReq):
        card = container.db.get_approval(approval_id)
        return {"approval": await change_email(card, req.revision, req.model_dump(exclude_none=True, exclude={"revision"}))}

    @app.post("/api/approvals/{approval_id}/resolve", dependencies=[Depends(check_auth)])
    async def resolve_approval(approval_id: str, req: ApprovalResolveReq):
        try:
            card = container.db.get_approval(approval_id)
            if (card and card["kind"] == "send" and card["status"] == "pending"
                    and req.decision == "approved" and (card["expires_at"] or 0) > time.time()):
                updated = await change_email(card, req.revision, {})
                if updated["revision"] != req.revision:
                    raise ApprovalConflict("附件已变化，请核对新版草稿")
                if not updated["args"]["to"].strip():
                    raise HTTPException(422, "请填写收件人")
            appr = await container.runner.resolve_approval(approval_id, req.decision, req.note, req.revision)
        except ApprovalConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        if appr and appr["status"] == "expired":
            raise HTTPException(409, "任务已中断或审批已过期，请重新发起")
        if not appr:
            raise HTTPException(status_code=404, detail="Approval not found")
        return {"ok": True, "approval": appr}

    # ---------- File Uploads & Artifacts ----------

    def project_or_404(pid: str):
        project = container.db.get_project(pid)
        if not project:
            raise HTTPException(404, "项目不存在")
        return project

    def checked_path(rel: str):
        try:
            return workspace_path(cfg.workspace_dir, rel)
        except (ValueError, OSError) as exc:
            raise HTTPException(400, "无效的工作区路径") from exc

    def file_or_404(aid: str):
        art = container.db.get_artifact(aid)
        if not art:
            raise HTTPException(404, "文件记录不存在")
        path = checked_path(art["rel_path"])
        if not path.is_file():
            raise HTTPException(404, "文件不存在")
        return art, path

    @app.get("/api/workspace/tree", dependencies=[Depends(check_auth)])
    def workspace_tree(subdir: str = ""):
        checked_path(subdir)
        return {"files": tree(cfg.workspace_dir, subdir, container.db.artifact_paths())}

    @app.post("/api/workspace/register", dependencies=[Depends(check_auth)])
    def register_file(req: RegisterReq):
        path = checked_path(req.rel_path)
        if not path.is_file():
            raise HTTPException(404, "工作区文件不存在")
        if req.project_id:
            project_or_404(req.project_id)
        if path.relative_to(cfg.workspace_dir.resolve()).as_posix() in container.db.artifact_paths():
            raise HTTPException(409, "文件已登记")
        return {"artifact": container.runner.tools.register_artifact(path, None, None, req.project_id)}

    @app.post("/api/uploads", dependencies=[Depends(check_auth)])
    async def upload_file(
        file: UploadFile = File(...),
        thread_id: str | None = Query(default=None),
        bot_id: str | None = Query(default=None),
        project_id: str | None = Query(default=None),
    ):
        thread = container.db.get_thread(thread_id) if thread_id else None
        linked = (thread or {}).get("project_id")
        if linked and project_id and linked != project_id:
            raise HTTPException(400, "会话与项目不匹配")
        project_id = project_id or linked
        folder = project_or_404(project_id)["workspace_dir"] if project_id else "uploads"
        raw_name = Path(file.filename or "upload.bin").name
        unique_name = f"{secrets.token_hex(4)}_{raw_name}"
        dst = checked_path(f"{folder}/{unique_name}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        maximum = int(os.environ.get("GROKBOT_UPLOAD_MAX_MB", "100")) * 1024**2
        reserve = 16 * 1024**2
        if (file.size or 0) > maximum:
            raise HTTPException(413, "文件超过上传上限")
        if shutil.disk_usage(dst.parent).free < (file.size or 0) + reserve:
            raise HTTPException(507, "工作区磁盘空间不足")
        tmp = dst.with_name(dst.name + ".part")
        digest, size = hashlib.sha256(), 0
        try:
            with tmp.open("xb") as out:
                while chunk := await file.read(1024**2):
                    size += len(chunk)
                    if size > maximum:
                        raise HTTPException(413, "文件超过上传上限")
                    if shutil.disk_usage(dst.parent).free < len(chunk) + reserve:
                        raise HTTPException(507, "工作区磁盘空间不足")
                    digest.update(chunk)
                    await asyncio.to_thread(out.write, chunk)
            tmp.replace(dst)
        except OSError as exc:
            raise HTTPException(507, "工作区无法写入") from exc
        finally:
            tmp.unlink(missing_ok=True)
        mime = file.content_type or mimetypes.guess_type(raw_name)[0] or "application/octet-stream"
        sha = digest.hexdigest()
        rel = dst.relative_to(cfg.workspace_dir.resolve()).as_posix()
        ext = dst.suffix.lower()
        kind = "image" if mime.startswith("image/") else ("spreadsheet" if ext in (".xlsx", ".xls", ".csv") else "doc")
        art = container.db.create_artifact(
            name=raw_name,
            project_id=project_id,
            excerpt=await asyncio.to_thread(excerpt, dst),
            rel_path=rel,
            mime_type=mime,
            size_bytes=size,
            sha256=sha,
            kind=kind,
            thread_id=thread_id,
            bot_id=bot_id,
        )
        return art

    @app.get("/api/uploads/{artifact_id}", dependencies=[Depends(check_auth)])
    async def download_artifact(artifact_id: str):
        art, path = file_or_404(artifact_id)
        disp = "inline" if str(art["mime_type"]).startswith("image/") else "attachment"
        return FileResponse(path, media_type=art["mime_type"], filename=art["name"], content_disposition_type=disp)

    @app.get("/api/artifacts/{artifact_id}/versions", dependencies=[Depends(check_auth)])
    def versions(artifact_id: str):
        return {"artifacts": container.db.artifact_versions(artifact_id)}

    @app.get("/api/artifacts/{artifact_id}/preview", dependencies=[Depends(check_auth)])
    def file_preview(artifact_id: str):
        art, path = file_or_404(artifact_id)
        try:
            result = preview(path)
        except Exception as exc:
            raise HTTPException(422, "文件无法解析，请下载原文件") from exc
        if not art["excerpt"]:
            container.db.update_artifact(artifact_id, excerpt=result["text"][:400])
        return result

    @app.patch("/api/artifacts/{artifact_id}", dependencies=[Depends(check_auth)])
    def patch_artifact(artifact_id: str, req: ArtifactPatchReq):
        file_or_404(artifact_id)
        if req.project_id is not None:
            project_or_404(req.project_id)
        fields = req.model_dump(exclude_unset=True)
        if "name" in fields and (not req.name or req.name != Path(req.name).name or not req.name.strip()):
            raise HTTPException(422, "文件名无效")
        return {"artifact": container.db.update_artifact(artifact_id, **fields)}

    @app.delete("/api/artifacts/{artifact_id}", dependencies=[Depends(check_auth)])
    def delete_artifact(artifact_id: str, delete_file: bool = False):
        art = container.db.get_artifact(artifact_id)
        if not art:
            raise HTTPException(404, "文件记录不存在")
        path = checked_path(art["rel_path"]) if delete_file else None
        try:
            return {"ok": container.db.delete_artifact(artifact_id, path)}
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "文件仍被引用或占用") from exc

    @app.get("/api/artifacts", dependencies=[Depends(check_auth)])
    async def list_artifacts():
        return {"artifacts": container.db.list_artifacts(limit=120)}

    # ---------- Projects, Automations, Memories ----------

    @app.get("/api/projects", dependencies=[Depends(check_auth)])
    async def list_projects():
        return {"projects": container.db.list_projects()}

    def check_bots(ids):
        if ids and any(not container.db.get_bot(bid) for bid in ids):
            raise HTTPException(422, "关联机器人不存在")

    @app.post("/api/projects", dependencies=[Depends(check_auth)])
    async def create_project(req: ProjectCreateReq):
        check_bots(req.bot_ids)
        checked_path("projects")
        proj = container.db.create_project(**req.model_dump())
        checked_path(proj["workspace_dir"]).mkdir(parents=True, exist_ok=True)
        return {"project": proj}

    @app.get("/api/projects/{project_id}", dependencies=[Depends(check_auth)])
    def project_detail(project_id: str):
        project = project_or_404(project_id)
        checked_path(project["workspace_dir"])
        return {
            "project": project,
            "bots": [bot_details(b) for b in container.db.list_bots() if b["id"] in project["bot_ids"]],
            "artifacts": container.db.project_artifacts(project_id),
            "files": tree(cfg.workspace_dir, project["workspace_dir"], container.db.artifact_paths(), True),
            "threads": [t for t in container.db.list_threads("project") if t["project_id"] == project_id],
        }

    @app.patch("/api/projects/{project_id}", dependencies=[Depends(check_auth)])
    async def patch_project(project_id: str, req: ProjectPatchReq):
        project_or_404(project_id)
        check_bots(req.bot_ids)
        return {"project": container.db.update_project(project_id, **req.model_dump(exclude_none=True))}

    @app.delete("/api/projects/{project_id}", dependencies=[Depends(check_auth)])
    async def delete_project(project_id: str):
        project_or_404(project_id)
        container.db.delete_project(project_id)
        return {"ok": True}

    @app.post("/api/projects/{project_id}/threads", dependencies=[Depends(check_auth)])
    async def project_thread(project_id: str, req: ProjectThreadReq):
        project = project_or_404(project_id)
        ids = project["bot_ids"]
        bot_id = req.bot_id or next(iter(ids), None)
        if not bot_id or bot_id not in ids or not container.db.get_bot(bot_id):
            raise HTTPException(422, "请先关联机器人")
        thread = container.db.create_project_thread(project_id, bot_id, req.title)
        container.event_bus.publish(thread["id"], "thread.updated", {"thread": thread})
        return {"thread": thread}

    @app.get("/api/automations", dependencies=[Depends(check_auth)])
    async def list_automations():
        return {"automations": container.db.list_automations()}

    def schedule_fields(label: str):
        try:
            return parse_schedule(label, cfg.timezone)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/automations/parse-schedule", dependencies=[Depends(check_auth)])
    async def preview_schedule(req: ScheduleReq):
        return schedule_fields(req.schedule_label or req.schedule_cron)

    @app.post("/api/automations", dependencies=[Depends(check_auth)])
    async def create_automation(req: AutomationCreateReq):
        if not container.db.get_bot(req.bot_id):
            raise HTTPException(404, "机器人不存在")
        try:
            fields = routine_fields(req, cfg.timezone)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        fields.pop("preview", None)
        auto = container.db.create_automation(**fields)
        container.scheduler.publish(auto["id"])
        return {"automation": auto}

    @app.patch("/api/automations/{auto_id}", dependencies=[Depends(check_auth)])
    async def patch_automation(auto_id: str, req: AutomationPatchReq):
        auto = container.db.get_automation(auto_id)
        if not auto:
            raise HTTPException(404, "任务不存在")
        fields = req.model_dump(exclude_none=True)
        if auto["trigger_type"] == "schedule" and ("schedule_label" in fields or "schedule_cron" in fields):
            fields.update(schedule_fields(req.schedule_label or req.schedule_cron or ""))
        if "enabled" in fields:
            fields["next_run_at"] = container.scheduler.next_time({**auto, **fields})
        auto = container.db.update_automation(auto_id, **fields)
        container.scheduler.publish(auto_id)
        return {"automation": auto}

    @app.get("/api/automations/{auto_id}/runs", dependencies=[Depends(check_auth)])
    async def history(auto_id: str):
        return {"runs": container.db.automation_runs(auto_id)}

    async def trigger(auto_id: str, context: str = "", delivery_key: str = ""):
        try:
            res = await container.scheduler.trigger_now(auto_id, context, delivery_key)
        except BlockingIOError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not res:
            raise HTTPException(404, "任务不存在")
        return {"ok": True, "run_id": res["run_id"]}

    @app.post("/api/hooks/{hook_token}")
    async def webhook(hook_token: str, payload: dict[str, Any],
                      delivery_id: str | None = Header(None, alias="X-Delivery-ID")):
        auto = container.db.get_webhook(hook_token)
        if not auto:
            raise HTTPException(404, "Hook not found")
        context = json.dumps(payload, ensure_ascii=False)
        if len(context) > 64000:
            raise HTTPException(413, "Webhook 数据过大")
        delivery = delivery_id or payload.get("delivery_id") or json.dumps(payload, sort_keys=True)
        return await trigger(auto["id"], context, "webhook:" + hashlib.sha256(str(delivery).encode()).hexdigest())

    @app.post("/api/automations/{auto_id}/run", dependencies=[Depends(check_auth)])
    async def run_automation_now(auto_id: str):
        return await trigger(auto_id)

    @app.delete("/api/automations/{auto_id}", dependencies=[Depends(check_auth)])
    async def delete_automation(auto_id: str):
        if not container.db.delete_automation(auto_id):
            raise HTTPException(404, "任务不存在")
        container.scheduler.publish(auto_id)
        return {"ok": True}

    @app.get("/api/memories", dependencies=[Depends(check_auth)])
    async def list_memories():
        return {"memories": container.db.list_memories()}

    @app.post("/api/memories", dependencies=[Depends(check_auth)])
    async def create_memory(req: MemoryCreateReq):
        return {"memory": container.db.save_memory(req.fact, req.scope, req.scope_id)}

    @app.delete("/api/memories/{memory_id}", dependencies=[Depends(check_auth)])
    async def delete_memory(memory_id: str):
        container.db.forget_memory(memory_id)
        return {"ok": True}

    # ---------- Standard MCP Server Hub ----------

    @app.get("/api/mcp/servers", dependencies=[Depends(check_auth)])
    async def list_mcp_servers():
        return {"servers": container.mcp_hub.list_servers()}

    @app.post("/api/mcp/servers", dependencies=[Depends(check_auth)])
    async def upsert_mcp_server(req: McpServerUpsertReq):
        saved = container.mcp_hub.upsert_server(req.model_dump())
        if saved.get("enabled"):
            probe = await container.mcp_hub.refresh_server(saved["id"], timeout_sec=25.0)
            return {"ok": probe["ok"], "server": probe["server"], "error": probe.get("error", "")}
        return {"ok": True, "server": saved}

    @app.patch("/api/mcp/servers/{server_id}/toggle", dependencies=[Depends(check_auth)])
    async def toggle_mcp_server(server_id: str, req: McpToggleReq):
        entry = container.mcp_hub.get_server(server_id)
        if not entry:
            raise HTTPException(status_code=404, detail="MCP server not found")
        saved = container.mcp_hub.upsert_server({"id": server_id, "enabled": req.enabled})
        if req.enabled:
            probe = await container.mcp_hub.refresh_server(server_id, timeout_sec=25.0)
            return {"ok": probe["ok"], "server": probe["server"], "error": probe.get("error", "")}
        return {"ok": True, "server": saved}

    @app.post("/api/mcp/servers/{server_id}/test", dependencies=[Depends(check_auth)])
    async def test_mcp_server(server_id: str):
        if not container.mcp_hub.get_server(server_id):
            raise HTTPException(status_code=404, detail="MCP server not found")
        return await container.mcp_hub.refresh_server(server_id, timeout_sec=30.0)

    @app.delete("/api/mcp/servers/{server_id}", dependencies=[Depends(check_auth)])
    async def delete_mcp_server(server_id: str):
        ok = container.mcp_hub.delete_server(server_id)
        if not ok:
            raise HTTPException(status_code=404, detail="MCP server not found")
        return {"ok": True}

    # ---------- Stage 3: DeepSeek Harness (DSH) Kernel & Stage 4: 5G Remote Tunnel ----------

    @app.get("/api/dsh/status", dependencies=[Depends(check_auth)])
    async def dsh_status():
        return container.dsh_bridge.status()

    @app.post("/api/dsh/install", dependencies=[Depends(check_auth)])
    async def dsh_install():
        return await container.dsh_bridge.install_local(timeout_sec=180.0)

    @app.get("/api/tunnel/status", dependencies=[Depends(check_auth)])
    async def tunnel_status():
        return container.tunnel.status()

    @app.post("/api/tunnel/start", dependencies=[Depends(check_auth)])
    async def tunnel_start():
        return await container.tunnel.start_cloudflare_tunnel(wait_timeout=30.0)

    @app.post("/api/tunnel/stop", dependencies=[Depends(check_auth)])
    async def tunnel_stop():
        await container.tunnel.stop()
        return {"ok": True, **container.tunnel.status()}

    # ---------- Live Computer Screen & Exclusive Takeover WebSocket ----------

    @app.get("/api/models", dependencies=[Depends(check_auth)])
    async def list_models():
        models = await container.planner.list_available_models()
        cfg = container.planner.current_config()
        return {"models": models, "current_model": cfg["model"], "current_vision_model": cfg["vision_model"]}

    @app.get("/api/computer/status", dependencies=[Depends(check_auth)])
    async def computer_status():
        return {**container.browser.status_summary(), "desktop": container.desktop.status()}

    @app.websocket("/api/control")
    async def control_websocket(
        websocket: WebSocket,
        target: str = Query(default="browser"),
        thread_id: str | None = Query(default=None),
        takeover: bool = Query(default=False),
        bot_id: str | None = Query(default=None),
        token: str | None = Query(default=None),
    ):
        credential = token or websocket.headers.get("authorization", "").removeprefix("Bearer ")
        if not valid(credential):
            await websocket.close(code=4401)
            return

        sockets[websocket] = credential
        await websocket.accept()
        thread = container.db.get_thread(thread_id) if thread_id else None
        selected = bot_id or (thread and thread["bot_id"]) or "bot-guide"
        if not container.db.get_bot(selected) or (thread and thread["bot_id"] != selected):
            await websocket.close(code=4404)
            return
        browser = container.browser.for_bot(selected)
        owner_id = short_id("ctl")
        claimed = False
        cur_target = "desktop" if target == "desktop" else "browser"
        quality_mode = "smooth"  # "smooth" (1280px, q=62) | "hd" (1600px, q=82)
        last_input_at = time.monotonic()
        last_frame_hash = ""
        force_frame_event = asyncio.Event()
        force_frame_event.set()

        async def push_frames():
            nonlocal last_frame_hash
            while True:
                try:
                    max_w = 1600 if quality_mode == "hd" else 1180
                    jpeg_q = 80 if quality_mode == "hd" else 60
                    forced = force_frame_event.is_set()
                    force_frame_event.clear()

                    if cur_target == "desktop":
                        raw, fhash, w, h = await container.desktop.capture_frame(max_width=max_w, quality=jpeg_q)
                        if forced or fhash != last_frame_hash:
                            last_frame_hash = fhash
                            meta = {
                                "type": "frame_meta",
                                "target": "desktop",
                                "running": True,
                                "claimed": claimed,
                                "url": f"desktop://{container.desktop.status()['os'].lower()}",
                                "title": f"整台电脑桌面 ({w}×{h})",
                                "viewport": {"width": w, "height": h},
                                "cursor": container.desktop.status()["cursor"],
                            }
                            await websocket.send_json(meta)
                            await websocket.send_bytes(raw)
                    else:
                        raw = await browser.capture_frame(fmt="jpeg", quality=jpeg_q)
                        fhash = hashlib.md5(raw[:4096] + raw[-4096:]).hexdigest()
                        if forced or fhash != last_frame_hash:
                            last_frame_hash = fhash
                            meta = browser.status_summary()
                            await websocket.send_json({"type": "frame_meta", "target": "browser", **meta, "claimed": claimed})
                            await websocket.send_bytes(raw)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    with contextlib.suppress(Exception):
                        await websocket.send_json({"type": "error", "error": str(exc)})

                # Adaptive ToDesk-style FPS: fast burst during active touch/mouse, low FPS when idle!
                since_input = time.monotonic() - last_input_at
                interval = 0.06 if (cur_target == "desktop" and since_input < 2.5) else (0.12 if since_input < 2.5 else (0.35 if claimed else 0.75))
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(force_frame_event.wait(), timeout=interval)

        if takeover:
            claimed = await browser.handoff.claim_human(owner_id)
            if not claimed:
                await websocket.send_json({"type": "closed", "reason": "云电脑正在被另一个设备接管"})
                await websocket.close()
                return

        recording_trace: list[dict] | None = None
        frame_task = asyncio.create_task(push_frames())
        try:
            while True:
                msg = await websocket.receive_json()
                mtype = msg.get("type")

                if mtype == "ping":
                    await websocket.send_json({"type": "pong", "ts": msg.get("ts")})

                elif mtype == "record_start":
                    if cur_target != "browser" or not claimed:
                        await websocket.send_json({"type": "error", "error": "仅限接管中的独立浏览器示教"})
                    else:
                        recording_trace = []
                        await websocket.send_json({"type": "record_started"})

                elif mtype == "record_stop":
                    await websocket.send_json({"type": "record_stopped", "trace": recording_trace or []})
                    recording_trace = None

                elif mtype == "switch_target":
                    recording_trace = None
                    nxt = "desktop" if msg.get("target") == "desktop" else "browser"
                    if nxt != cur_target:
                        cur_target = nxt
                        last_frame_hash = ""
                        last_input_at = time.monotonic()
                        force_frame_event.set()
                    await websocket.send_json({"type": "target_switched", "target": cur_target})

                elif mtype == "set_quality":
                    quality_mode = "hd" if msg.get("quality") == "hd" else "smooth"
                    last_frame_hash = ""
                    force_frame_event.set()

                elif mtype == "claim":
                    if not claimed:
                        claimed = await browser.handoff.claim_human(owner_id)
                        if not claimed:
                            await websocket.send_json({"type": "error", "error": "云电脑正在被另一个客户端接管"})
                        else:
                            last_input_at = time.monotonic()
                            force_frame_event.set()
                            await websocket.send_json({"type": "claimed", "state_version": browser.handoff.version})

                elif mtype in ("release", "done", "handback"):
                    recording_trace = None
                    explicit = claimed and mtype != "release"
                    if claimed:
                        browser.handoff.release_human(owner_id)
                        claimed = False
                    error = None
                    if explicit:
                        if thread_id and msg.get("thread_id") == thread_id:
                            error = await container.runner.verify_handback(thread_id, msg.get("run_id"))
                        elif msg.get("run_id"):
                            error = "交还的对话不匹配"
                    await websocket.send_json({"type": "released", "done": explicit and not error,
                                               "error": error, "state_version": browser.handoff.version})

                elif mtype == "input":
                    if not claimed:
                        await websocket.send_json({"type": "error", "error": "请先接管电脑"})
                        continue
                    last_input_at = time.monotonic()
                    if cur_target == "desktop":
                        res = await container.desktop.inject_input(msg)
                    else:
                        action = None
                        if recording_trace is not None:
                            action = await browser.record_action(msg, len(recording_trace) + 1)
                        res = await browser.human_input(msg)
                        if action and res.get("ok") and recording_trace is not None:
                            recording_trace.append(action)
                            if len(recording_trace) >= 200:
                                await websocket.send_json({"type": "record_stopped", "trace": recording_trace})
                                recording_trace = None
                    await websocket.send_json({"type": "input_ack", **res})
                    force_frame_event.set()
        except WebSocketDisconnect:
            pass
        finally:
            frame_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await frame_task
            if claimed:
                browser.handoff.release_human(owner_id)

    # ---------- Bidirectional Android Phone Bridge WebSocket ----------

    @app.websocket("/api/phone-bridge")
    async def phone_bridge_ws(websocket: WebSocket, token: str | None = Query(default=None)):
        credential = token or websocket.headers.get("authorization", "").removeprefix("Bearer ")
        if not valid(credential):
            await websocket.close(code=4401)
            return
        sockets[websocket] = credential
        await websocket.accept()
        try:
            hello = await asyncio.wait_for(websocket.receive_json(), 10)
            if (not isinstance(hello, dict) or hello.get("type") != "hello"
                    or hello.get("platform") not in ("android", "web")
                    or not isinstance(hello.get("accessibility_enabled"), bool)
                    or not all(isinstance(hello.get(k), str) and 0 < len(hello[k].strip()) <= 128
                               for k in ("device_id", "app_version"))):
                await websocket.close(code=4400)
                return
            paired = container.db.device_for(credential)
            if not valid(credential) or paired not in (None, hello["device_id"]):
                await websocket.close(code=4401)
                return
            # A generic web/tunnel token cannot claim the identity of a paired handset.
            hello["paired"] = bool(paired)
            container.phone_bridge.register(websocket, hello)
            if hello["platform"] == "android":
                await container.phone_bridge.replay(websocket)
            while True:
                msg = await websocket.receive_json()
                if msg.get("type") == "notification_ack" and hello["platform"] == "android":
                    container.db.ack_notification(str(msg.get("id")), hello["device_id"])
                elif msg.get("type") == "phone_tool_response":
                    container.phone_bridge.resolve_phone_response(websocket, str(msg.get("command_id", "")),
                                                                   msg.get("result"))
                elif msg.get("type") == "capabilities" and isinstance(msg.get("accessibility_enabled"), bool):
                    hello["accessibility_enabled"] = msg["accessibility_enabled"]
        except (WebSocketDisconnect, TimeoutError, ValueError):
            pass
        finally:
            container.phone_bridge.unregister(websocket)

    # Optional same-origin static frontend serving (when dist/ exists)
    if cfg.web_dist_dir and cfg.web_dist_dir.is_dir():
        assets_dir = cfg.web_dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        async def spa_fallback(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found")
            cand = (cfg.web_dist_dir / full_path).resolve()
            if full_path and cfg.web_dist_dir.resolve() in cand.parents and cand.is_file():
                return FileResponse(cand)
            return FileResponse(cfg.web_dist_dir / "index.html")

    return app


app = create_app()
