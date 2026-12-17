"""Professional `browser-use` v1.x Web Automation Bridge sharing our persistent Chrome CDP.

Key architectural guarantees:
1. Attaches via `Browser(cdp_url=..., keep_alive=True)` to the EXACT same isolated Chrome managed
   by `PersistentCloudBrowser` -> 100% shared logins/cookies, zero duplicate Chrome lock conflicts,
   and live real-time visibility from mobile `ComputerSheet` (`WS /api/control`).
2. Respects `BrowserHandoffLock` so AI actions NEVER race with human mobile takeover.
3. Registers a native `request_human_takeover` action inside `browser-use`: whenever the agent hits
   a login wall, QR code, captcha, or payment step, it cleanly hands control back to our mobile UI.
4. Uses whatever OpenAI-compatible model the user configured (e.g. `deepseek4.1flash1017`, `qwen3.8-max`).
"""
from __future__ import annotations

import asyncio
import contextlib
import time
import json
import secrets

import httpx
import websockets
from typing import Any

from .browser_handoff import PersistentCloudBrowser
from .planner import CloudModelPlanner


@contextlib.asynccontextmanager
async def surface_endpoint(browser):
    """Give browser-use a short-lived local CDP endpoint scoped to the selected tab."""
    target = browser.surface_id
    if not target:
        raise RuntimeError("未分配当前 Bot 的标签页")
    async with httpx.AsyncClient(trust_env=False, timeout=3) as client:
        upstream = (await client.get(browser.cdp_http_url + "/json/version")).json()["webSocketDebuggerUrl"]
    allowed = browser._cdp.allowed_targets
    focus = [target]
    token = "/" + secrets.token_hex(20)

    async def serve(ws):
        if ws.request.path != token:
            return
        async with websockets.connect(upstream, ping_interval=None, proxy=None, max_size=16 << 20) as chrome:
            pending = {}
            async def requests():
                async for raw in ws:
                    msg = json.loads(raw)
                    params = msg.get("params") or {}
                    method = msg.get("method")
                    # The harness asks for a blank tab at startup. Bind that request to our live tab.
                    if method == "Target.createTarget" and params.get("url", "") in ("", "about:blank"):
                        await ws.send(json.dumps({"id": msg["id"], "result": {"targetId": target}}))
                    elif (params.get("targetId",target) not in allowed or method in {
                            "Browser.close","Page.close","Target.closeTarget","Target.disposeBrowserContext",
                            "Target.createBrowserContext","Target.setAutoAttach","Target.attachToBrowserTarget"}
                            or method=="Target.createTarget" and not params.get("url","").startswith(("https://","http://"))):
                        await ws.send(json.dumps({"id":msg["id"],"error":{"code":-32000,"message":"只允许当前 Bot 的标签页"}}))
                    else:
                        if method in ("Target.createTarget","Target.activateTarget"):
                            pending[msg["id"]] = params.get("targetId")
                        await chrome.send(raw)

            async def responses():
                async for raw in chrome:
                    msg = json.loads(raw)
                    params = msg.get("params") or {}
                    result = msg.get("result") or {}
                    if msg.get("id") in pending:
                        tid = pending.pop(msg["id"]) or result.get("targetId")
                        if tid and "error" not in msg:
                            allowed.add(tid)
                            focus[0] = tid
                    info = params.get("targetInfo",params)
                    tid = info.get("targetId")
                    if tid and tid not in allowed:
                        if info.get("openerId") not in allowed or info.get("type")!="page":
                            continue
                        allowed.add(tid)
                        focus[0] = tid
                    if msg.get("method")=="Target.targetDestroyed":
                        allowed.discard(tid)
                    if "targetInfos" in result:
                        result["targetInfos"] = [t for t in result["targetInfos"] if t["targetId"] in allowed]
                        raw = json.dumps(msg)
                    await ws.send(raw)

            tasks = [asyncio.create_task(requests()), asyncio.create_task(responses())]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async with websockets.serve(serve, "127.0.0.1", 0, ping_interval=None, max_size=16 << 20) as server:
        try:
            yield f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}{token}"
        finally:
            if focus[0] != target and focus[0] in allowed:
                with contextlib.suppress(Exception):
                    await browser._cdp.switch(focus[0])
                    await browser._sync_meta()


async def run_batches(agent, browser, max_steps, takeover):
    async def snapshot():
        return await browser._cdp.eval_json("""[location.href,document.getElementsByTagName('*').length,
            document.body?.innerText?.length,scrollY,document.activeElement?.outerHTML.slice(0,120),
            document.activeElement?.getBoundingClientRect().toJSON(),document.querySelectorAll('dialog[open],[aria-modal=true]').length,
            document.body?.innerText?.slice(0,4000)]""")

    stalled = 0
    remaining = min(20, max(2, max_steps))
    before = await snapshot()
    while remaining:
        complete = isinstance(before,list) and len(before)>=4
        batch = min(6 if complete else 2, remaining)
        history = await agent.run(max_steps=batch)
        if takeover or history.is_successful() is True:
            return history
        if getattr(history, "status", "") in ("timeout", "error"):
            raise RuntimeError("browser-use 未完成操作")
        after = await snapshot()
        remaining -= batch
        changed = complete and await browser._cdp.adopt_newest_tab_if_opened()
        stalled = stalled+1 if not changed and before==after and not (len(after or [])>6 and after[6]) else 0
        if stalled >= (2 if complete else 1) or not remaining:
            return history
        before = after
        agent.add_new_task("沿用同一标签页继续原任务。已执行的操作不要重复，遇到登录或支付立即请求接管。")
    return history


def choose_model(cfg, use_vision=None):
    primary = cfg["model"]
    model = (cfg.get("vision_model") or primary) if use_vision is True else primary
    text_only = model.lower().startswith(("deepseek-v","qwen-plus","qwen-turbo","qwen-max","deepseek-r"))
    if "dashscope" in cfg.get("base_url",""):
        text_only |= not any(tag in model.lower() for tag in ("vl","omni","vision","qwen3.5","qwen3.6"))
    return model, use_vision is not False and not text_only


class BrowserUseTakeoverSignal(Exception):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


class BrowserUseBridge:
    """Runs multi-step visual web tasks via `browser-use` attached to our shared persistent Chrome."""

    def __init__(self, browser: PersistentCloudBrowser, planner: CloudModelPlanner) -> None:
        self.browser = browser
        self.planner = planner

    @staticmethod
    def is_available() -> bool:
        try:
            import browser_use  # noqa: F401
            return True
        except Exception:
            return False

    async def run_task(
        self,
        *,
        run_id: str,
        bot_id: str = "bot-guide",
        goal: str,
        start_url: str = "",
        max_steps: int = 12,
        timeout_sec: float = 150.0,
        use_vision: bool | None = None,
    ) -> dict[str, Any]:
        browser = self.browser.for_bot(bot_id)
        cfg = self.planner.current_config()
        if not cfg.get("api_key"):
            return {"ok": False, "error": "尚未配置大模型 API Key，无法启动 browser-use 网页引擎。"}

        try:
            from browser_use import Agent, Browser, ChatOpenAI, Tools
        except Exception as exc:
            return {
                "ok": False,
                "fallback": True,
                "error": f"browser-use 尚未就绪（{exc}），请改用内置 browser_navigate / browser_read_page 工具继续。",
            }

        # Wait until user isn't actively touching the screen, then attach to our shared Chrome CDP!
        async with browser.handoff.agent_action(run_id):
            cdp_url = await browser.get_cdp_http_url()
            if not cdp_url:
                return {
                    "ok": False,
                    "fallback": True,
                    "error": "当前浏览器运行在非 CDP 模式下，请改用内置 browser_* 工具继续。",
                }

            if start_url.strip() and browser.status_summary()["url"] in ("", "about:blank"):
                target = start_url.strip()
                if not target.startswith(("http://", "https://", "about:", "data:")):
                    target = "https://" + target
                with contextlib.suppress(Exception):
                    if browser._cdp is not None:
                        await browser._cdp.navigate(target)
                        await browser._sync_meta()

            takeover_holder: dict[str, str] = {}
            custom_tools = Tools()

            @custom_tools.action(
                "当网页遇到需要登录账号、微信/QQ扫码、短信验证码、图形滑块或付款确认时调用，立即停止瞎点并把屏幕移交给用户在手机上接管操作。"
            )
            async def request_human_takeover(reason: str = "login", message: str = "当前页面需要你在手机上接管完成登录或验证") -> str:
                takeover_holder["reason"] = reason or "login"
                takeover_holder["message"] = message or "当前页面需要你在手机上接管操作"
                return "已触发手机端接管请求，请立即结束当前子任务并等待用户完成验证。"

            @custom_tools.action("遇到扫码登录时调用，立即结束网页子任务并由主引擎高清直发当前二维码")
            async def capture_qr_to_chat() -> str:
                takeover_holder["reason"] = "qr_to_chat"
                return "请立即停止网页操作，返回主引擎发送二维码。"

            @custom_tools.action("仅查询当前站点密码箱条目名称，需要盲填时结束子任务交主引擎 browser_fill_credential")
            async def vault_list_logins() -> str:
                await browser._sync_meta()
                entries = self.planner.db.vault.list_website_logins(browser.status_summary()["url"])
                return json.dumps([item["name"] for item in entries],ensure_ascii=False)

            model, vision = choose_model(cfg,use_vision)
            base_url = cfg["base_url"].rstrip("/")
            if base_url.endswith("/chat/completions"):
                base_url = base_url[: -len("/chat/completions")]

            llm = ChatOpenAI(
                model=model,
                api_key=cfg["api_key"],
                base_url=base_url,
                temperature=0.1,
            )

            cur_stat = browser.status_summary()
            extend_sys = (
                "你是挂载在 Grok Bot 云电脑上的专业网页操作执行器。\n"
                f"当前浏览器已打开页面：URL={cur_stat.get('url')}，标题={cur_stat.get('title')}。\n"
                "重要规则：\n"
                "1. 如果当前页面已经处于登录态（例如 QQ 邮箱收件箱），绝不要重新跳转到登录页覆盖！\n"
                "2. 扫码二维码调用 capture_qr_to_chat，密码登录先查 vault_list_logins。遇到其他登录墙、滑块/短信验证码或支付确认，立即调用 `request_human_takeover` 停止并交由手机端用户处理。\n"
                "3. 拿到目标信息或完成操作后，请用简洁准确的中文结构化总结页面上的真实结果（如表格数据请完整带回，绝不编造）。"
            )

            t0 = time.perf_counter()
            try:
                async with surface_endpoint(browser) as endpoint:
                    bu_browser = Browser(cdp_url=endpoint, keep_alive=True)
                    agent = Agent(task=goal, llm=llm, browser=bu_browser, tools=custom_tools,
                                  extend_system_message=extend_sys, highlight_actions=False, judge=False, use_vision=vision)
                    try:
                        history = await asyncio.wait_for(
                            run_batches(agent, browser, int(max_steps), takeover_holder), timeout=timeout_sec)
                    finally:
                        with contextlib.suppress(Exception):
                            await asyncio.wait_for(agent.close(), timeout=8)
                        # keep_alive keeps the daemon across batches, stop it before releasing the surface.
                        with contextlib.suppress(Exception):
                            await asyncio.wait_for(bu_browser.stop(), timeout=10)
            except asyncio.TimeoutError:
                await browser._sync_meta()
                return {
                    "ok": False,
                    "timeout": True,
                    "error": f"browser-use 执行超时（>{int(timeout_sec)}s），请用 browser_screenshot 查看当前页面或简化目标。",
                    "url": browser.status_summary().get("url"),
                }
            except Exception as exc:
                await browser._sync_meta()
                return {
                    "ok": False,
                    "fallback": True,
                    "error": f"browser-use 执行异常：{str(exc)[:240]}（可自动改用内置 browser_read_page / browser_click 继续）",
                    "url": browser.status_summary().get("url"),
                }

            # Re-sync our native CDP metadata so next turns know the exact latest URL & title!
            with contextlib.suppress(Exception):
                if browser._cdp is not None:
                    await browser._cdp.adopt_newest_tab_if_opened()
                await browser._sync_meta()

            if takeover_holder.get("reason")=="qr_to_chat":
                return {"ok":True,"request_qr":True}
            if takeover_holder:
                raise BrowserUseTakeoverSignal(
                    reason=takeover_holder.get("reason", "login"),
                    message=takeover_holder.get("message", "需要你在手机上接管云浏览器"),
                )

            final_text = ""
            with contextlib.suppress(Exception):
                if hasattr(history, "final_result"):
                    final_text = str(history.final_result() or "")
            if not final_text:
                with contextlib.suppress(Exception):
                    if hasattr(history, "extracted_content"):
                        parts = history.extracted_content() or []
                        final_text = "\n".join(str(p) for p in parts if p)
            if not final_text:
                final_text = str(history)[:3000]

            step_count = getattr(history, "steps", 0)

            stat = browser.status_summary()
            if hasattr(history, "is_successful") and history.is_successful() is not True:
                return {"ok": False, "fallback": True, "error": "browser-use 未完成任务", "result": final_text[:1200]}
            return {
                "ok": True,
                "engine": "browser-use", "surface_id": browser.surface_id,
                "steps": step_count,
                "elapsed_sec": round(time.perf_counter() - t0, 1),
                "url": stat.get("url"),
                "title": stat.get("title"),
                "result": final_text,
            }
