"""Account capabilities exposed in the desktop connection dialog."""
from typing import Literal

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from openmuse.api.common import open_session, own_chat
from openmuse.auth import CurrentUser
from openmuse.db import User
from openmuse.nodes import device_snapshot
from openmuse.state import app_state

router = APIRouter(prefix="/api")
Connector = Literal["browser", "workspace", "calendar", "mail", "watch", "documents", "weather", "12306", "trip"]
CATALOG = {
    "browser": ("工作电脑浏览器", "在工作电脑上打开网页和接管浏览器"),
    "workspace": ("安全工作区", "读取和整理工作电脑上的文件"),
    "calendar": ("日程日历", "创建和导出 .ics 日程"),
    "mail": ("网页邮箱", "在工作电脑中登录 QQ 邮箱"),
    "watch": ("网页巡检", "按计划检查网页变化"),
    "documents": ("文件解析", "读取表格、文档和 PDF"),
    "weather": ("实时天气", "免密钥天气数据，直接生成原生天气卡"),
}
TOOL_CONNECTORS = {
    "search_trains": "12306", "train_price_live": "12306",
    "search_flights": "trip", "search_hotels": "trip",
    "watch_page": "watch", "browser_takeover": "browser",
    "weather_report": "weather", "show_weather": "weather",
    "query_data": "documents", "export_query_csv": "documents",
}


def tool_connector(name: str) -> str | None:
    if name in TOOL_CONNECTORS:
        return TOOL_CONNECTORS[name]
    if name.startswith(("browser_", "computer_")):
        return "browser"
    if "calendar" in name or name.startswith("ics"):
        return "calendar"
    if "mail" in name:
        return "mail"
    if name.startswith(("document_", "read_document", "parse_document")):
        return "documents"
    if name.startswith("workspace_") or name == "shell":
        return "workspace"
    return None


class ConnectorSetting(BaseModel):
    enabled: bool


# 国内生态应用目录：版式对齐原版「连接应用」面板（分类 + 推荐 + 已接入/需配置）。
# 标 connected=True 的是真正接了能力的；其余标 needs_setup，点击给配置入口，不假装能连。
APP_CATALOG = [
    {"id": "feishu", "name": "飞书", "category": "通信", "categoryKey": "communication", "byline": "飞书开放平台", "recommended": True, "kind": "thirdparty",
     "description": "群机器人发消息、日程与文档协作", "icon": "🕊", "color": "#3370FF",
     "status": "needs_setup", "hint": "需要飞书机器人 Webhook 或 lark-mcp（本机已装 @larksuiteoapi/lark-mcp）",
     "url": "https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot"},
    {"id": "tencent-meeting", "name": "腾讯会议", "category": "通信", "categoryKey": "communication", "byline": "腾讯会议", "recommended": True, "kind": "thirdparty",
     "description": "查会议、看参会人、导出纪要", "icon": "📹", "color": "#0A84FF",
     "status": "needs_setup", "hint": "需要腾讯会议 MCP Token（meeting.tencent.com/ai-skill）",
     "url": "https://meeting.tencent.com/ai-skill"},
    {"id": "qq-mail", "name": "QQ 邮箱", "category": "通信", "categoryKey": "communication", "byline": "IMAP / SMTP", "recommended": True, "kind": "thirdparty",
     "description": "读信、搜索、发信、草稿（IMAP/SMTP）", "icon": "✉", "color": "#12B7F5",
     "status": "needs_setup", "hint": "需要 QQ 邮箱 IMAP 授权码（不是登录密码）",
     "url": "https://service.mail.qq.com/detail/0/75"},
    {"id": "meituan", "name": "美团", "category": "生活服务", "categoryKey": "lifestyle", "byline": "美团", "recommended": True, "kind": "thirdparty",
     "description": "到店餐饮、外卖、酒店与景点门票", "icon": "🍜", "color": "#FFC300",
     "status": "needs_setup", "hint": "走工作电脑浏览器打开美团官方页，不代付",
     "url": "https://www.meituan.com/"},
    {"id": "fliggy", "name": "飞猪旅行", "category": "旅行", "categoryKey": "lifestyle", "byline": "飞猪", "recommended": True, "kind": "thirdparty",
     "description": "机票、酒店、火车票、用车", "icon": "🐷", "color": "#FF6A00",
     "status": "needs_setup", "hint": "走工作电脑浏览器打开飞猪官方入口，选定后由你确认付款",
     "url": "https://www.fliggy.com/air/"},
    {"id": "amap-taxi", "name": "高德打车", "category": "出行", "categoryKey": "lifestyle", "byline": "高德", "recommended": True, "kind": "thirdparty",
     "description": "真实路线 + 拉起叫车页", "icon": "🚕", "color": "#00A6FF",
     "status": "needs_setup", "hint": "已能生成高德叫车深链，App 内完成下单",
     "url": "https://www.amap.com/"},
    {"id": "12306", "name": "铁路 12306", "category": "出行", "categoryKey": "lifestyle", "byline": "已接入", "recommended": False, "kind": "native",
     "description": "实时车次与二等座票价（已接入）", "icon": "🚄", "color": "#E64340",
     "status": "connected", "hint": "search_trains 工具实时查询，无需登录"},
    {"id": "trip", "name": "Trip.com", "category": "旅行", "categoryKey": "lifestyle", "byline": "已接入", "recommended": False, "kind": "native",
     "description": "实时航班报价与酒店房态（已接入）", "icon": "✈", "color": "#287DFA",
     "status": "connected", "hint": "search_flights / search_hotels 实时数据"},
]


# Only native integrations with a working invocation path get a toggle.
for app in APP_CATALOG:
    if app["kind"] == "native":
        CATALOG[app["id"]] = (app["name"], app["description"].removesuffix("（已接入）"))


class CanvasRunIn(BaseModel):
    type: str = ""
    connector: str = ""
    tool: str = ""
    arguments: dict | None = None
    automationId: str = ""
    context: dict | None = None


class CanvasStoreIn(BaseModel):
    userModule: str
    rev: int | None = None


def _canvas_store_dir():
    path = app_state().settings.data_dir / "canvas_store"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _valid_store_id(store_id: str) -> bool:
    return bool(store_id) and len(store_id) <= 64 and all(
        ch.isalnum() or ch in "-_" for ch in store_id
    )


@router.get("/canvas/store/{store_id}")
async def canvas_store_get(store_id: str, rev: str | None = None, user: User = CurrentUser):
    """按 store（可选 rev）取画布页面模块。

    对齐原版 `sand-canvas://frame/store/<store>?rev=…`：画布是带 ID 和版本的实体，
    不是一个每次现渲染的临时页面。取不到就让宿主回落内联示例。
    """
    import json as _json

    if not _valid_store_id(store_id):
        raise HTTPException(400, "Invalid store id")
    base = _canvas_store_dir()
    candidates = [base / f"{store_id}.json"]
    if rev:
        candidates.insert(0, base / f"{store_id}.{rev}.json")
    for path in candidates:
        if not path.exists():
            continue
        try:
            data = _json.loads(path.read_text("utf-8"))
        except Exception:  # noqa: BLE001 - 坏文件按不存在处理
            continue
        return {"store": store_id, "rev": data.get("rev"), "userModule": data.get("userModule", "")}
    raise HTTPException(404, "Canvas store not found")


class CanvasShareIn(BaseModel):
    ttl_hours: float | None = None


@router.post("/canvas/store/{store_id}/share")
async def canvas_set_share(store_id: str, body: CanvasShareIn, user: User = CurrentUser):
    """设置/清除分享有效期；ttl_hours 为空表示长期有效。"""
    from openmuse import canvas_store

    if not canvas_store.valid_store_id(store_id):
        raise HTTPException(400, "Invalid store id")
    try:
        return canvas_store.set_share_expiry(store_id, body.ttl_hours)
    except FileNotFoundError:
        raise HTTPException(404, "Canvas store not found")
    except ValueError as error:
        raise HTTPException(422, str(error))


@router.get("/canvas/share/{store_id}")
async def canvas_share_get(store_id: str, rev: str | None = None):
    """免鉴权的画布分享读取。

    原版画布能给出 `https://cursor.com/canvas/<store-id>` 这种对外地址；这里给分享页留一个
    只读入口：只能读已经存在于 store 里的版本，不能写、不能枚举；设过有效期的过期即 410。
    """
    from openmuse import canvas_store

    if not canvas_store.valid_store_id(store_id):
        raise HTTPException(400, "Invalid store id")
    data, reason = canvas_store.share_open(store_id, rev)
    if reason == "expired":
        raise HTTPException(410, "Canvas share expired")
    if data is None:
        raise HTTPException(404, "Canvas store not found")
    return {
        "store": store_id,
        "rev": data.get("rev"),
        "userModule": data.get("userModule", ""),
        "expires_at": data.get("expires_at"),
    }


@router.get("/canvas/share/{store_id}/versions")
async def canvas_share_versions(store_id: str):
    """免鉴权的版本列表：只返回 rev 与更新时间，不返回内容。"""
    import json as _json

    if not _valid_store_id(store_id):
        raise HTTPException(400, "Invalid store id")
    return {"store": store_id, "versions": _canvas_versions(store_id)}


def _canvas_versions(store_id: str) -> list[dict]:
    import json as _json
    import re as _re

    base = _canvas_store_dir()
    found: dict[int, float] = {}
    current = base / f"{store_id}.json"
    if current.exists():
        try:
            data = _json.loads(current.read_text("utf-8"))
            found[int(data.get("rev") or 0)] = float(data.get("updated_at") or 0)
        except Exception:  # noqa: BLE001
            pass
    for path in base.glob(f"{store_id}.*.json"):
        match = _re.fullmatch(_re.escape(store_id) + r"\.(\d+)\.json", path.name)
        if not match:
            continue
        rev = int(match.group(1))
        if rev in found:
            continue
        try:
            data = _json.loads(path.read_text("utf-8"))
            found[rev] = float(data.get("updated_at") or 0)
        except Exception:  # noqa: BLE001
            found[rev] = 0.0
    return [{"rev": rev, "updated_at": ts} for rev, ts in sorted(found.items(), reverse=True)]


@router.post("/canvas/store/{store_id}")
async def canvas_store_put(store_id: str, body: CanvasStoreIn, user: User = CurrentUser):
    """保存一版画布页面模块；旧版本按 rev 留档，便于对比与回滚。"""
    import json as _json
    import time as _time

    if not _valid_store_id(store_id):
        raise HTTPException(400, "Invalid store id")
    if not body.userModule or len(body.userModule) > 2_000_000:
        raise HTTPException(422, "Invalid canvas module")
    base = _canvas_store_dir()
    current = base / f"{store_id}.json"
    rev = body.rev
    if rev is None:
        rev = 1
        if current.exists():
            try:
                rev = int(_json.loads(current.read_text("utf-8")).get("rev") or 0) + 1
            except Exception:  # noqa: BLE001
                rev = 1
    payload = {"rev": rev, "userModule": body.userModule, "updated_at": _time.time(), "user_id": user.id}
    if current.exists():
        try:
            old = _json.loads(current.read_text("utf-8"))
            (base / f"{store_id}.{old.get('rev')}.json").write_text(
                _json.dumps(old, ensure_ascii=False), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001
            pass
    current.write_text(_json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "store": store_id, "rev": rev}


@router.get("/deeplink")
async def resolve_deeplink(url: str, user: User = CurrentUser):
    """解析 grokbot:// / orca:// 深链（只解析，不执行副作用）。"""
    from openmuse.deeplink import parse

    return parse(url)


@router.get("/screen/state")
async def screen_state(user: User = CurrentUser):
    """实时画面是否允许交互（对齐 sand:vnc-interactive / vnc-accepts-input）。

    默认只读；用户在「连接应用」里打开 computer 才允许操作。
    """
    state = app_state()
    # 默认只读：必须显式开启 screen_interactive 才允许在画面里操作（对齐原版的保守默认）
    interactive = bool(user.settings.get("computer", True)) and user.settings.get("screen_interactive") is True
    return {
        "interactive": interactive,
        "view_only": not interactive,
        "reason": "" if interactive else "默认只读；需要操作请在设置里开启 screen_interactive",
        "ws": "/screen",
    }


@router.get("/canvas/asset")
async def canvas_asset(name: str, user: User = CurrentUser):
    """画布 assets 通道：按文件名在用户上传里找真实文件。

    原版画布通过 getDocumentAssets({names}) 取素材；这里按 name 匹配 uploads.name，
    取不到才回落一个占位 PNG（保证画布不因缺图而崩）。
    """
    import base64

    from fastapi.responses import Response

    state = app_state()
    target = (name or "").strip()
    if target:
        row = state.db._one(
            "SELECT id, mime FROM uploads WHERE user_id = ? AND name = ? ORDER BY created_at DESC LIMIT 1",
            user.id, target,
        )
        if row is not None:
            from openmuse.files import upload_path

            path = upload_path(user.id, row["id"])
            if path.is_file():
                return Response(content=path.read_bytes(), media_type=row["mime"] or "application/octet-stream",
                                headers={"Cache-Control": "no-store"})
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAYAAADED76LAAAAFklEQVR42mP8z8BQz0AEYBxVSF+FABJADveWkH6oAAAAAElFTkSuQmCC"
    )
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


# Only native integrations with a working invocation path get a toggle.
for app in APP_CATALOG:
    if app["kind"] == "native":
        CATALOG[app["id"]] = (app["name"], app["description"].removesuffix("（已接入）"))


class CanvasRunIn(BaseModel):
    type: str = ""
    connector: str = ""
    tool: str = ""
    arguments: dict | None = None
    automationId: str = ""
    context: dict | None = None


class CanvasStoreIn(BaseModel):
    userModule: str
    rev: int | None = None


def _canvas_store_dir():
    path = app_state().settings.data_dir / "canvas_store"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _valid_store_id(store_id: str) -> bool:
    return bool(store_id) and len(store_id) <= 64 and all(
        ch.isalnum() or ch in "-_" for ch in store_id
    )


@router.get("/canvas/store/{store_id}")
async def canvas_store_get(store_id: str, rev: str | None = None, user: User = CurrentUser):
    """按 store（可选 rev）取画布页面模块。

    对齐原版 `sand-canvas://frame/store/<store>?rev=…`：画布是带 ID 和版本的实体，
    不是一个每次现渲染的临时页面。取不到就让宿主回落内联示例。
    """
    import json as _json

    if not _valid_store_id(store_id):
        raise HTTPException(400, "Invalid store id")
    base = _canvas_store_dir()
    candidates = [base / f"{store_id}.json"]
    if rev:
        candidates.insert(0, base / f"{store_id}.{rev}.json")
    for path in candidates:
        if not path.exists():
            continue
        try:
            data = _json.loads(path.read_text("utf-8"))
        except Exception:  # noqa: BLE001 - 坏文件按不存在处理
            continue
        return {"store": store_id, "rev": data.get("rev"), "userModule": data.get("userModule", "")}
    raise HTTPException(404, "Canvas store not found")


class CanvasShareIn(BaseModel):
    ttl_hours: float | None = None


@router.post("/canvas/store/{store_id}/share")
async def canvas_set_share(store_id: str, body: CanvasShareIn, user: User = CurrentUser):
    """设置/清除分享有效期；ttl_hours 为空表示长期有效。"""
    from openmuse import canvas_store

    if not canvas_store.valid_store_id(store_id):
        raise HTTPException(400, "Invalid store id")
    try:
        return canvas_store.set_share_expiry(store_id, body.ttl_hours)
    except FileNotFoundError:
        raise HTTPException(404, "Canvas store not found")
    except ValueError as error:
        raise HTTPException(422, str(error))


@router.get("/canvas/share/{store_id}")
async def canvas_share_get(store_id: str, rev: str | None = None):
    """免鉴权的画布分享读取。

    原版画布能给出 `https://cursor.com/canvas/<store-id>` 这种对外地址；这里给分享页留一个
    只读入口：只能读已经存在于 store 里的版本，不能写、不能枚举；设过有效期的过期即 410。
    """
    from openmuse import canvas_store

    if not canvas_store.valid_store_id(store_id):
        raise HTTPException(400, "Invalid store id")
    data, reason = canvas_store.share_open(store_id, rev)
    if reason == "expired":
        raise HTTPException(410, "Canvas share expired")
    if data is None:
        raise HTTPException(404, "Canvas store not found")
    return {
        "store": store_id,
        "rev": data.get("rev"),
        "userModule": data.get("userModule", ""),
        "expires_at": data.get("expires_at"),
    }


@router.get("/canvas/share/{store_id}/versions")
async def canvas_share_versions(store_id: str):
    """免鉴权的版本列表：只返回 rev 与更新时间，不返回内容。"""
    import json as _json

    if not _valid_store_id(store_id):
        raise HTTPException(400, "Invalid store id")
    return {"store": store_id, "versions": _canvas_versions(store_id)}


def _canvas_versions(store_id: str) -> list[dict]:
    import json as _json
    import re as _re

    base = _canvas_store_dir()
    found: dict[int, float] = {}
    current = base / f"{store_id}.json"
    if current.exists():
        try:
            data = _json.loads(current.read_text("utf-8"))
            found[int(data.get("rev") or 0)] = float(data.get("updated_at") or 0)
        except Exception:  # noqa: BLE001
            pass
    for path in base.glob(f"{store_id}.*.json"):
        match = _re.fullmatch(_re.escape(store_id) + r"\.(\d+)\.json", path.name)
        if not match:
            continue
        rev = int(match.group(1))
        if rev in found:
            continue
        try:
            data = _json.loads(path.read_text("utf-8"))
            found[rev] = float(data.get("updated_at") or 0)
        except Exception:  # noqa: BLE001
            found[rev] = 0.0
    return [{"rev": rev, "updated_at": ts} for rev, ts in sorted(found.items(), reverse=True)]


@router.post("/canvas/store/{store_id}")
async def canvas_store_put(store_id: str, body: CanvasStoreIn, user: User = CurrentUser):
    """保存一版画布页面模块；旧版本按 rev 留档，便于对比与回滚。"""
    import json as _json
    import time as _time

    if not _valid_store_id(store_id):
        raise HTTPException(400, "Invalid store id")
    if not body.userModule or len(body.userModule) > 2_000_000:
        raise HTTPException(422, "Invalid canvas module")
    base = _canvas_store_dir()
    current = base / f"{store_id}.json"
    rev = body.rev
    if rev is None:
        rev = 1
        if current.exists():
            try:
                rev = int(_json.loads(current.read_text("utf-8")).get("rev") or 0) + 1
            except Exception:  # noqa: BLE001
                rev = 1
    payload = {"rev": rev, "userModule": body.userModule, "updated_at": _time.time(), "user_id": user.id}
    if current.exists():
        try:
            old = _json.loads(current.read_text("utf-8"))
            (base / f"{store_id}.{old.get('rev')}.json").write_text(
                _json.dumps(old, ensure_ascii=False), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001
            pass
    current.write_text(_json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "store": store_id, "rev": rev}


@router.get("/canvas/asset")
async def canvas_asset(name: str, user: User = CurrentUser):
    """画布 assets 通道：返回一个小 PNG（真实文件可从 uploads 取，这里先给占位）。"""
    import base64
    from fastapi.responses import Response
    # 8x8 纯色 PNG，足够验证宿主 assets 通道
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAYAAADED76LAAAAFklEQVR42mP8z8BQz0AEYBxVSF+FABJADveWkH6oAAAAAElFTkSuQmCC"
    )
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/canvas/run")
async def canvas_run(body: CanvasRunIn, user: User = CurrentUser):
    """画布里发起的连接器调用 / 例行任务。

    原版由 Electron 主进程执行；浏览器宿主收到 postMessage 后转发到这里。
    已接入的连接器真执行并回传结果，未接入的明确回报原因，避免画布按钮点了没反应。
    """
    import logging

    log = logging.getLogger("openmuse")
    log.info("canvas run: %s %s.%s", body.type, body.connector, body.tool)
    tool = (body.tool or "").strip()
    arguments = body.arguments or {}
    is_train = body.connector == "12306" or tool.startswith(("search_trains", "train_", "query_train", "mcp_12306"))
    if is_train and not user.settings.get("12306", True):
        return {"ok": False, "ran": False, "connector": "12306", "reason": "铁路 12306 已停用"}
    if is_train:
        from openmuse import mcp_bridge

        try:
            text = await mcp_bridge.call_12306(tool or "search_trains", arguments)
        except Exception as exc:  # noqa: BLE001 - 画布要拿到可读原因而不是 500
            log.warning("canvas run 12306 failed: %s", exc)
            return {"ok": False, "ran": False, "connector": "12306", "tool": tool,
                    "reason": f"12306 调用失败：{exc}"}
        return {"ok": True, "ran": True, "connector": "12306", "tool": tool,
                "result": text[:4000], "arguments": arguments}
    return {"ok": True, "ran": False, "connector": body.connector or "unknown", "tool": tool,
            "reason": "该连接器尚未接入画布调用"}


@router.get("/apps")
async def list_apps(user: User = CurrentUser):
    apps = []
    for item in APP_CATALOG:
        entry = dict(item)
        if entry["kind"] == "native":
            entry["status"] = "connected" if user.settings.get(entry["id"], True) else "disabled"
        apps.append(entry)
    # 分类顺序对齐原版面板：全部 / Mac / 密码管理器 / 效率 / 通信 / 设计与媒体 / 开发者工具 / 数据与分析 / 销售 / 营销 / 财务 / 更多
    return {"apps": apps, "categories": [
        {"key": "all", "label": "全部"}, {"key": "mac", "label": "Mac"},
        {"key": "credentials", "label": "密码管理器"}, {"key": "productivity", "label": "效率"},
        {"key": "communication", "label": "通信"}, {"key": "design", "label": "设计与媒体"},
        {"key": "code", "label": "开发者工具"}, {"key": "data", "label": "数据与分析"},
        {"key": "sales", "label": "销售"}, {"key": "marketing", "label": "营销"},
        {"key": "finance", "label": "财务"}, {"key": "more", "label": "更多"},
    ]}


@router.get("/connectors")
async def connectors(user: User = CurrentUser):
    capabilities = (await device_snapshot(user))["capabilities"]
    return {"connectors": [
        {"id": key, "name": name, "description": description,
         "enabled": bool(user.settings.get(key, True)),
         "available": capabilities.get("browser" if key == "mail" else key, True)}
        for key, (name, description) in CATALOG.items()
    ]}


@router.patch("/connectors/{key}")
async def toggle_connector(key: Connector, body: ConnectorSetting, user: User = CurrentUser):
    return await connectors(app_state().db.update_settings(user.id, {key: body.enabled}))


@router.post("/connectors/mail/{chat_id}/open")
async def open_webmail(chat_id: str, user: User = CurrentUser):
    chat = own_chat(user, chat_id)
    if not user.settings.get("mail", True) or not (await device_snapshot(user))["capabilities"]["browser"]:
        raise HTTPException(409, "请先开启网页邮箱和工作电脑浏览器。")
    session = await open_session(chat)
    browser = await session.browser()
    if browser is None:
        raise HTTPException(409, "该对话没有工作电脑。")
    handoff = app_state().browser_handoff
    try:
        async with asyncio.timeout(25):
            await handoff.observe_plan(user.id, session.id)
            async with handoff.agent_action(user.id, session.id):
                await browser.perform("navigate", {"url": "https://mail.qq.com/"})
    except Exception as error:
        raise HTTPException(409, "QQ 邮箱暂时打不开，请检查工作电脑后重试。") from error
    return {"ok": True}
