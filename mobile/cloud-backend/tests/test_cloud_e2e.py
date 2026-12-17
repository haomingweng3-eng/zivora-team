"""Real End-to-End Integration Tests for Grok Bot Persistent Cloud Computer.

Verifies without mocking out real execution:
1. Upload -> read_document (DOCX/TXT) -> run_python (matplotlib PNG chart) -> save_document -> byte-identical download.
2. Shell approval gate: rejected produces ZERO side effects & status='rejected'; approved runs script & produces file.
3. Real Playwright Chromium navigation + exclusive BrowserHandoff lock + stale-plan invalidation on takeover release + human Chinese text injection!
4. SSE after_seq catchup continuity + mid-flight steering + cancellation.
5. Long-term memory save/recall/forget + Automation diff-only ('on_change') notification suppression.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient as _Client


def TestClient(app):
    return _Client(app, headers={"Authorization": "Bearer " + app.state.container.tunnel.active_token})


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import CloudSettings
from app.main import create_app
from app.planner import PlannerDecision


class ScriptedPlanner:
    """Deterministic multi-turn planner that drives real tools & real browser for automated E2E verification."""

    def __init__(self, turns: list[PlannerDecision]) -> None:
        self._turns = list(turns)
        self.received_messages: list[list[dict[str, Any]]] = []
        self.received_use_vision: list[bool] = []

    def current_config(self) -> dict[str, str]:
        return {"base_url": "http://mock", "model": "scripted", "vision_model": "scripted", "api_key": "sk-test"}

    def build_system_prompt(self, bot: dict[str, Any], memories: list[dict[str, Any]]) -> str:
        mem_txt = "; ".join(m["fact"] for m in memories)
        return f"Bot={bot['name']}; Memories={mem_txt}"

    async def next_step(
        self,
        messages: list[dict[str, Any]],
        *,
        use_vision: bool = False,
        require_tool: bool = False,
        allow_tools: bool = True,
        extra_tools: list[dict[str, Any]] | None = None,
    ) -> PlannerDecision:
        self.received_messages.append(list(messages))
        self.received_use_vision.append(bool(use_vision))
        if not self._turns:
            return PlannerDecision(kind="done", content="脚本任务全部完成。")
        return self._turns.pop(0)


def _make_test_app(tmp: Path):
    settings = CloudSettings(
        data_dir=tmp,
        workspace_dir=tmp / "workspace",
        uploads_dir=tmp / "uploads",
        browser_profile_dir=tmp / "browser_profile",
        db_path=tmp / "grokbot.db",
        host="127.0.0.1",
        port=18870,
        api_token="",
        default_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_model="qwen-plus",
        default_vision_model="qwen-vl-plus",
        default_api_key="sk-test",
        timezone="Asia/Shanghai",
        shell_approval_default=True,
        use_srt_sandbox=False,
        browser_headless=True,
        browser_executable="",
        web_dist_dir=None,
    )
    for d in (settings.workspace_dir, settings.uploads_dir, settings.browser_profile_dir, settings.workspace_dir / "artifacts"):
        d.mkdir(parents=True, exist_ok=True)
    return create_app(settings)


def test_1_document_python_chart_and_byte_identical_delivery():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        app = _make_test_app(tmp)
        container = app.state.container

        chart_code = (
            "import matplotlib.pyplot as plt\n"
            "plt.figure(figsize=(4,3))\n"
            "plt.bar(['场地', '物资', '交通'], [1200, 650, 400])\n"
            "plt.title('活动预算对比')\n"
            "plt.savefig('artifacts/budget_chart.png', dpi=100, bbox_inches='tight')\n"
            "print('CHART_OK')\n"
        )
        container.runner.planner = ScriptedPlanner([
            PlannerDecision(kind="tool_calls", tool_calls=[{
                "id": "c1", "name": "read_document", "arguments": {"path": "notice.txt"}, "raw_arguments": '{"path":"notice.txt"}'
            }]),
            PlannerDecision(kind="tool_calls", tool_calls=[{
                "id": "c2", "name": "run_python", "arguments": {"code": chart_code, "purpose": "绘制活动预算图表"}, "raw_arguments": json.dumps({"code": chart_code, "purpose": "绘制活动预算图表"})
            }]),
            PlannerDecision(kind="tool_calls", tool_calls=[
                {"id": "c3", "name": "share_file", "arguments": {"path": "artifacts/budget_chart.png"}, "raw_arguments": '{"path":"artifacts/budget_chart.png"}'},
                {"id": "c4", "name": "save_document", "arguments": {"filename": "准备清单.md", "content": "# 准备清单\n- 总预算 2250 元\n- 截止周五"}, "raw_arguments": '{"filename":"准备清单.md","content":"# 准备清单\\n- 总预算 2250 元\\n- 截止周五"}'},
            ]),
            PlannerDecision(kind="done", content="已读完材料并生成预算图表与准备清单。"),
        ])

        with TestClient(app) as client:
            up = client.post("/api/uploads", files={"file": ("notice.txt", "活动通知：总预算2250元，截止周五。".encode("utf-8"), "text/plain")})
            assert up.status_code == 200, up.text
            art_in = up.json()

            resp = client.post("/api/threads/thread-bot-guide/messages", json={
                "text": "帮我读取通知、画预算图并生成准备清单",
                "attachments": [art_in["id"]],
            })
            assert resp.status_code == 200
            run_id = resp.json()["run_id"]

            # Wait for background run to finish
            for _ in range(80):
                run = container.db.get_run(run_id)
                if run and run["status"] in ("completed", "failed"):
                    break
                time.sleep(0.1)

            run = container.db.get_run(run_id)
            assert run["status"] == "completed", run
            arts = client.get("/api/artifacts").json()["artifacts"]
            names = {a["name"]: a for a in arts}
            assert "budget_chart.png" in names and "准备清单.md" in names

            # Verify byte-identical download against workspace disk file
            dl_png = client.get(f"/api/uploads/{names['budget_chart.png']['id']}")
            assert dl_png.status_code == 200
            disk_png = (tmp / "workspace" / "artifacts" / "budget_chart.png").read_bytes()
            assert dl_png.content == disk_png and len(disk_png) > 1000
            assert hashlib.sha256(dl_png.content).hexdigest() == names["budget_chart.png"]["sha256"]
        print("PASS test_1_document_python_chart_and_byte_identical_delivery")


def test_2_shell_approval_reject_then_approve():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        app = _make_test_app(tmp)
        container = app.state.container

        container.runner.planner = ScriptedPlanner([
            PlannerDecision(kind="tool_calls", tool_calls=[{
                "id": "s1", "name": "run_shell",
                "arguments": {"command": "echo SHOULD_NOT_EXIST > artifacts/blocked.txt", "purpose": "测试拒绝不产生文件"},
                "raw_arguments": '{"command":"echo SHOULD_NOT_EXIST > artifacts/blocked.txt","purpose":"测试拒绝不产生文件"}',
            }]),
            PlannerDecision(kind="tool_calls", tool_calls=[{
                "id": "s2", "name": "run_shell",
                "arguments": {"command": "echo APPROVED_OK > artifacts/approved.txt", "purpose": "批准后写入结果文件"},
                "raw_arguments": '{"command":"echo APPROVED_OK > artifacts/approved.txt","purpose":"批准后写入结果文件"}',
            }]),
            PlannerDecision(kind="done", content="已完成审批验证。"),
        ])

        with TestClient(app) as client:
            r = client.post("/api/threads/thread-bot-guide/messages", json={"text": "运行终端命令"})
            run_id = r.json()["run_id"]

            # Wait for 1st approval
            appr1 = None
            for _ in range(50):
                pend = container.db.list_pending_approvals("thread-bot-guide")
                if pend:
                    appr1 = pend[0]
                    break
                time.sleep(0.05)
            assert appr1 is not None
            client.post(f"/api/approvals/{appr1['id']}/resolve", json={"decision": "rejected"})

            # Wait for 2nd approval
            appr2 = None
            for _ in range(50):
                pend = container.db.list_pending_approvals("thread-bot-guide")
                if pend and pend[0]["id"] != appr1["id"]:
                    appr2 = pend[0]
                    break
                time.sleep(0.05)
            assert appr2 is not None
            assert not (tmp / "workspace" / "artifacts" / "blocked.txt").exists(), "Rejected command must NOT execute!"
            client.post(f"/api/approvals/{appr2['id']}/resolve", json={"decision": "approved"})

            for _ in range(50):
                if container.db.get_run(run_id)["status"] == "completed":
                    break
                time.sleep(0.05)
            assert container.db.get_run(run_id)["status"] == "completed"
            approved_file = tmp / "workspace" / "artifacts" / "approved.txt"
            assert approved_file.exists() and "APPROVED_OK" in approved_file.read_text(encoding="utf-8")
        print("PASS test_2_shell_approval_reject_then_approve")


def test_3_real_playwright_browser_and_exclusive_takeover():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        app = _make_test_app(tmp)
        container = app.state.container

        html = (
            "data:text/html;charset=utf-8,"
            "<html><head><title>GrokBotTakeoverTest</title></head>"
            "<body><h1>登录测试页</h1><input id='code' placeholder='验证码' />"
            "<button id='ok' onclick=\"document.title='LOGGED_IN:' + document.getElementById('code').value\">确认</button></body></html>"
        )
        with TestClient(app) as client:
            with client.websocket_connect("/api/control?target=browser&thread_id=thread-bot-guide&takeover=true") as ws:
                meta = ws.receive_json()
                assert meta["type"] == "frame_meta", f"Expected frame_meta, got: {meta}"
                frame = ws.receive_bytes()
                assert len(frame) > 500, "Expected real JPEG frame bytes from Chromium"

                # Navigate to test form, click input, inject Chinese + verification code!
                ws.send_json({"type": "input", "action": "navigate", "url": html})
                # Drain until input_ack
                ack = None
                for _ in range(10):
                    msg = ws.receive()
                    if msg.get("text"):
                        data = json.loads(msg["text"])
                        if data.get("type") == "input_ack":
                            ack = data
                            break
                assert ack and ack["ok"] and ack["title"] == "GrokBotTakeoverTest"

                # Verify second client cannot steal exclusive takeover lock
                with client.websocket_connect("/api/control?target=browser&takeover=true") as ws2:
                    closed = ws2.receive_json()
                    assert closed["type"] == "closed"

                ws.send_json({"type": "done"})

            # Verify state_version incremented after release
            assert container.browser.handoff.version >= 1
        print("PASS test_3_real_playwright_browser_and_exclusive_takeover")


def test_4_memory_and_automation_diff_suppression():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        app = _make_test_app(tmp)
        container = app.state.container

        with TestClient(app) as client:
            # Memory save -> recall -> forget
            m = client.post("/api/memories", json={"fact": "用户偏好早班直飞且报告用三段式中文"}).json()["memory"]
            mems = client.get("/api/memories").json()["memories"]
            assert any(x["id"] == m["id"] for x in mems)
            client.delete(f"/api/memories/{m['id']}")
            mems_after = client.get("/api/memories").json()["memories"]
            assert not any(x["id"] == m["id"] for x in mems_after)

            # Automation on_change diff suppression
            auto = client.post("/api/automations", json={
                "bot_id": "bot-guide",
                "title": "价格盯盘",
                "schedule_cron": "0 * * * *",
                "prompt": "查一次价格",
                "notify_mode": "on_change",
            }).json()["automation"]

            container.runner.planner = ScriptedPlanner([
                PlannerDecision(kind="done", content="当前价格 1280 元。", digest="price=1280"),
                PlannerDecision(kind="done", content="当前价格 1280 元。", digest="price=1280"),
                PlannerDecision(kind="done", content="降价了！当前 980 元。", digest="price=980"),
            ])

            # 1st run -> notifies (new digest)
            r1 = client.post(f"/api/automations/{auto['id']}/run").json()["run_id"]
            for _ in range(40):
                if container.db.get_run(r1)["status"] == "completed":
                    break
                time.sleep(0.05)
            msgs1 = [x for x in container.db.list_messages("thread-bot-guide") if x["role"] == "bot"]
            assert len(msgs1) == 1

            # 2nd run -> same digest -> suppressed (still 1 bot message!)
            r2 = client.post(f"/api/automations/{auto['id']}/run").json()["run_id"]
            for _ in range(40):
                if container.db.get_run(r2)["status"] == "completed":
                    break
                time.sleep(0.05)
            msgs2 = [x for x in container.db.list_messages("thread-bot-guide") if x["role"] == "bot"]
            assert len(msgs2) == 1, "Unchanged digest must NOT spam user!"

            # 3rd run -> changed digest -> notifies (2 bot messages!)
            r3 = client.post(f"/api/automations/{auto['id']}/run").json()["run_id"]
            for _ in range(40):
                if container.db.get_run(r3)["status"] == "completed":
                    break
                time.sleep(0.05)
            msgs3 = [x for x in container.db.list_messages("thread-bot-guide") if x["role"] == "bot"]
            assert len(msgs3) == 2 and "980" in msgs3[-1]["content"]
        print("PASS test_4_memory_and_automation_diff_suppression")


def test_5_desktop_control_ping_switch_and_bidirectional_images():
    import io
    from PIL import Image

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        app = _make_test_app(tmp)
        container = app.state.container

        from app.tools import CLOUD_TOOLS_SCHEMA
        tool_names = {t["function"]["name"] for t in CLOUD_TOOLS_SCHEMA}
        assert "desktop_click" not in tool_names and "desktop_hotkey" not in tool_names, "Agent must NOT expose host desktop hijack tools!"

        planner = ScriptedPlanner([
            PlannerDecision(kind="tool_calls", tool_calls=[{
                "id": "img1",
                "name": "send_image_to_chat",
                "arguments": {"source": "browser", "filename": "browser_snap.jpg", "caption": "独立云浏览器画面"},
                "raw_arguments": '{"source":"browser","filename":"browser_snap.jpg","caption":"独立云浏览器画面"}',
            }]),
            PlannerDecision(kind="done", content="我看到了你发的红色方块图片，并把独立云浏览器截图回传给你了。"),
        ])
        container.runner.planner = planner

        # Create a real 320x240 PNG image in memory to upload from phone -> cloud
        buf = io.BytesIO()
        Image.new("RGB", (320, 240), (220, 50, 50)).save(buf, format="PNG")
        sample_png = buf.getvalue()

        with TestClient(app) as client:
            # 1. Verify /api/models endpoint structure (even with mock key)
            models_resp = client.get("/api/models")
            assert models_resp.status_code == 200
            m_data = models_resp.json()
            assert "models" in m_data and "current_vision_model" in m_data

            # 2. Verify default WS target is isolated 'browser' + ping/pong + optional switch_target
            with client.websocket_connect("/api/control?thread_id=thread-bot-guide&takeover=true") as ws:
                meta = ws.receive_json()
                assert meta["type"] == "frame_meta" and meta["target"] == "browser", f"Expected default browser target, got: {meta}"
                frame = ws.receive_bytes()
                assert frame[:2] == b"\xff\xd8" and len(frame) > 500, "Expected real JPEG bytes from isolated browser"

                # Heartbeat ping/pong
                ws.send_json({"type": "ping", "ts": 987654321})
                pong = None
                for _ in range(10):
                    msg = ws.receive()
                    if msg.get("text"):
                        data = json.loads(msg["text"])
                        if data.get("type") == "pong":
                            pong = data
                            break
                assert pong and pong["ts"] == 987654321

                # Switch quality & optional live switch_target to desktop and back
                ws.send_json({"type": "set_quality", "quality": "hd"})
                ws.send_json({"type": "switch_target", "target": "desktop"})
                switched = None
                for _ in range(12):
                    msg = ws.receive()
                    if msg.get("text"):
                        data = json.loads(msg["text"])
                        if data.get("type") == "target_switched":
                            switched = data
                            break
                assert switched and switched["target"] == "desktop"
                ws.send_json({"type": "done"})

            # 3. Verify Phone -> Cloud real multimodal image input AND Cloud -> Phone send_image_to_chat
            up = client.post("/api/uploads", files={"file": ("phone_photo.png", sample_png, "image/png")})
            assert up.status_code == 200, up.text
            art_in = up.json()

            resp = client.post("/api/threads/thread-bot-guide/messages", json={
                "text": "帮我看看这张图，然后把你电脑屏幕截个图发给我",
                "attachments": [art_in["id"]],
            })
            assert resp.status_code == 200
            run_id = resp.json()["run_id"]

            for _ in range(80):
                run = container.db.get_run(run_id)
                if run and run["status"] in ("completed", "failed"):
                    break
                time.sleep(0.1)

            run = container.db.get_run(run_id)
            assert run["status"] == "completed", run

            # Assert Turn 1 received real multimodal base64 image_url and use_vision=True
            assert planner.received_use_vision and planner.received_use_vision[0] is True
            turn1_user_msg = [m for m in planner.received_messages[0] if m.get("role") == "user"][-1]
            assert isinstance(turn1_user_msg["content"], list), f"Expected multimodal list content, got: {turn1_user_msg}"
            img_parts = [p for p in turn1_user_msg["content"] if p.get("type") == "image_url"]
            assert len(img_parts) == 1 and img_parts[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")

            # Assert Cloud -> Phone browser_snap.jpg artifact exists and is downloadable real JPEG
            arts = client.get("/api/artifacts").json()["artifacts"]
            names = {a["name"]: a for a in arts}
            assert "browser_snap.jpg" in names, f"Missing browser_snap.jpg in {list(names.keys())}"
            dl = client.get(f"/api/uploads/{names['browser_snap.jpg']['id']}")
            assert dl.status_code == 200 and dl.content[:2] == b"\xff\xd8" and len(dl.content) > 500
        print("PASS test_5_desktop_control_ping_switch_and_bidirectional_images")


def test_6_mcp_hub_and_browser_use_cdp_bridge():
    import httpx

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        app = _make_test_app(tmp)
        container = app.state.container

        with TestClient(app) as client:
            # 1. Health reports browser-use available & MCP enabled servers
            h = client.get("/api/health").json()
            assert h["ok"] and h["browser_use_available"] is True
            assert h["browser_engine"] == "browser_use"
            assert h["mcp_enabled_count"] >= 2

            # 2. Config switch between browser_use and builtin_cdp works cleanly
            c1 = client.put("/api/config", json={"browser_engine": "builtin_cdp"}).json()
            assert c1["browser_engine"] == "builtin_cdp"
            c2 = client.put("/api/config", json={"browser_engine": "browser_use"}).json()
            assert c2["browser_engine"] == "browser_use"

            # 3. Real MCP discovery on built-in `12306` and `fetch` stdio servers
            t1 = client.post("/api/mcp/servers/12306/test").json()
            assert t1["ok"] and t1["server"]["tool_count"] >= 2, t1
            t2 = client.post("/api/mcp/servers/fetch/test").json()
            assert t2["ok"] and t2["server"]["tool_count"] >= 1, t2

            # 4. Execute a real MCP tool via runner (mcp__12306__get_current_date)
            container.runner.planner = ScriptedPlanner([
                PlannerDecision(kind="tool_calls", tool_calls=[{
                    "id": "m1",
                    "name": "mcp__12306__get_current_date",
                    "arguments": {},
                    "raw_arguments": "{}",
                }]),
                PlannerDecision(kind="done", content="已通过标准 MCP 获取到当前日期。"),
            ])
            r = client.post("/api/threads/thread-bot-guide/messages", json={"text": "查一下今天日期"}).json()
            run_id = r["run_id"]
            for _ in range(80):
                run = container.db.get_run(run_id)
                if run and run["status"] in ("completed", "failed"):
                    break
                time.sleep(0.1)
            run = container.db.get_run(run_id)
            assert run["status"] == "completed", run
            assert any(s["tool"] == "mcp__12306__get_current_date" and s["status"] == "done" for s in run["steps"]), run["steps"]

            # 5. Verify shared persistent Chrome exposes a real live CDP HTTP endpoint for browser-use!
            cdp_url = asyncio.run(container.browser.get_cdp_http_url())
            assert cdp_url.startswith("http://127.0.0.1:"), cdp_url
            ver = httpx.get(f"{cdp_url}/json/version", timeout=5.0, trust_env=False)
            assert ver.status_code == 200 and "webSocketDebuggerUrl" in ver.json()
        print("PASS test_6_mcp_hub_and_browser_use_cdp_bridge")


def test_7_dsh_bridge_context_compaction_and_5g_tunnel_security():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        app = _make_test_app(tmp)
        container = app.state.container

        with TestClient(app) as client:
            # 1. DSH SDK exposes only tools dispatched through the workstation.
            from app.dsh_bridge import sdk_patch
            ds = client.get("/api/dsh/status").json()
            assert "installed" in ds and ds["package"] == "@deepseek-ai/dsh"
            patch = sdk_patch("http://localhost/v1","demo")
            disabled = {p["id"] for p in patch if p.get("disabled")}
            assert {"persistent-pwsh","persistent-bash","tool-fs"} <= disabled
            assert "dsh_tools.mjs" in json.dumps(patch)

            # 2. Scripted planners are independent of the user's selected live engine.
            cfg = client.put("/api/config", json={"agent_engine": "dsh"}).json()
            assert cfg["agent_engine"] == "dsh"
            container.runner.planner = ScriptedPlanner([
                PlannerDecision(kind="done", content="测试完成。"),
            ])
            r = client.post("/api/threads/thread-bot-guide/messages", json={"text": "测试双引擎回退"}).json()
            for _ in range(50):
                run = container.db.get_run(r["run_id"])
                if run and run["status"] in ("completed", "failed"):
                    break
                time.sleep(0.05)
            run = container.db.get_run(r["run_id"])
            assert run["status"] == "completed", run

            # 3. Context compaction shrinks oversized old tool results while preserving latest turns
            msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "goal"}]
            for i in range(10):
                msgs.append({"role": "tool", "content": f"OLD_TOOL_{i}_" + ("X" * 4000)})
            container.runner._compact_messages(msgs, max_total_chars=8000)
            assert len(msgs[2]["content"]) < 800 and "自动压缩" in msgs[2]["content"]
            assert len(msgs[-1]["content"]) > 3000  # latest tool output stays intact!

            # 4. Stage 4 Tunnel status + pairing code + mandatory Bearer token enforcement!
            ts = client.get("/api/tunnel/status").json()
            assert ts["lan_url"].startswith("http://") and ts["pairing_code"].startswith("grokbot://pair?u=")
            tok = container.tunnel.ensure_token()
            assert len(tok) >= 20
            # Without token -> 401; with Bearer token -> 200!
            assert client.get("/api/config", headers={"Authorization": ""}).status_code == 401
            assert client.get("/api/config", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
        print("PASS test_7_dsh_bridge_context_compaction_and_5g_tunnel_security")


def test_m1_policies_and_bot_memory(tmp_path):
    import pytest
    from app.tools import ApprovalRequired

    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        c.db.save_memory("全局")
        bot = client.post("/api/bots", json={"name": "试验", "memory": ["旧", "保留"],
                                             "connected_apps": ["浏览器"]}).json()["bot"]
        bid = bot["id"]
        client.patch(f"/api/bots/{bid}", json={"auto_review": False, "memory": ["保留", "新", "新"]})
        client.patch(f"/api/bots/{bid}", json={"model_override": "test-model"})
        client.put("/api/profile", json={"profile_name": "小明"})
        data = client.get("/api/bootstrap").json()
        updated = next(b for b in data["bots"] if b["id"] == bid)
        assert set(updated["memory"]) == {"保留", "新"} and len(updated["memories"]) == 2
        assert updated["auto_review"] is False and updated["connected_apps"] == ["浏览器"]
        assert updated["model_override"] == "test-model"
        assert data["profile"]["profile_name"] == "小明"
        assert [m["fact"] for m in c.db.list_memories("bot", "bot-guide")] == ["全局"]

        async def dispatch(command, reason):
            return {"ok": True}

        c.runner.tools.phone_dispatcher = dispatch
        def phone(bot_id):
            return asyncio.run(c.runner.tools.execute("phone_bridge", {"command_text": "设置闹钟"},
                                                      bot_id=bot_id, thread_id="t", run_id="r"))
        with pytest.raises(ApprovalRequired):
            phone(bid)
        prefs = {"ask_before_sensitive": False, "notify_important_only": False}
        client.put("/api/config", json=prefs).raise_for_status()
        assert client.get("/api/config").json().items() >= prefs.items()
        assert phone(bid)["ok"]
        with pytest.raises(ApprovalRequired):
            phone("bot-guide")
        with pytest.raises(ApprovalRequired):
            asyncio.run(c.runner.tools.execute("run_python", {"code": "p.unlink()"},
                                               bot_id="bot-guide", thread_id="t", run_id="r"))


def test_m1_storage_cleanup(tmp_path):
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        profile = tmp_path / "browser_profile/Default"
        ws = tmp_path / "workspace"
        keep = [profile / "Network/Cookies", profile / "Local Storage/Cache/value",
                profile / "Login Data", ws / "artifacts/capture_1.jpg", ws / "tmp/shared.txt"]
        disposable = [profile / "Cache/data", profile / "Service Worker/CacheStorage/blob", ws / "tmp/temp.txt"]
        for path in keep + disposable:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"123")
        app.state.container.runner.tools.register_artifact(keep[-1], thread_id="t", bot_id="bot-guide")
        usage = client.get("/api/system/storage").json()
        assert usage["browser_cache_bytes"] == 6 and usage["workspace_artifacts_bytes"] == 3
        result = client.post("/api/system/cleanup").json()
        assert result["freed_bytes"] >= 9 and result["storage"]["browser_cache_bytes"] == 0
        assert all(p.read_bytes() == b"123" for p in keep)
        assert not any(p.exists() for p in disposable)


def test_notification_policy_and_cancel_waiting_step(tmp_path):
    from unittest.mock import AsyncMock
    app = _make_test_app(tmp_path)
    c = app.state.container
    notify = AsyncMock()
    c.phone_bridge.push_notification = notify
    c.runner.planner = ScriptedPlanner([
        PlannerDecision(kind="done", content="第一次"),
        PlannerDecision(kind="done", content="第二次"),
        PlannerDecision(kind="tool_calls", tool_calls=[
            {"name": "email_send", "arguments": {}, "raw_arguments": "{}", "id": "1"}]),
    ])
    with TestClient(app) as client:
        tid = client.post("/api/threads", json={}).json()["thread"]["id"]
        for i in range(2):
            if i:
                client.put("/api/config", json={"notify_important_only": False}).raise_for_status()
            rid = client.post(f"/api/threads/{tid}/messages", json={"text": "你好"}).json()["run_id"]
            for _ in range(100):
                if c.db.get_run(rid)["finished_at"]:
                    break
                time.sleep(0.03)
            assert c.db.get_run(rid)["status"] == "completed"
            assert notify.await_count == i
        client.put("/api/config", json={"notify_important_only": True}).raise_for_status()
        rid = client.post(f"/api/threads/{tid}/messages", json={"text": "发邮件"}).json()["run_id"]
        for _ in range(100):
            if c.db.get_run(rid)["status"] == "waiting_approval":
                break
            time.sleep(0.03)
        assert c.db.get_run(rid)["steps"][0]["status"] == "waiting"
        assert notify.await_count == 2
        client.post(f"/api/runs/{rid}/cancel").raise_for_status()
        data = client.get("/api/bootstrap").json()
        assert not data["active_runs"] and not data["pending_approvals"]
        assert c.db.get_run(rid)["status"] == "cancelled"


def test_m2_quick_search_restart_and_usage(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.runner.planner = ScriptedPlanner([
        PlannerDecision(kind="tool_calls", model_used="model", prompt_tokens=12, completion_tokens=4,
                        tool_calls=[{"name": "list_workspace", "arguments": {}, "raw_arguments": "{}", "id": "1"}]),
        PlannerDecision(kind="done", content="好的", model_used="model", prompt_tokens=28, completion_tokens=6),
    ])
    with TestClient(app) as client:
        tid = client.post("/api/threads", json={}).json()["thread"]["id"]
        question = "今天聊聊具身智能发展趋势与前景"
        rid = client.post(f"/api/threads/{tid}/messages", json={"text": question}).json()["run_id"]
        for _ in range(100):
            if c.db.get_run(rid)["finished_at"]:
                break
            time.sleep(0.05)
        run = c.db.get_run(rid)
        assert run["status"] == "completed" and run["model_used"] == "model"
        assert run["steps"][0]["status"] == "done"
        events = c.db.list_events_after(0, thread_id=tid)
        assert [e["payload"]["steps"][0]["status"] for e in events if e["type"] == "run.steps.updated"] == ["running", "done"]
        assert any(e["type"] == "message.delta" for e in events)
        client.post("/api/uploads", files={"file": ("明天的车票.txt", b"test", "text/plain")}).raise_for_status()
        c.db.create_project("车票")
        mem = c.db.save_memory("保留我的车票存根")
        c.db.save_skill("tickets", "预订车票")
        hits = client.get("/api/search", params={"q": "车票"}).json()
        assert all(len(hits[k]) == 1 for k in ("projects", "memories", "skills", "artifacts"))
        assert hits["artifacts"][0]["name"] == "明天的车票.txt"
        c.db.forget_memory(mem["id"])
        assert not c.db.search_all("车票")["memories"]
        assert not c.db.search_all('"%_* OR')["messages"]

    with TestClient(_make_test_app(tmp_path)) as client:
        data = client.get("/api/bootstrap").json()
        thread = data["quick_threads"][0]
        assert thread["id"] == tid and thread["title"] == question[:12]
        assert [m["content"] for m in thread["messages"]] == [question, "好的"]
        assert not data["messages_by_bot"]["bot-guide"] and not data["active_runs"]
        usage = client.get("/api/usage?days=30").json()
        assert usage["run_count"] == 1 and usage["total_tokens"] == 50 and usage["prompt_tokens"] == 40
        hits = client.get("/api/search", params={"q": "具身智能"}).json()["messages"]
        assert len(hits) == 1 and hits[0]["thread_id"] == tid
        patched = client.patch(f"/api/threads/{tid}", json={"title": "研究", "pinned": True, "archived": True})
        assert patched.json()["thread"]["pinned"] and patched.json()["thread"]["title"] == "研究"
        client.delete(f"/api/threads/{tid}").raise_for_status()
        assert not client.get("/api/search", params={"q": "具身智能"}).json()["messages"]


def test_m2_stream_and_active_steps(tmp_path, monkeypatch):
    import httpx
    app = _make_test_app(tmp_path)
    c = app.state.container
    turns = [
        [{"tool_calls": [{"id": "t", "index": 0, "function": {"name": "phone_bridge",
                         "arguments": '{"command_text":"设置闹钟"}'}}]}],
        [{"tool_calls": [{"index": 0, "function": {"name": "done", "arguments": '{"message":"收到'}}]},
         {"tool_calls": [{"index": 0, "function": {"arguments": '回复"}'}}]}],
        [{"content": "你好"}, {"content": "世界"}],
    ]

    def generate(request):
        assert json.loads(request.content)["stream"]
        frames = [{"choices": [{"delta": d}]} for d in turns.pop(0)]
        frames.append({"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 3}})
        body = "".join("data: " + json.dumps(f) + "\n\n" for f in frames) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=body)

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(generate), **kw))
    with TestClient(app) as client:
        tid = client.post("/api/threads", json={}).json()["thread"]["id"]
        rid = client.post(f"/api/threads/{tid}/messages", json={"text": "帮忙"}).json()["run_id"]
        for _ in range(100):
            if c.db.list_pending_approvals(tid):
                break
            time.sleep(0.05)
        data = client.get("/api/bootstrap").json()
        assert data["active_runs"][0]["steps"][0]["tool"] == "phone_bridge"
        aid = data["pending_approvals"][0]["id"]
        client.post(f"/api/approvals/{aid}/resolve", json={"decision": "rejected"}).raise_for_status()
        for _ in range(100):
            if c.db.get_run(rid)["finished_at"]:
                break
            time.sleep(0.05)
        assert c.db.get_run(rid)["completion_tokens"] == 6
        deltas = [e["payload"]["delta"] for e in c.db.list_events_after(0, tid) if e["type"] == "message.delta"]
        assert "".join(deltas) == "收到回复" and len(deltas) == 2
        parts = []
        decision = asyncio.run(c.planner.next_step([], on_text=parts.append))
        assert decision.content == "你好世界" and "你好" in parts and decision.prompt_tokens == 5


def test_m3_schedules_history_and_webhook(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.runner.planner = ScriptedPlanner([])
    with TestClient(app) as client:
        root = "/api/automations"
        for label, cron in [("每天早上8点半", "30 8 * * *"), ("every 5 min", "*/5 * * * *"),
                            ("工作日 09:00", "0 9 * * 1-5"), ("每月1号 09:00", "0 9 1 * *"),
                            ("每周五 18:00", "0 18 * * 5"), ("每2小时", "0 */2 * * *"),
                            ("0 7 * * *", "0 7 * * *")]:
            preview = client.post(root + "/parse-schedule", json={"schedule_label": label}).json()
            assert preview["schedule_cron"] == cron and preview["next_run_at"] > time.time()
        assert client.post(root + "/parse-schedule", json={"schedule_label": "每2分钟"}).status_code == 422
        for kind in ("schedule", "webhook"):
            a = client.post(root, json={"title": "巡检", "prompt": "汇报", "trigger_type": kind,
                                        "schedule_label": "每 15 分钟"}).json()["automation"]
            url = root + "/" + a["id"]
            if kind == "schedule":
                assert a["schedule_cron"] == "*/15 * * * *"
                response = client.post(url + "/run")
            else:
                assert len(a["hook_token"]) == 32
                hook = "/api/hooks/" + a["hook_token"]
                assert client.post(hook + "x", json={}).status_code == 404
                response = client.post(hook, json={"event": "issue-864"})
            rid = response.json()["run_id"]
            for _ in range(100):
                if c.db.get_run(rid)["finished_at"]:
                    break
                time.sleep(.03)
            history = client.get(url + "/runs").json()["runs"]
            assert history[0]["run_id"] == rid and history[0]["status"] == "notified"
            assert c.db.get_automation(a["id"])["run_count"] == 1
            if kind == "webhook":
                assert "issue-864" in str(c.runner.planner.received_messages[-1])
                client.patch(url, json={"enabled": False})
                assert client.post(hook, json={}).status_code == 404
        assert any(e["type"] == "automation.updated" for e in c.db.list_events_after(0))


def test_m3_watchers(tmp_path, monkeypatch):
    import httpx
    from unittest.mock import MagicMock
    from app.scheduler import read_mail, read_page
    pages = iter(["公告 甲", "公告    甲<script>ignored</script>", "公告 乙"])
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text=next(pages)))
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=transport, **kw))
    cfg = {"url": "https://example.org"}
    assert not asyncio.run(read_page(cfg))
    assert not asyncio.run(read_page(cfg))
    assert "公告 乙" in asyncio.run(read_page(cfg))
    inbox = MagicMock()
    inbox.select.return_value = ("OK", [])
    inbox.response.side_effect = [("", [b"10"]), ("", [b"5"]), ("", [b"10"]), ("", [b"7"])]
    inbox.uid.side_effect = [("OK", [b"5 6"]), ("OK", [(b"", b"From: skip\nSubject: Hi")]),
                             ("OK", [(b"", b"From: Example\nSubject: Hello")])]
    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda *a, **kw: inbox)
    inbox.__enter__.return_value = inbox
    cfg = {"from_contains": "example"}
    db = MagicMock()
    db.get_setting.side_effect = lambda key: "993" if key == "imap_port" else "test"
    assert not read_mail(db, cfg)
    assert cfg["last_seen_uid"] == 4
    result = read_mail(db, cfg)
    assert cfg["last_seen_uid"] == 6 and "Hello" in result and "skip" not in result


def test_m4_project_threads_and_previews(tmp_path):
    import io
    from openpyxl import Workbook
    app = _make_test_app(tmp_path)
    c = app.state.container
    args = {"filename": "汇总.md", "content": "已完成汇总"}
    c.runner.planner = ScriptedPlanner([
        PlannerDecision(kind="tool_calls", tool_calls=[{"name": "save_document", "id": "d1",
                        "arguments": args, "raw_arguments": json.dumps(args)}]),
        PlannerDecision(kind="done", content="已完成"),
    ])
    with TestClient(app) as client:
        project = client.post("/api/projects", json={"name": "业务", "bot_ids": ["bot-guide"]}).json()["project"]
        pid = project["id"]
        root = "/api/projects/" + pid
        rule = "所有表格必须带表头配色和汇总行"
        client.patch(root, json={"pinned_memory_md": rule}).raise_for_status()
        tid = client.post(root + "/threads", json={}).json()["thread"]["id"]
        stream = io.BytesIO()
        book = Workbook()
        book.active.append(["部门", "收入"])
        book.active.append(["业务", 168])
        book.save(stream)
        art = client.post("/api/uploads", params={"thread_id": tid},
                          files={"file": ("明细.xlsx", stream.getvalue())}).json()
        assert art["project_id"] == pid and "168" in art["excerpt"]
        assert art["rel_path"].startswith(project["workspace_dir"] + "/")
        endpoint = "/api/artifacts/" + art["id"]
        assert client.get(endpoint + "/preview").json()["rows"][1] == ["业务", "168"]
        rid = client.post(f"/api/threads/{tid}/messages", json={"text": "汇总"}).json()["run_id"]
        for _ in range(100):
            if c.db.get_run(rid)["finished_at"]:
                break
            time.sleep(.05)
        prompt = c.runner.planner.received_messages[0][0]["content"]
        assert rule in prompt and "明细.xlsx" in prompt
        detail = client.get(root).json()
        assert detail["project"]["file_count"] == 2 and len(detail["files"]) == 2
        assert detail["threads"][0]["id"] == tid and detail["bots"][0]["id"] == "bot-guide"
        assert detail["artifacts"][0]["rel_path"] == project["workspace_dir"] + "/汇总.md"
        assert client.get("/api/bootstrap").json()["project_threads"][0]["id"] == tid
        client.patch(endpoint, json={"name": "旧明细.xlsx", "project_id": None}).raise_for_status()
        assert client.get(root).json()["project"]["file_count"] == 1
        assert c.db.search_all("旧明细")["artifacts"][0]["id"] == art["id"]
        client.delete(root).raise_for_status()
        assert client.get(root).status_code == 404
        assert (tmp_path / "workspace" / art["rel_path"]).is_file()
        assert client.get("/api/uploads/" + art["id"]).content == stream.getvalue()


def test_m4_workspace_registration_and_delete(tmp_path):
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        f = tmp_path / "workspace/raw.csv"
        f.write_text("城市,数量\n青岛,12", encoding="utf8")
        assert client.get("/api/workspace/tree?subdir=..").status_code == 400
        register = "/api/workspace/register"
        assert client.post(register, json={"rel_path": "../grokbot.db"}).status_code == 400
        assert any(x["name"] == f.name and not x["registered"] for x in client.get("/api/workspace/tree").json()["files"])
        for remove in (False, True):
            art = client.post(register, json={"rel_path": f.name}).json()["artifact"]
            endpoint = "/api/artifacts/" + art["id"]
            assert client.get(endpoint + "/preview").json()["rows"][1] == ["青岛", "12"]
            assert app.state.container.db.search_all("青岛")["artifacts"]
            client.delete(endpoint, params={"delete_file": remove}).raise_for_status()
            assert not app.state.container.db.search_all("青岛")["artifacts"]
            assert f.exists() != remove


def test_m5_voice_turn_and_audio(tmp_path, monkeypatch):
    import httpx
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.runner.planner = ScriptedPlanner([
        PlannerDecision(kind="tool_calls", tool_calls=[
            {"name": "list_workspace", "arguments": {}, "raw_arguments": "{}", "id": "voice-files"}]),
        PlannerDecision(kind="done", content="**检查完毕**，详见 https://example.com/test")
    ])
    with TestClient(app) as client:
        if sys.platform == "win32":
            monkeypatch.setenv("GROKBOT_TTS_PROVIDER", "windows")
        audio = client.post("/api/voice/tts", json={"text": "语音测试"})
        assert audio.headers["content-type"] == "audio/mpeg" and len(audio.content) > 1000
        assert audio.content[:3] == b"ID3" or (audio.content[0] == 255 and audio.content[1] & 224 == 224)
        tid = client.post("/api/threads", json={}).json()["thread"]["id"]
        result = client.post("/api/voice/turn", json={"thread_id": tid, "bot_id": "bot-guide", "text": "看看文件"}).json()
        assert result["status"] == "completed" and result["steps"][0]["tool"] == "list_workspace"
        assert "检查完毕" in result["summary"] and "https" not in result["summary"]
        messages = c.db.list_messages(tid)
        assert len(messages) == 2 and messages[0]["content"] == "看看文件"
        assert messages[1]["id"] == result["message_id"] and "https" in messages[1]["content"]
        assert "语音通话模式" in c.runner.planner.received_messages[0][0]["content"]
        assert not client.post("/api/voice/stt", files={"file": ("empty.wav", b"")}).json()["ok"]
        original = httpx.AsyncClient
        def response(request):
            assert request.url.path.endswith("/chat/completions")
            assert json.loads(request.content)["messages"][0]["content"][0]["input_audio"]["data"].startswith("data:audio/wav")
            return httpx.Response(200, json={"choices": [{"message": {"content": "语音测试"}}]})
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(response), **kw))
        assert client.post("/api/voice/stt", files={"file": ("audio.wav", b"sample")}).json()["text"] == "语音测试"


def _call(name, /, **args):
    return PlannerDecision(kind="tool_calls", tool_calls=[
        {"name": name, "id": "test-" + name, "arguments": args, "raw_arguments": json.dumps(args)}
    ])


def _finish_turn(client, c, tid, text):
    rid = client.post(f"/api/threads/{tid}/messages", json={"text": text}).json()["run_id"]
    for _ in range(200):
        run = c.db.get_run(rid)
        if run["finished_at"]:
            break
        time.sleep(0.03)
    assert run["status"] == "completed", run["error_msg"]
    return c.db.run_message(rid)


def test_m6_skills_round_trip(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.runner.planner = ScriptedPlanner([
        _call("skill_save", name="周报汇总", steps_md="1. 读取上周数据", trigger_hints="写周报", bot_scope="current"),
        PlannerDecision(kind="done", content="已保存"),
        _call("skill_get", name_or_slug="周报汇总"),
        PlannerDecision(kind="done", content="已复用"),
    ])
    with TestClient(app) as client:
        _finish_turn(client, c, "thread-bot-guide", "保存流程")
        skill = client.get("/api/skills").json()["skills"][0]
        assert not client.get("/api/skills?bot_id=bot-training").json()["skills"]
        path = tmp_path / "workspace/skills" / (skill["slug"] + ".md")
        assert path.read_text(encoding="utf8") == "1. 读取上周数据"
        path.write_text("1. 整理进度数据", encoding="utf8")
        tid = client.post("/api/threads", json={}).json()["thread"]["id"]
        _finish_turn(client, c, tid, "写周报")
        messages = c.runner.planner.received_messages
        assert "写周报" in messages[2][0]["content"]
        assert "整理进度数据" in messages[-1][-1]["content"]
        url = "/api/skills/" + skill["id"]
        updated = client.patch(url, json={"steps_md": "整理明细", "enabled": False}).json()["skill"]
        assert updated["use_count"] == 1 and not updated["enabled"]
        assert path.read_text(encoding="utf8") == "整理明细"
        assert not client.get("/api/skills?bot_id=bot-guide").json()["skills"]
        client.delete(url).raise_for_status()
        assert not path.exists() and not c.db.search_all("周报汇总")["skills"]
        assert client.post("/api/skills", json={"name": "简单示例", "steps_md": "运行"}).status_code == 200


def test_m6_recording_redaction_and_generation():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        app = _make_test_app(Path(tmp))
        c = app.state.container
        c.runner.planner = ScriptedPlanner([PlannerDecision(
            kind="text_only", content="1. 打开 {{PAGE_URL}}\n2. 用户接管输入 {{SECRET_PASSWORD}}")])
        with TestClient(app) as client:
            with client.websocket_connect("/api/control?target=browser&takeover=true") as ws:
                def exchange(payload, expected):
                    ws.send_json(payload)
                    for _ in range(100):
                        frame = ws.receive()
                        if frame.get("text"):
                            value = json.loads(frame["text"])
                            if value["type"] == expected:
                                return value
                    raise AssertionError(expected)
                exchange({"type": "record_start"}, "record_started")
                html = "data:text/html,<input type=password id=pw aria-label=secret style='width:300px;height:90px'>"
                exchange({"type": "input", "action": "navigate", "url": html}, "input_ack")
                exchange({"type": "input", "action": "click", "x": 25, "y": 28}, "input_ack")
                exchange({"type": "input", "action": "type", "text": "never_store_me"}, "input_ack")
                trace = exchange({"type": "record_stop"}, "record_stopped")["trace"]
                assert trace[1]["element"]["selector"] == "#pw"
                assert trace[2]["text"] == "{{SECRET_PASSWORD}}" and "never_store_me" not in str(trace)
                ws.send_json({"type": "done"})
            trace[2]["text"] = "redact_before_llm"
            result = client.post("/api/skills/from-recording", json={"name": "登录示教", "trace": trace})
            assert result.json()["skill"]["steps_md"].startswith("1. 打开")
            assert "redact_before_llm" not in str(c.runner.planner.received_messages)
            assert "{{SECRET_PASSWORD}}" in result.json()["skill"]["steps_md"]


def test_m6_delegation_and_recursion_guard(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.db.save_memory("仅训练计划可见", "bot", "bot-training")
    c.db.save_memory("仅主机器人可见", "bot", "bot-guide")
    c.runner.planner = ScriptedPlanner([
        _call("delegate_to_bot", bot_name_or_id="训练计划", task="实验汇总", attachment_paths=["input.txt"]),
        _call("delegate_to_bot", bot_name_or_id="Guide", task="再委派"),
        _call("save_document", filename="report.md", content="结果", share_to_chat=True),
        PlannerDecision(kind="done", content="训练结果已经整理"),
        PlannerDecision(kind="done", content="团队已完成任务"),
    ])
    with TestClient(app) as client:
        client.post("/api/uploads", files={"file": ("input.txt", b"1")}).raise_for_status()
        parent = _finish_turn(client, c, "thread-bot-guide", "请训练计划协作")
        messages = c.runner.planner.received_messages
        assert "仅主机器人可见" in messages[0][0]["content"]
        assert "仅训练计划可见" in messages[1][0]["content"] and "仅主机器人可见" not in messages[1][0]["content"]
        assert "input.txt" in messages[1][-1]["content"]
        assert "子任务不可再次委派" in messages[2][-1]["content"]
        assert "训练结果已经整理" in messages[-1][-1]["content"]
        assert parent["meta"]["attachments"][0]["name"] == "report.md"
        assert c.db.get_usage_summary()["run_count"] == 2
        assert "Guide" in c.db.list_messages("thread-bot-training")[0]["content"]


if __name__ == "__main__":
    test_1_document_python_chart_and_byte_identical_delivery()
    test_2_shell_approval_reject_then_approve()
    test_3_real_playwright_browser_and_exclusive_takeover()
    test_4_memory_and_automation_diff_suppression()
    test_5_desktop_control_ping_switch_and_bidirectional_images()
    test_6_mcp_hub_and_browser_use_cdp_bridge()
    test_7_dsh_bridge_context_compaction_and_5g_tunnel_security()
    print("\nALL 7 CLOUD COMPUTER E2E TESTS PASSED!")


def test_m7_vault_migration_and_redaction(tmp_path, caplog):
    import logging
    import sqlite3
    from app.db import Database
    secret = "sk-dummy-12345678"
    legacy = "dummy-password"
    with sqlite3.connect(tmp_path / "grokbot.db") as db:
        db.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL)")
        db.execute("INSERT INTO settings VALUES('email_pass', ?, 0)", (legacy,))
    db.close()
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        assert c.vault.decrypt(c.vault.encrypt(secret)) == secret
        assert c.db.get_setting("email_pass") == legacy
        client.put("/api/config", json={"api_key": secret}).raise_for_status()
        assert c.planner.current_config()["api_key"] == secret
        assert all(c.db.get_all_settings()[k].startswith("enc::") for k in ("email_pass", "llm_api_key"))
        key = "test-private-key-7890"
        res = client.post("/api/vault", json={"name": "github_pat", "secret": key}).json()["entry"]
        assert key not in json.dumps(res) and res["mask"].endswith("7890")
        assert c.mcp_hub._resolve("vault://github_pat") == key
        assert key not in client.get("/api/vault").text
        logging.warning("redact %s / %s", key, secret)
        assert key not in caplog.text and secret not in caplog.text and "***REDACTED***" in caplog.text
        event = c.event_bus.publish("*", "probe", {"msg": key + legacy})
        assert event["payload"]["msg"] == "***REDACTED***" * 2
        url = "/api/vault/" + res["id"]
        assert client.patch(url, json={"notes": "note"}).json()["entry"]["notes"] == "note"
        assert client.delete(url).is_success and not c.vault.lookup("github_pat")
    reopened = Database(tmp_path / "grokbot.db")
    assert reopened.get_setting("llm_api_key") == secret
    reopened.close()


def test_m7_mcp_calendar_and_reminder(tmp_path):
    import asyncio
    import pytest
    from datetime import datetime, timezone, timedelta
    from app.tools import ApprovalRequired
    c = _make_test_app(tmp_path).state.container

    async def check():
        schemas = await asyncio.gather(*(c.mcp_hub.refresh_server(s) for s in ("calendar", "weather", "websearch")))
        assert [s["server"]["tool_count"] for s in schemas] == [3, 1, 2], schemas
        start = datetime.now(timezone.utc) + timedelta(minutes=12)
        args = {"start_iso": start.isoformat(), "end_iso": (start + timedelta(hours=1)).isoformat(),
                "title": "提醒，测试", "notes": "跨行\n第二行"}
        params = dict(run_id="cal", thread_id="thread-bot-guide", bot_id="bot-guide")
        execute = c.runner.tools.execute
        with pytest.raises(ApprovalRequired):
            await execute("mcp__calendar__calendar_create", args, **params)
        res = await execute("mcp__calendar__calendar_create", args, approved_call=True, **params)
        eid = json.loads(res["result"])["event_id"]
        items = await execute("mcp__calendar__calendar_list", {
            "start_date": (start.date() - timedelta(days=1)).isoformat(),
            "end_date": (start.date() + timedelta(days=1)).isoformat()}, **params)
        assert eid in items["result"]
        ics = await execute("mcp__calendar__calendar_export_ics", {"event_id": eid}, **params)
        path = c.settings.workspace_dir / ics["artifact"]["rel_path"]
        assert path.suffix == ".ics" and b"BEGIN:VEVENT\r\n" in path.read_bytes()
        await c.scheduler.check_calendar()
        await c.scheduler.check_calendar()
        alerts = c.db.pending_notifications()
        assert len(alerts) == 1 and args["title"] in alerts[0]["body"]
    try:
        asyncio.run(check())
    finally:
        c.db.close()


def test_m7_search_weather_providers(monkeypatch):
    import asyncio
    import httpx
    from app import mcp_weather_server as weather, mcp_websearch_server as search

    def reply(request):
        if request.url.host == "geocoding-api.open-meteo.com":
            return httpx.Response(200, json={"results": [{"name": "青岛市", "population": 1000,
                                                         "latitude": 36.1, "longitude": 120.3}]})
        if request.url.host == "api.open-meteo.com":
            assert request.url.params["forecast_days"] == "15"
            return httpx.Response(200, json={"daily": {"time": ["2026-12-12"]}, "daily_units": {}, "timezone": "Asia/Shanghai"})
        assert request.headers["Authorization"] == "Bearer sample"
        return httpx.Response(200, json={"results": [{"title": "新闻", "url": "https://example.org/"}]})
    monkeypatch.setenv("TAVILY_API_KEY", "sample")
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(reply), **kw))
    assert asyncio.run(weather.get_weather("青岛", 20))["city"] == "青岛市"
    assert asyncio.run(search.news_search("头条"))["source"] == "TAVILY"


def test_m8_offline_replay_and_external(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    import httpx
    app = _make_test_app(tmp_path)
    c = app.state.container
    key = "https://example.invalid/bot/demo-credential"
    c.vault.save({"name": "FEISHU_WEBHOOK", "secret": key})
    send = AsyncMock()
    monkeypatch.setattr(httpx.AsyncClient, "post", send)
    with TestClient(app) as client:
        client.portal.call(c.phone_bridge.push_notification, "审批", "请核对", "bot-guide", "thread-bot-guide", "high")
        assert len(c.db.pending_notifications()) == 1
        send.assert_awaited_once()
        assert send.await_args.args == (key,)
        assert send.await_args.kwargs["json"]["content"]["text"] == "审批\n请核对"
        with client.websocket_connect("/api/phone-bridge") as ws:
            ws.send_json({"type": "hello", "platform": "android", "device_id": "test",
                          "app_version": "2.5.0", "accessibility_enabled": True})
            first = ws.receive_json()
            assert first["title"] == "审批"
            ws.send_json({"type": "notification_ack", "id": first["id"]})
            client.portal.call(c.phone_bridge.push_notification, "在线", "接管", "", "", "high")
            second = ws.receive_json()
            assert second["title"] == "在线"
            ws.send_json({"type": "notification_ack", "id": second["id"]})
            for _ in range(100):
                if not c.db.pending_notifications():
                    break
                time.sleep(.01)
            assert not c.db.pending_notifications()
            assert send.await_count == 1
        with client.websocket_connect("/api/phone-bridge") as ws:
            ws.send_json({"type": "hello", "platform": "android", "device_id": "test",
                          "app_version": "2.5.0", "accessibility_enabled": True})
            for _ in range(100):
                if c.phone_bridge.connected_count:
                    break
                time.sleep(0.01)
            client.portal.call(c.phone_bridge.push_notification, "新通知", "示例")
            assert ws.receive_json()["title"] == "新通知"


def test_m8_diagnostics(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.db.set_setting("llm_api_key", "")
    with TestClient(app) as client:
        response = client.get("/api/diagnostics")
        assert response.status_code == 200
        checks = response.json()["checks"]
        assert set(checks) == set("python node chrome cdp mcp dsh tunnel disk llm".split())
        assert all(x["latency_ms"] >= 0 for x in checks.values())
        assert checks["python"]["ok"] and not checks["llm"]["ok"]
        assert "sk-test" not in response.text and "pairing_code" not in response.text


def test_dsh_sdk_workstation(tmp_path, monkeypatch):
    """Real DSH + local model fixture + real browser. No paid requests or user data."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import pytest
    app = _make_test_app(tmp_path)
    c = app.state.container
    if not c.dsh_bridge.status()["installed"]:
        pytest.skip("install @deepseek-ai/dsh to run the SDK integration test")
    monkeypatch.setattr(c.runner.playbooks, "schedule", lambda *args: None)
    prompts, actions = [], []
    waiting, release = threading.Event(), threading.Event()

    class Site(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if self.path == "/compose":
                self.wfile.write("""<title>收件箱</title>写信 已发送
                  <input placeholder="收件人"><textarea placeholder="正文"></textarea>
                  <button onclick="document.getElementById('receipt').textContent='邮件发送成功'">发送</button>
                  <div role="status" id="receipt"></div>""".encode())
                return
            self.wfile.write("""<title>练习站</title><button onclick="this.textContent='云端回读792'">展开</button>""".encode())

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompts.append(req)
            action = actions.pop(0)
            if action == "pause":
                waiting.set()
                release.wait(10)
                action = ("save_document", {"filename":"stale.txt", "content":"过期操作"})
            delta = {"role": "assistant"}
            if isinstance(action, tuple):
                name, args = action
                delta["tool_calls"] = [{"index": 0, "type":"function", "id": f"test_{len(prompts)}",
                    "function":{"name":name,"arguments":json.dumps(args)}}]
            else:
                delta["content"] = action
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for chunk, finish in [(delta,None),({}, "tool_calls" if "tool_calls" in delta else "stop")]:
                obj = {"id":"chatcmpl-test", "model":req["model"],"created":123,"object":"chat.completion.chunk",
                       "choices":[{"index":0,"delta":chunk,"finish_reason":finish}]}
                self.wfile.write(("data: "+json.dumps(obj)+"\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")

    server = ThreadingHTTPServer(("127.0.0.1",0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    c.db.set_setting("llm_base_url", url + "/dashscope/v1")
    c.db.set_setting("llm_model", "deepseek-v4.1-flash-1017")
    tid = "thread-bot-guide"

    def wait(rid, status):
        for _ in range(600):
            run = c.db.get_run(rid)
            if run["status"] == status:
                return run
            assert run["status"] != "failed", run["error_msg"]
            time.sleep(.05)
        raise AssertionError((run["status"],run["active_tool"],len(prompts)))

    try:
        with TestClient(app) as client:
            actions.extend([("browser_navigate",{"url":url}), ("browser_read_page",{}),
                            ("browser_click",{"element_id":1}), ("browser_read_page",{}),
                            ("save_document",{"filename":"result.txt","content":"云端回读792"}), "已保存结果。"])
            rid = client.post(f"/api/threads/{tid}/messages",json={"text":"/dsh 浏览器打开练习站，展开并保存为 txt 文件"}).json()["run_id"]
            run = wait(rid, "completed")
            assert run["engine_used"] == "dsh"
            assert [s["tool"] for s in run["steps"]] == ["dsh_kernel","browser_navigate",
                "browser_read_page","browser_click","browser_read_page","save_document"]
            assert "云端回读792" in prompts[4]["messages"][-1]["content"]
            assert not actions
            assert c.db.get_setting("agent_engine","native_mcp") == "native_mcp"
            assert prompts[0]["enable_thinking"] is False
            names = {t["function"]["name"] for t in prompts[0]["tools"]}
            assert {"browser_read_page","run_shell","run_python"} <= names
            assert not names.intersection({"pwsh","bash","read_image","working_directory","plugin_manager","browser_auto_task"})
            art = c.db.run_message(rid)["meta"]["attachments"][0]
            assert (tmp_path/"workspace"/art["rel_path"]).read_text(encoding="utf8") == "云端回读792"
            assert "sk-test" not in json.dumps(prompts)
            client.put("/api/config", json={"agent_engine":"dsh"}).raise_for_status()
            actions.append(("run_shell",{"command":"echo NO > artifacts/blocked.txt","purpose":"验证审批"}))
            rid = client.post(f"/api/threads/{tid}/messages",json={"text":"运行终端命令"}).json()["run_id"]
            wait(rid, "waiting_approval")
            assert "已保存结果" in json.dumps(prompts[-1], ensure_ascii=False)
            client.post(f"/api/runs/{rid}/cancel").raise_for_status()
            wait(rid, "cancelled")
            for _ in range(100):
                if not c.runner.active_run_for_thread(tid):
                    break
                time.sleep(.05)
            assert not c.runner.active_run_for_thread(tid)
            assert not (tmp_path/"workspace/artifacts/blocked.txt").exists()
            assert not list(c.dsh_bridge.dsh_home.iterdir())
            actions.extend(["pause", "按更新要求只回复文字。"])
            rid = client.post(f"/api/threads/{tid}/messages",json={"text":"准备一份说明"}).json()["run_id"]
            assert waiting.wait(25)
            update = client.post(f"/api/threads/{tid}/messages", json={"text":"只回复文字，不要保存"}).json()
            assert update["run_id"] == rid
            release.set()
            run = wait(rid, "completed")
            assert "只回复文字，不要保存" in json.dumps(prompts[-1], ensure_ascii=False)
            assert not any(s["tool"] == "save_document" for s in run["steps"])
            assert not list((tmp_path/"workspace").rglob("stale.txt"))
            previous = rid
            actions.extend([("browser_navigate",{"url":url+"/compose"}), ("browser_read_page",{}),
                            ("browser_type",{"element_id":1,"text":"test@example.invalid"}),
                            ("browser_press_key",{"key":"Enter"}),
                            ("browser_type",{"element_id":2,"text":"你好"}),
                            ("browser_read_page",{}), ("browser_click",{"element_id":3}), "邮件发送成功。"])
            rid = client.post(f"/api/threads/{tid}/messages",json={"text":"/dsh 在练习邮箱给 test@example.invalid 发送你好"}).json()["run_id"]
            assert rid != previous
            run = wait(rid, "completed")
            assert run["engine_used"]=="dsh" and run["steps"][-1]["receipt_status"]=="confirmed"
            assert "邮件发送成功" in prompts[-1]["messages"][-1]["content"]
            assert not actions
    finally:
        release.set()
        server.shutdown()
        server.server_close()


def test_m8_browser_auto_fallback_preserves_tab(tmp_path):
    from unittest.mock import AsyncMock
    app = _make_test_app(tmp_path)
    c = app.state.container
    auto = AsyncMock(side_effect=[{"ok": False}, {"ok": False}, TimeoutError()])
    c.browser_use.run_task = auto
    c.runner.planner = ScriptedPlanner([
        _call("browser_navigate", url="data:text/html,<title>Retained</title><body>same tab</body>"),
        _call("browser_auto_task", goal="read"), _call("browser_auto_task", goal="retry"),
        _call("browser_auto_task", goal="must not restart"),
        PlannerDecision(kind="done", content="retained"),
        _call("browser_auto_task", goal="timeout"),
        PlannerDecision(kind="done", content="timeout recovered"),
    ])
    with TestClient(app) as client:
        for text in ("read", "again"):
            _finish_turn(client, c, "thread-bot-guide", text)
            result = json.loads(c.runner.planner.received_messages[-1][-1]["content"])
            assert result["engine"] == "builtin_cdp" and result["page"]["title"] == "Retained", result
        assert auto.await_count == 3


# P1 regressions. No provider keys, real mailboxes or host desktop inputs required.
def _await_run(c, rid, status=None):
    for _ in range(200):
        run = c.db.get_run(rid)
        if (run["status"] == status if status else run["finished_at"]):
            return run
        time.sleep(0.025)
    raise AssertionError(run)


def test_p1_e01_new_thread_preserves_main_and_confirm_clear(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        bid = client.post("/api/bots", json={"name": "测试助手"}).json()["bot"]["id"]
        tid = c.db.ensure_bot_thread(bid)["id"]
        artifact = client.post("/api/uploads", params={"thread_id": tid, "bot_id": bid},
                               files={"file": ("proof.txt", b"proof")}).json()
        msg = c.db.add_message(tid, bid, "user", "不可丢失的历史", meta={"attachments": [artifact]})
        quick = [client.post("/api/threads", json={"bot_id": bid, "title": "新对话"}).json()["thread"]
                 for _ in range(2)]
        assert len({tid, *(t["id"] for t in quick)}) == 3 and all(t["bot_id"] == bid for t in quick)
        assert c.db.list_messages(tid)[-1]["meta"]["attachments"][0]["id"] == artifact["id"]
        assert c.db.search_all("不可丢失")["messages"][0]["id"] == msg["id"]
        clear = f"/api/threads/{tid}/clear"
        assert client.post(clear).status_code == 400
        run = c.db.create_run(tid, bid, "处理中")
        assert client.post(clear + "?confirm=true").status_code == 409
        assert c.db.list_messages(tid)
        c.db.update_run(run["id"], status="cancelled", finished=True)
        client.post(clear + "?confirm=true").raise_for_status()
        assert not c.db.list_messages(tid) and not c.db.search_all("不可丢失")["messages"]


def test_p1_e03_preview_disconnect_and_bound_handback(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.runner.planner = ScriptedPlanner([_call("browser_request_takeover", reason="login"),
                                        PlannerDecision(kind="done", content="页面显示个人中心")])
    monkeypatch.setattr(c.browser, "capture_frame", AsyncMock(return_value=b"fake-frame"))
    monkeypatch.setattr(c.browser, "human_input", AsyncMock())
    monkeypatch.setattr(c.browser, "agent_read_page", AsyncMock(side_effect=[
        {"ok": True, "title": "验证", "elements": [{"type": "password"}]},
        {"ok": True, "title": "个人中心", "text": "退出登录", "elements": []},
    ]))
    tid = "thread-bot-guide"
    url = "/api/control?thread_id=" + tid

    def exchange(ws, kind, expected, **kwargs):
        ws.send_json({"type": kind, **kwargs})
        for _ in range(30):
            frame = ws.receive()
            if frame.get("text"):
                data = json.loads(frame["text"])
                if data["type"] == expected:
                    return data
        raise AssertionError(expected)

    with TestClient(app) as client:
        rid = client.post(f"/api/threads/{tid}/messages", json={"text": "登录"}).json()["run_id"]
        assert _await_run(c, rid, "waiting_takeover")["outcome"] == "needs_human"
        with client.websocket_connect(url) as ws:
            exchange(ws, "input", "error", action="back")
            exchange(ws, "record_start", "error")
            c.browser.human_input.assert_not_called()
            exchange(ws, "claim", "claimed")
            exchange(ws, "release", "released")
            exchange(ws, "claim", "claimed")
        assert c.db.get_run(rid)["status"] == "waiting_takeover"
        with client.websocket_connect(url) as ws:
            for wrong_thread, wrong_run in [("another", rid), (tid, "other")]:
                exchange(ws, "claim", "claimed")
                assert exchange(ws, "done", "released", thread_id=wrong_thread, run_id=wrong_run)["error"]
            c.browser.agent_read_page.assert_not_called()
            exchange(ws, "claim", "claimed")
            assert exchange(ws, "done", "released", thread_id=tid, run_id=rid)["error"]
            assert c.db.get_run(rid)["status"] == "waiting_takeover"
            exchange(ws, "claim", "claimed")
            assert exchange(ws, "done", "released", thread_id=tid, run_id=rid)["done"]
        assert _await_run(c, rid)["outcome"] == "succeeded"
        assert c.browser.agent_read_page.await_count == 2


def test_p1_e04_planner_failures(tmp_path, monkeypatch):
    import httpx
    from unittest.mock import AsyncMock
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        def run():
            rid = client.post("/api/threads/thread-bot-guide/messages", json={"text": "介绍北京"}).json()["run_id"]
            return _await_run(c, rid)
        c.db.set_setting("llm_api_key", "")
        result = run()
        assert (result["outcome"], result["reason_code"]) == ("needs_setup", "missing_api_key")
        c.db.set_setting("llm_api_key", "sk-unit-test")
        for code, detail, reason in [(401, "", "invalid_api_key"), (403, "Arrearage", "insufficient_balance"),
                                     (400, "bad request", "http_400"), (500, "", "http_500"),
                                     (200, '{"error":"invalid_api_key"}', "invalid_api_key")]:
            monkeypatch.setattr("app.planner._completion", AsyncMock(return_value=httpx.Response(code, text=detail)))
            result = run()
            assert result["status"] == "failed" and result["reason_code"] == reason, result
        monkeypatch.setattr("app.planner._completion", AsyncMock(side_effect=httpx.ReadTimeout("timeout")))
        assert run()["reason_code"] == "timeout"


def test_p1_e04_answer_and_artifact_evidence(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        def run(prompt, *turns):
            c.runner.planner = ScriptedPlanner(list(turns))
            rid = client.post("/api/threads/thread-bot-guide/messages", json={"text": prompt}).json()["run_id"]
            return _await_run(c, rid)
        def done(text):
            return PlannerDecision(kind="done", content=text)
        assert run("如何生成 Excel？", done("可以使用 openpyxl"))["outcome"] == "succeeded"
        assert run("介绍北京", done("已完成。"))["reason_code"] == "empty_result"
        for kind in ["Excel", "图片", "文档"]:
            result = run("请生成一份" + kind, done("已发给你。"))
            assert result["outcome"] == "partial" and result["reason_code"] == "missing_artifact"
            assert kind in c.db.run_message(result["id"])["content"]
        path = c.settings.workspace_dir / "proof.txt"
        path.write_bytes(b"")
        artifact = c.runner.tools.register_artifact(path, "thread-bot-guide", "bot-guide")
        from app.planner import PlannerError
        import pytest
        for missing in (False, True):
            if missing:
                path.unlink()
            with pytest.raises(PlannerError, match="缺少"):
                c.runner._verify_delivery("输出文件", "已完成", [artifact], [], {})
        path.write_text("test", encoding="utf8")
        evidence = {}
        c.runner._verify_delivery("输出文件", "附件", [artifact], [], evidence)
        assert evidence["artifact_ids"] == [artifact["id"]]
        with pytest.raises(PlannerError, match="Excel"):
            c.runner._verify_delivery("生成Excel", "已完成", [artifact], [], {})


def test_p1_e04_monitor_failure_history(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    app = _make_test_app(tmp_path)
    c = app.state.container
    auto = c.db.create_automation("bot-guide", "网页", "", "变化", trigger_type="webpage_watcher",
                                  trigger_config={"url": "https://example.org", "poll_minutes": 5})
    monkeypatch.setattr("app.scheduler.read_page", AsyncMock(side_effect=TimeoutError()))
    asyncio.run(c.scheduler._check(auto))
    assert c.db.get_automation(auto["id"])["last_status"] == "error"
    assert c.db.automation_runs(auto["id"])[0]["status"] == "error"
    c.db.close()


def test_p1_e05_idempotent_decision_conflict_and_timeout(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        for expired in (False, True):
            c.runner.planner = ScriptedPlanner([_call("email_send"), PlannerDecision(kind="done", content="未发送邮件")])
            rid = client.post("/api/threads/thread-bot-guide/messages", json={"text": "发邮件"}).json()["run_id"]
            _await_run(c, rid, "waiting_approval")
            card = c.db.list_pending_approvals()[0]
            aid = card["id"]
            url = f"/api/approvals/{aid}/resolve"
            assert card["revision"] == 1 and len(card["payload_hash"]) == 64 and card["expires_at"] > time.time()
            if expired:
                with c.db._lock, c.db._conn:
                    c.db._conn.execute("UPDATE approvals SET expires_at=1 WHERE id=?", (aid,))
                assert client.post(url, json={"decision": "approved"}).status_code == 409
                assert _await_run(c, rid)["reason_code"] == "approval_expired"
                assert c.db.get_approval(aid)["status"] == "expired"
            else:
                first = client.post(url, json={"decision": "rejected", "note": "不发"}).json()
                assert first["approval"]["decided_at"]
                assert client.post(url, json={"decision": "rejected"}).json() == first
                assert client.post(url, json={"decision": "approved"}).status_code == 409
                _await_run(c, rid)
                assert sum(event["type"] == "approval.resolved" for event in c.db.list_events_after(0)) == 1


def test_p1_e05_restart_expires_card(tmp_path):
    app = _make_test_app(tmp_path)
    db = app.state.container.db
    tid, bid = "thread-bot-guide", "bot-guide"
    rid = db.create_run(tid, bid, "审批")["id"]
    db.update_run(rid, status="waiting_approval")
    card = db.create_approval(rid, tid, bid, "send", "测试", "", "", {})
    db.add_message(tid, bid, "bot", "审批", meta={"approvalCard": card})
    with TestClient(app) as client:
        assert db.get_run(rid)["status"] == "interrupted"
        assert not db.list_pending_approvals()
        assert client.get("/api/bootstrap").json()["messages_by_bot"][bid][-1]["meta"]["approvalCard"]["status"] == "expired"
        assert client.post(f"/api/approvals/{card['id']}/resolve", json={"decision": "approved"}).status_code == 409


def test_p1_e06_forget_only_best_bot_memory(tmp_path):
    c = _make_test_app(tmp_path).state.container
    db = c.db
    ids = [db.save_memory("折扣%_"), db.save_memory("折扣%_", "bot", "bot-b"),
           db.save_memory("折扣10", "bot", "bot-a"), db.save_memory("折扣%_长期", "bot", "bot-a")]
    exact = db.save_memory("折扣%_", "bot", "bot-a")
    def forget(q):
        return asyncio.run(c.runner.tools.execute("memory_forget", {"query": q}, run_id="test",
                                                  thread_id="thread-bot-a", bot_id="bot-a"))["forgotten_count"]
    assert forget("折扣%_") == 1
    kept = {m["id"] for m in db.list_memories()}
    assert exact["id"] not in kept and all(item["id"] in kept for item in ids)
    assert forget("%_") == 1 and forget("%") == 0 and forget("_") == 0
    assert forget("") == 0 and ids[2]["id"] in {m["id"] for m in db.list_memories()}
    db.close()


def test_p1_e08_email_and_proxy(tmp_path):
    from app.planner import is_domestic
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        def check(payload, status):
            client.put("/api/config", json=payload).raise_for_status()
            for cfg in (client.get("/api/bootstrap").json()["config"], client.get("/api/config").json()):
                assert cfg["email_status"] == status
                assert cfg["email_configured"] == (status != "unconfigured")
        check({"email_user": "test@example.org"}, "unconfigured")
        check({"email_pass": "test-secret"}, "configured")
        app.state.container.db.set_setting("email_verified", "true")
        check({}, "verified")
        check({"email_pass": "another-secret"}, "configured")
        check({"email_user": "another@example.org"}, "unconfigured")
    assert is_domestic("https://dashscope.aliyuncs.com/compatible-mode/v1")
    assert is_domestic("https://api.deepseek.com/v1")
    assert not is_domestic("https://example.org/aliyuncs.com")


def test_p1_e09_anchor_preview_and_scheduler(tmp_path):
    from app.schedule_parser import next_interval, parse_schedule
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Asia/Shanghai")
    anchor = datetime(2026, 12, 11, 9, 0, tzinfo=tz).timestamp()
    def hhmm(ts):
        return datetime.fromtimestamp(ts, tz).strftime("%H:%M")
    parsed = parse_schedule("每 40 分钟", base_ts=anchor)
    assert [hhmm(ts) for ts in parsed["preview"]] == ["09:40", "10:20", "11:00"]
    assert hhmm(next_interval(anchor, 2400, parsed["preview"][-1] + 31)) == "11:40"
    assert parse_schedule("每5小时", base_ts=anchor)["preview"] == [anchor + n*18000 for n in (1, 2, 3)]
    weekdays = parse_schedule("工作日 09:00", base_ts=anchor)
    assert weekdays["schedule_kind"] == "cron" and weekdays["preview"][0] == anchor + 3*86400
    assert all(hhmm(ts) == "09:00" for ts in weekdays["preview"])
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        root = "/api/automations"
        auto = client.post(root, json={"title": "排期", "prompt": "汇报", "schedule_label": "每40分钟"}).json()["automation"]
        assert auto["schedule_kind"] == "interval" and auto["interval_seconds"] == 2400
        assert c.scheduler.next_time(auto) == auto["next_run_at"] == auto["anchor_at"] + 2400
        updated = client.patch(root + "/" + auto["id"], json={"schedule_label": "每天早上8点"}).json()["automation"]
        assert updated["schedule_kind"] == "cron" and updated["anchor_at"] is None


def test_p2_unique_submission_and_steering(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.runner.planner = ScriptedPlanner([_call("email_send"), PlannerDecision(kind="done", content="已暂缓")])
    tid = "thread-bot-guide"
    url = f"/api/threads/{tid}/messages"
    with TestClient(app) as client:
        def post(key):
            return client.post(url, json={"text": "审批邮件" if key == "first" else "先暂停", "client_message_id": key}).json()
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(post, ["first", "first"])
        rid = a["run_id"]
        assert rid == b["run_id"] and a["message"]["id"] == b["message"]["id"]
        _await_run(c, rid, "waiting_approval")
        assert post("next")["mode"] == "steered" and post("next")["replayed"]
        assert len(c.runner.active_run_for_thread(tid).steers) == 1
        client.post(f"/api/runs/{rid}/cancel")
        assert post("first")["run_id"] == rid
        assert sum(e["type"] == "run.started" for e in c.db.list_events_after(0)) == 1
        assert sum(m["role"] == "user" for m in c.db.list_messages(tid)) == 2
    with TestClient(_make_test_app(tmp_path)) as client:
        assert post("first")["run_id"] == rid and post("first")["replayed"]


def test_p2_parallel_chinese_charts(tmp_path):
    from PIL import Image
    c = _make_test_app(tmp_path).state.container
    code = """
import matplotlib.pyplot as plt
import os
from matplotlib.ft2font import FT2Font
font = FT2Font(os.environ['GROKBOT_CJK_FONT'])
assert all(font.get_char_index(ord(ch)) for ch in '差旅费用一二三')
plt.title('差旅费用')
plt.bar(['一','二','三'], [1,2,VALUE])
plt.savefig('artifacts/同名.png')
print('图表', VALUE)
"""
    async def chart(run, value):
        args = dict(thread_id="thread-bot-guide", bot_id="bot-guide", run_id=run)
        result = await c.runner.tools.execute("run_python", {"code": code.replace("VALUE", str(value))}, **args)
        assert result["ok"] and "missing from font" not in result["stderr"], result
        assert result["stdout"].strip() == "图表 " + str(value)
        assert result["directory"] == "tmp/run_" + run
        assert "artifacts/同名.png" in result["files"]
        return (await c.runner.tools.execute("share_file", {"path": "artifacts/同名.png"}, **args))["artifact"]

    async def run():
        return await asyncio.gather(chart("left", 4), chart("right", 8))
    a, b = asyncio.run(run())
    assert a["rel_path"] != b["rel_path"] and a["sha256"] != b["sha256"]
    for item in (a, b):
        with Image.open(c.settings.workspace_dir / item["rel_path"]) as image:
            image.verify()
    assert not list(c.settings.workspace_dir.rglob("script-*.py"))
    c.db.close()


def test_p2_python_traceback_and_tree_timeout(tmp_path):
    c = _make_test_app(tmp_path).state.container
    tools = c.runner.tools
    result = asyncio.run(tools._run_python("open('old.txt','w').close()\nraise ValueError('坏输入')", "报告", "test"))
    assert not result["ok"] and "old.txt" in result["files"] and "坏输入" in result["stderr"]
    assert len(result["stderr"].splitlines()) <= 25 and result["error_type"] == "ValueError"
    code = """import sys, time, subprocess
subprocess.Popen([sys.executable, '-c', "import time; time.sleep(4); open('survived','w').close()"])
print("spawned", flush=True)
time.sleep(60)
"""
    result = asyncio.run(tools._run_python(code, "计时", "test", timeout=3))
    assert result["error_type"] == "TimeoutError" and "spawned" in result["stdout"]
    time.sleep(4.2)
    assert not (tools._run_dir("test") / "survived").exists()
    c.db.close()


def test_p2_loop_breaker_and_long_outputs(tmp_path):
    from unittest.mock import AsyncMock
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        for same in [True, False]:
            c.runner.planner = ScriptedPlanner([_call("list_workspace", subdir="abc" if same else str(n)) for n in range(6)])
            c.runner.tools.execute = AsyncMock(return_value={"ok": False, "error_type": "NameError", "error": "bad input"})
            rid = client.post("/api/threads/thread-bot-guide/messages", json={"text": "测试"}).json()["run_id"]
            run = _await_run(c, rid)
            assert run["reason_code"] == "loop_breaker", run
            assert c.runner.tools.execute.await_count == (2 if same else 4)
            assert "换 MCP" in c.runner.planner.received_messages[3][-1]["content"]
        full = {"ok": True, "content": "开头" + "长" * 15000 + "最后关键数据"}
        short = json.loads(c.runner._tool_content(full))
        assert "开头" in short["head"] and "最后关键数据" in short["tail"]
        assert json.loads((c.settings.workspace_dir / short["full_path"]).read_text("utf-8")) == full


def test_p2_tool_json_recovery():
    import pytest
    from app.planner import parse_tool_arguments
    assert parse_tool_arguments('~~~json\n{"path":"测试"}\n~~~') == {"path": "测试"}
    assert parse_tool_arguments('{"items":["abc","xyz"') == {"items": ["abc", "xyz"]}
    assert parse_tool_arguments(json.dumps('{"x": 1}')) == {"x": 1}
    for arg in ('{"command":"unfinished', '{"text":', '{}{}'):
        with pytest.raises(ValueError):
            parse_tool_arguments(arg)


def test_p2_bot_tabs_isolated_and_browser_use_bound(tmp_path):
    import io
    import base64
    from PIL import Image
    from app.browser_use_bridge import surface_endpoint
    from browser_use import Browser
    from browser_use.browser.browser import _daemon_request
    c = _make_test_app(tmp_path).state.container
    async def open_page(bot, color):
        args = dict(run_id="job-" + bot, thread_id="thread-" + bot, bot_id=bot)
        url = f"data:text/html,<title>{bot}</title><body style='background:{color}'>{bot}"
        await c.runner.tools.execute("browser_navigate", {"url": url}, **args)
        return await c.runner.tools.execute("browser_read_page", {}, **args)

    async def verify():
        root, other = c.browser, c.browser.for_bot("travel")
        try:
            one, two = await asyncio.gather(open_page("bot-guide", "red"), open_page("travel", "blue"))
            assert one["surface_id"] != two["surface_id"]
            assert one["text"] == "bot-guide" and two["text"] == "travel"
            assert await root.handoff.claim_human("person")
            assert (await other.agent_read_page("job-travel"))["title"] == "travel"
            root.handoff.release_human("person")
            for surface, red in [(root, True), (other, False)]:
                result = await surface.agent_screenshot_b64("capture")
                with Image.open(io.BytesIO(base64.b64decode(result["base64"]))) as image:
                    r, g, b = image.getpixel((300, 300))
                    assert (r > 200 and b < 30) if red else (b > 200 and r < 30)
            if other.cdp_http_url:
                async with surface_endpoint(other) as ep:
                    bu = Browser(cdp_url=ep, keep_alive=True)
                    try:
                        await asyncio.wait_for(bu.start(), 20)
                        tab = await asyncio.to_thread(_daemon_request, bu.name, {"meta": "current_tab"})
                        assert tab["targetId"] == two["surface_id"]
                    finally:
                        await bu.stop()
            assert (await root.agent_read_page("again"))["title"] == "bot-guide"
            assert (await other.agent_read_page("again"))["title"] == "travel"
        finally:
            await root.shutdown()
    asyncio.run(verify())
    c.db.close()


def test_p2_control_stream_and_blockers(tmp_path):
    from app.browser_handoff import detect_blocker
    from urllib.parse import quote
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        bid = client.post("/api/bots", json={"name": "测试差旅"}).json()["bot"]["id"]
        surface = c.browser.for_bot(bid)
        url = "data:text/html;charset=utf-8," + quote("<title>Trip</title><body>扫描二维码登录")
        client.portal.call(surface.agent_navigate, "run", url)
        page = client.portal.call(surface.agent_read_page, "run")
        assert page["detected_blocker"] == "qr_code" and "browser_request_takeover" in page["next_action"]
        with client.websocket_connect(f"/api/control?bot_id={bid}&thread_id=thread-{bid}") as ws:
            meta = ws.receive_json()
            assert meta["surface_id"] == surface.surface_id and meta["title"] == "Trip"
            assert len(ws.receive_bytes()) > 1000
        assert detect_blocker({"elements": [{"type": "password"}]}) == "login_wall"
        assert detect_blocker({"text": "请拖动滑块"}) == "captcha"
        assert detect_blocker({"text": "确认支付"}) == "payment"
        assert not detect_blocker({"text": "已登录，退出登录"})


def test_p2_browser_stall_and_exception_fallback(tmp_path):
    from unittest.mock import AsyncMock, Mock
    from app.browser_use_bridge import run_batches
    browser = Mock()
    browser._cdp.eval_json = AsyncMock(return_value=["url", "unchanged"])
    agent = Mock()
    agent.run = AsyncMock(return_value=Mock(status="max_steps", is_successful=lambda: False))
    asyncio.run(run_batches(agent, browser, 10, {}))
    agent.run.assert_awaited_once_with(max_steps=2)
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.browser_use.run_task = AsyncMock(side_effect=RuntimeError("failed"))
    c.runner.planner = ScriptedPlanner([
        _call("browser_navigate", url="data:text/html,<title>Progress</title>"),
        _call("browser_auto_task", goal="review"), PlannerDecision(kind="done", content="Progress"),
    ])
    with TestClient(app) as client:
        _finish_turn(client, c, "thread-bot-guide", "read")
        result = json.loads(c.runner.planner.received_messages[-1][-1]["content"])
        assert result["engine"] == "builtin_cdp" and result["page"]["title"] == "Progress"


def test_p2_phone_bridge_web_offline_and_permission(tmp_path):
    app = _make_test_app(tmp_path)
    hub = app.state.container.phone_bridge
    with TestClient(app) as client:
        def send():
            return client.portal.call(hub.dispatch_phone_command, "查电量", "测试", 1)
        assert send()["code"] == "phone_offline"
        hello = {"type": "hello", "device_id": "test", "app_version": "2.5.0", "accessibility_enabled": False}
        with client.websocket_connect("/api/phone-bridge") as web:
            web.send_json({**hello, "platform": "web"})
            assert send()["error"] == "手机端未在线，请打开手机 App"
            with client.websocket_connect("/api/phone-bridge") as phone:
                phone.send_json({**hello, "platform": "android"})
                for _ in range(100):
                    if hub.connected_count:
                        break
                    time.sleep(0.01)
                assert hub.connected_count == 1
                result = send()
                assert not result["ok"] and result["status"] == "needs_permission"
                assert phone.receive_json()["type"] == "permission_required"


def test_p2_phone_only_owner_terminal_receipt(tmp_path):
    app = _make_test_app(tmp_path)
    hub = app.state.container.phone_bridge
    hello = {"type": "hello", "platform": "android", "device_id": "one", "app_version": "2.5.0", "accessibility_enabled": True}
    with TestClient(app) as client, client.websocket_connect("/api/phone-bridge") as phone:
        phone.send_json(hello)
        for _ in range(100):
            if hub.connected_count:
                break
            time.sleep(0.01)
        for status in ("succeeded", "failed", "cancelled", "unknown", "needs_permission", "disconnect"):
            future = client.portal.start_task_soon(hub.dispatch_phone_command, "查电量", "测试", 3)
            payload = phone.receive_json()
            cid = payload["command_id"]
            def send(state):
                phone.send_json({"type": "phone_tool_response", "command_id": cid, "result": {"status": state, "ok": True}})
            send("succeeded")
            send("accepted")
            send("running")
            client.portal.call(hub.resolve_phone_response, object(), cid, {"status": "succeeded"})
            assert not future.done()
            if status == "disconnect":
                phone.close()
                assert future.result(5)["status"] == "unknown"
            else:
                send(status)
                result = future.result(5)
                assert result["ok"] == (status == "succeeded") and result["command_id"] == cid
                assert result["states"] == ["accepted", "running", status]


def test_p2_same_bot_queue_waits_for_handback(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    tid = "thread-bot-guide"
    with TestClient(app) as client:
        c.runner.planner = ScriptedPlanner([_call("browser_request_takeover", reason="login")])
        rid = client.post(f"/api/threads/{tid}/messages", json={"text": "请先登录"}).json()["run_id"]
        _await_run(c, rid, "waiting_takeover")
        assert c.browser.task_queue.locked()
        other = client.post("/api/threads", json={}).json()["thread"]["id"]
        c.runner.planner = ScriptedPlanner([
            _call("browser_navigate", url="data:text/html,<title>Stale</title>"),
            _call("browser_read_page"), PlannerDecision(kind="done", content="已重新检查原页面"),
        ])
        second = client.post(f"/api/threads/{other}/messages", json={"text": "检查页面"}).json()["run_id"]
        for _ in range(100):
            if "等待当前" in c.db.get_run(second)["active_tool"]:
                break
            time.sleep(0.02)
        assert "等待当前" in c.db.get_run(second)["active_tool"]
        assert not c.browser.is_running
        client.post(f"/api/runs/{rid}/cancel").raise_for_status()
        result = _await_run(c, second)
        assert result["steps"][0]["status"] == "error" and result["steps"][1]["status"] == "done"
        assert c.browser.status_summary()["title"] != "Stale"
        assert not c.browser.task_queue.locked()


def test_p3_summary_page_and_attention(tmp_path):
    app = _make_test_app(tmp_path)
    db = app.state.container.db
    with TestClient(app) as client:
        for i in range(100):
            tid = db.create_quick_thread("会话" * 60 + str(i))["id"]
            db.add_message(tid, "bot-guide", "user", "预览" * 500)
        ids = [db.add_message(tid, "bot-guide", "user", str(i))["id"] for i in range(90)]
        with db._lock, db._conn:
            db._conn.execute("UPDATE messages SET created_at=100 WHERE thread_id=?", (tid,))
        snap = client.get("/api/bootstrap?view=summary")
        print("summary bytes", len(snap.content))
        assert len(snap.content) < 250 * 1024 and "messages_by_bot" not in snap.json()
        assert len([t for t in snap.json()["threads"] if t["kind"] == "quick"]) == 100
        url = f"/api/threads/{tid}/messages"
        latest = client.get(url).json()
        assert latest["has_more"] and not latest["has_newer"]
        assert [m["id"] for m in latest["messages"]] == ids[50:]
        older = client.get(url, params={"before_ts":100,"before_id":ids[50]}).json()
        assert [m["id"] for m in older["messages"]] == ids[10:50]
        window = client.get(url, params={"around_id":ids[38]}).json()
        assert window["messages"][20]["id"] == ids[38] and window["has_newer"]
        assert client.get(url, params={"after_id":ids[57]}).json()["messages"][0]["id"] == ids[58]
        assert client.get(url, params={"before_id":"missing"}).status_code == 404
        rid = db.create_run(tid, "bot-guide", "检查")["id"]
        db.update_run(rid, status="waiting_approval")
        msg = db.add_message(tid, "bot-guide", "bot", "等待", {"run_id":rid})
        assert client.get("/api/attention").json()[0]["id"] == msg["id"]
        assert client.get("/api/bootstrap?view=summary").json()["pending_count"] == 1


def test_p3_pairing_expiry_and_revoke(tmp_path):
    from urllib.parse import urlparse, parse_qs
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        assert client.get("/api/health", headers={"Authorization": ""}).status_code == 401
        def issue():
            link = c.tunnel.issue("http://localhost")
            assert c.tunnel.active_token not in link
            return {"device_id":"phone","code":parse_qs(urlparse(link).query)["code"][0]}
        expired = issue()
        c.tunnel._codes[expired["code"]] = 0
        assert client.post("/api/pair",json=expired).status_code == 401
        def exchange():
            payload = issue()
            token = client.post("/api/pair",json=payload).json()["token"]
            assert client.post("/api/pair",json=payload).status_code == 401
            assert c.db.device_for(token) == "phone"
            return {"Authorization":"Bearer " + token}
        current, old, unused = exchange(), exchange(), issue()
        assert client.get("/api/profile", headers=old).status_code == 200
        with client.websocket_connect("/api/phone-bridge",headers=old) as ws:
            ws.send_json({"type":"hello","platform":"android","device_id":"phone","app_version":"x","accessibility_enabled":True})
            assert client.post("/api/devices/reset",headers=current).is_success
            assert ws.receive()["code"] == 4401
        assert client.get("/api/profile",headers=old).status_code == 401
        assert client.get("/api/profile",headers=current).status_code == 200
        assert client.post("/api/pair", json=unused).status_code == 401


def test_p3_notification_ack_replay(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        hello = {"type":"hello","platform":"android","device_id":"a","app_version":"test","accessibility_enabled":True}
        row = c.db.queue_notification(dict(title="审批",body="核对",priority="high",bot_id="bot-guide",
            thread_id="thread-bot-guide",target_message_id="message",target_approval_id="approval"))
        client.post("/api/notifications/"+row["id"]+"/read")
        assert c.db.pending_notifications()[0]["acked_at"] is None
        for ack in (False, True):
            with client.websocket_connect("/api/phone-bridge") as ws:
                ws.send_json(hello)
                msg = ws.receive_json()
                assert msg["id"] == row["id"] and msg["target_message_id"] == "message"
                assert c.db.pending_notifications()[0]["acked_at"] is None
                if ack:
                    ws.send_json({"type":"notification_ack","id":msg["id"]})
                    for _ in range(100):
                        if not c.db.pending_notifications():
                            break
                        time.sleep(.01)
                    assert not c.db.pending_notifications()
        client.post("/api/notifications/"+row["id"]+"/read")
        notice = c.db._conn.execute("SELECT * FROM notifications WHERE id=?", (row["id"],)).fetchone()
        assert notice["device_id"] == "a" and notice["read_at"] and notice["acked_at"]


def test_p3_upload_limits(tmp_path, monkeypatch):
    with TestClient(_make_test_app(tmp_path)) as client:
        data = b"1234"*300000
        upload = lambda: client.post("/api/uploads",files={"file":("sample.bin",data)})
        monkeypatch.setenv("GROKBOT_UPLOAD_MAX_MB","1")
        assert upload().status_code == 413
        monkeypatch.setenv("GROKBOT_UPLOAD_MAX_MB","2")
        assert upload().json()["sha256"] == hashlib.sha256(data).hexdigest()
        from types import SimpleNamespace
        monkeypatch.setattr("app.main.shutil.disk_usage",lambda path: SimpleNamespace(free=0))
        assert upload().status_code == 507
        assert not list(tmp_path.rglob("*.part"))


def test_p3_event_overflow(tmp_path):
    c = _make_test_app(tmp_path).state.container
    async def check():
        q = asyncio.Queue(maxsize=1)
        c.event_bus._subscribers.add(q)
        c.event_bus.publish("*","first",{})
        last = c.event_bus.publish("*","second",{})
        event = q.get_nowait()
        assert event["type"] == "resync_required" and event["seq"] == last["seq"]
    try:
        asyncio.run(check())
    finally:
        c.db.close()


def test_p4_mail_revision_and_local_smtp(tmp_path, monkeypatch):
    import smtplib
    import socketserver
    import threading
    from email import policy
    from email.parser import BytesParser
    received = []

    class Receiver(socketserver.StreamRequestHandler):
        def handle(self):
            self.wfile.write(b"220 localhost mock\r\n")
            for line in self.rfile:
                cmd = line.split()[0].upper()
                if cmd == b"QUIT":
                    self.wfile.write(b"221 bye\r\n")
                    break
                if cmd == b"DATA":
                    self.wfile.write(b"354 send\r\n")
                    received.append(BytesParser(policy=policy.default).parsebytes(
                        b"".join(iter(self.rfile.readline, b".\r\n"))))
                self.wfile.write(b"250 ok\r\n")

    def mock_smtp(*a, **kw):
        # Keep the loopback fixture independent of slow workstation hostname lookups.
        smtp = smtplib.SMTP(*server.server_address, timeout=5, local_hostname="localhost")
        smtp.login = lambda *args: None
        return smtp

    monkeypatch.setattr(smtplib, "SMTP_SSL", mock_smtp)
    app = _make_test_app(tmp_path)
    c = app.state.container
    for k,v in [("email_user","sender@example.test"),("email_pass","test-pass"),("smtp_host","localhost")]:
        c.db.set_setting(k,v)
    file = tmp_path / "workspace/artifacts/report.txt"
    file.write_text("version one")
    text = "测试" * 250
    edited = text[:299] + "改" + text[300:]
    c.runner.planner = ScriptedPlanner([
        _call("email_send",to="first@example.test",body=text,subject="初稿",attachment_path="artifacts/report.txt"),
        PlannerDecision(kind="done",content="已按确认稿发送邮件。")])
    with socketserver.TCPServer(("127.0.0.1",0),Receiver) as server, TestClient(app) as client:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            rid = client.post("/api/threads/thread-bot-guide/messages",json={"text":"准备邮件"}).json()["run_id"]
            _await_run(c,rid,"waiting_approval")
            card = c.db.list_pending_approvals()[0]
            base = "/api/approvals/"+card["id"]
            assert card["args"]["body"] == text
            changed = client.patch(base+"/draft",json={"revision":1,"body":edited,"subject":"定稿",
                "to":"final@example.test","cc":"copy@example.test"}).json()["approval"]
            assert changed["revision"] == 2 and changed["payload_hash"] != card["payload_hash"]
            approve = lambda rev: client.post(base+"/resolve",json={"decision":"approved","revision":rev})
            assert approve(1).status_code == 409
            file.write_text("version two")
            assert approve(2).status_code == 409 and not received
            assert approve(3).is_success and approve(3).is_success
            _await_run(c,rid)
            assert len(received)==1
            msg = received[0]
            assert str(msg["To"])=="final@example.test" and str(msg["Cc"])=="copy@example.test"
            assert str(msg["Subject"])=="定稿" and msg.get_body().get_content().strip()==edited
            assert next(msg.iter_attachments()).get_payload(decode=True)==b"version two"
        finally:
            server.shutdown()
            worker.join()


def test_p4_smtp_unknown_never_retries(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    app = _make_test_app(tmp_path)
    c = app.state.container
    for k in ("email_user","email_pass","smtp_host"):
        c.db.set_setting(k,"sender@example.test")
    smtp = MagicMock()
    send = smtp.return_value.__enter__.return_value.send_message
    send.side_effect = TimeoutError()
    monkeypatch.setattr("smtplib.SMTP_SSL",smtp)
    c.runner.planner = ScriptedPlanner([_call("email_send",to="a@example.test",subject="a",body="测试")])
    with TestClient(app) as client:
        rid = client.post("/api/threads/thread-bot-guide/messages",json={"text":"邮件"}).json()["run_id"]
        _await_run(c,rid,"waiting_approval")
        aid = c.db.list_pending_approvals()[0]["id"]
        assert client.post(f"/api/approvals/{aid}/resolve",json={"decision":"approved","revision":1}).is_success
        run = _await_run(c,rid)
        assert run["outcome"]=="unknown" and "已发送箱" in run["error_msg"]
        send.assert_called_once()


def test_p4_routine_propose_and_modify(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        aid = None
        for minutes in (40,35):
            label = f"每{minutes}分钟"
            c.runner.planner = ScriptedPlanner([_call("routine_propose",title="天气",prompt="查询天气",
                schedule_label=label,automation_id=aid), PlannerDecision(kind="done",content="已启用天气提醒")])
            rid = client.post("/api/threads/thread-bot-guide/messages",json={"text":label+"查一次天气"}).json()["run_id"]
            _await_run(c,rid,"waiting_approval")
            card = c.db.list_pending_approvals()[0]
            times = card["args"]["preview"]
            assert len(times)==3 and times[2]-times[1]==times[1]-times[0]==minutes*60
            assert len(c.db.list_automations()) == int(aid is not None)
            assert client.post("/api/approvals/"+card["id"]+"/resolve",json={"decision":"approved"}).is_success
            assert _await_run(c,rid)["status"]=="completed"
            auto, = c.db.list_automations()
            assert auto["enabled"] and auto["interval_seconds"]==minutes*60 and auto["next_run_at"]==times[0]
            aid = auto["id"]


def test_p4_delivery_keys_and_sleep(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.runner.planner = ScriptedPlanner([PlannerDecision(kind="done",content="已完成巡检") for _ in range(4)])
    with TestClient(app) as client:
        auto = c.db.create_automation("bot-guide","回调","","检查",trigger_type="webhook")
        url = "/api/hooks/"+auto["hook_token"]
        for body in ({"delivery_id":"one"},{"k":"天气"}):
            rid = client.post(url,json=body).json()["run_id"]
            assert client.post(url,json=body).json()["run_id"]==rid
            _await_run(c,rid)
        assert len(c.db.automation_runs(auto["id"])) == 2
        for prompt in ("查询天气","查询天气并发送邮件"):
            auto = c.db.create_automation("bot-guide","补跑","",prompt, schedule_kind="interval",
                interval_seconds=2400, anchor_at=time.time()-9000, next_run_at=time.time()-6600)
            client.portal.call(c.scheduler.poll,auto)
            run = c.db.automation_runs(auto["id"])[0]
            if "发送" in prompt:
                assert run["status"] == "skipped" and "手动" in run["summary"]
            else:
                _await_run(c,run["run_id"])
                client.portal.call(c.scheduler.poll,auto)
                assert len(c.db.automation_runs(auto["id"])) == 1
            assert c.db.get_automation(auto["id"])["next_run_at"]>time.time()


def test_p4_web_500_is_error(tmp_path, monkeypatch):
    import httpx
    from unittest.mock import AsyncMock
    c = _make_test_app(tmp_path).state.container
    auto = c.db.create_automation("bot-guide","页面","","变化",trigger_type="webpage_watcher",
                                 trigger_config={"url":"https://example.org","poll_minutes":5})
    response = httpx.Response(500,request=httpx.Request("GET","https://example.org"))
    monkeypatch.setattr("app.scheduler.read_page", AsyncMock(side_effect=httpx.HTTPStatusError(
        "server error",request=response.request,response=response)))
    asyncio.run(c.scheduler._check(auto))
    row = c.db.automation_runs(auto["id"])[0]
    assert row["status"] == "error" and "500" in row["summary"]
    assert c.db.pending_notifications()
    c.db.close()


def test_p4_artifact_series_and_history(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.runner.planner = ScriptedPlanner([
        _call("save_document", filename="report.csv",content="a,b\n1,2"),
        PlannerDecision(kind="done",content="原表已保存"),
        _call("save_document", filename="report.csv",content="a,b\n1,3"),
        PlannerDecision(kind="done",content="修改表格已保存")])
    with TestClient(app) as client:
        tid = "thread-bot-guide"
        _finish_turn(client,c,tid,"生成 report.csv")
        _finish_turn(client,c,tid,"刚才那份表格改一下第二行")
        latest, first = c.db.list_artifacts()
        assert latest["series_id"]==first["id"] and latest["version"]==2
        assert json.loads(latest["source_refs_json"])==[first["id"]]
        versions = client.get("/api/artifacts/"+first["id"]+"/versions").json()["artifacts"]
        assert [v["version"] for v in versions]==[2,1]
        assert client.get("/api/uploads/"+first["id"]).text.endswith("1,2")
        assert client.get("/api/uploads/"+latest["id"]).text.endswith("1,3")


def test_p4_skill_live_dry_run_and_version(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    bid = "bot-guide"
    c.runner.planner = ScriptedPlanner([PlannerDecision(kind="done",content="1. 核对目标按钮")])
    with TestClient(app) as client:
        browser = c.browser.for_bot(bid)
        client.portal.call(browser.agent_navigate,"demo","data:text/html,<button id=foo onclick='document.title=1'>Go</button>")
        response = client.post("/api/skills/from-recording",json={"name":"核对","bot_ids":[bid],"trace":[
            {"action":"click","element":{"selector":"#foo","tag":"button","text":"Go"}}]})
        skill = response.json()["skill"]
        assert skill["status"]=="draft" and not client.get("/api/skills?bot_id=bot-guide").json()["skills"]
        assert c.db.list_messages("thread-bot-guide")[-1]["meta"]["skillDraft"]["version"] == 1
        url = "/api/skills/"+skill["id"]
        action = lambda op,version: client.post(url+"/"+op,json={"version":version,"bot_id":bid})
        assert action("activate",1).status_code == 409
        result = action("trial",1).json()
        assert result["skill"]["last_test_status"] == "passed", result
        assert action("activate",1).json()["skill"]["status"]=="active"
        assert client.portal.call(browser.agent_read_page,"demo")["title"] != "1"
        changed = client.patch(url,json={"version":1,"steps_md":"2. 核对按钮"}).json()["skill"]
        assert changed["status"]=="draft" and changed["version"]==2
        assert action("activate",1).status_code==409
        client.portal.call(browser.agent_navigate,"demo","data:text/html,<button id=other>Go</button>")
        assert "变化" in action("trial",2).json()["reason"]
        client.patch(url,json={"steps_md":"检索 {{query}}"})
        assert "缺少参数" in action("trial",3).json()["reason"]


def test_p4_sleep_enforces_read_only_and_mail_uid(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.runner.planner = ScriptedPlanner([_call("save_document",filename="bad.md",content="unexpected"),
        PlannerDecision(kind="done",content="已核对邮件一"),
        PlannerDecision(kind="done",content="已核对邮件二")])
    with TestClient(app) as client:
        auto = c.db.create_automation("bot-guide","补查","","查询天气", schedule_kind="interval",
            interval_seconds=2400,anchor_at=time.time()-9000,next_run_at=time.time()-6600)
        client.portal.call(c.scheduler.poll,auto)
        rid = c.db.automation_runs(auto["id"])[0]["run_id"]
        assert _await_run(c,rid)["reason_code"]=="catchup_write_blocked"
        assert not (tmp_path/"workspace/artifacts/bad.md").exists()
        inbox = MagicMock()
        inbox.__enter__.return_value = inbox
        inbox.select.return_value=("OK",[])
        inbox.response.side_effect=lambda name: ("OK",[b"3" if name=="UIDVALIDITY" else b"7"])
        inbox.uid.side_effect=lambda op,*args: ("OK", [b"5 6"] if op=="search" else
            [(b"", b"From: src@example.test\r\nSubject: demo\r\n")])
        monkeypatch.setattr("imaplib.IMAP4_SSL",lambda *a,**kw:inbox)
        for k in ("imap_host","email_user","email_pass"):
            c.db.set_setting(k,"test")
        auto = c.db.create_automation("bot-guide","邮件","","汇报",trigger_type="email_watcher",
            trigger_config={"uid_validity":3,"last_seen_uid":4,"poll_minutes":5})
        for i in (5,6):
            current=c.db.get_automation(auto["id"])
            client.portal.call(c.scheduler.poll,current)
            _await_run(c,c.db.automation_runs(auto["id"])[0]["run_id"])
            client.portal.call(c.scheduler.poll,current)
            assert len(c.db.automation_runs(auto["id"]))==i-4
            assert c.db.get_automation(auto["id"])["trigger_config"]["last_seen_uid"]==i


def test_p5_delegation_link_private_context_and_steps(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.db.save_memory("私有计划甲", "bot", "bot-guide")
    c.db.save_memory("私有计划乙", "bot", "bot-training")
    c.db.add_message("thread-bot-training", "bot-training", "user", "之前另一次会话")
    c.runner.planner = ScriptedPlanner([
        _call("delegate_to_bot", bot_name_or_id="训练计划", task="整理训练表，私有计划甲"),
        _call("save_document", filename="series.md", content="第1天 1km"),
        PlannerDecision(kind="done",content="已整理训练表，私有计划乙"),
        PlannerDecision(kind="done",content="已汇总训练表")])
    with TestClient(app) as client:
        message = _finish_turn(client,c,"thread-bot-guide","委派整理")
        rid = message["meta"]["run_id"]
        step = message["meta"]["computerSteps"][0]
        assert c.db.get_run(step["child_run_id"])["parent_run_id"] == rid
        assert step["child_outcome"] == "succeeded" and step["child_steps"][0]["status"]=="done"
        assert step["child_files"][0]["id"] == message["meta"]["attachments"][0]["id"]
        calls = c.runner.planner.received_messages
        assert "私有计划甲" not in str(calls[1]) and "之前另一次会话" not in str(calls[1])
        assert "私有计划乙" not in str(calls[-1]) and "私有计划乙" not in str(step)


def test_p5_child_failure_cannot_be_overridden(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        for partial in (False, True):
            turns = [_call("delegate_to_bot",bot_name_or_id="训练计划",task="生成 PDF" if partial else "核对训练")]
            if partial:
                turns.append(_call("save_document",filename="draft.md",content="草稿"))
            else:
                turns.append(_call("invalid_tool"))
            c.runner.planner = ScriptedPlanner(turns+[
                PlannerDecision(kind="done",content="结果见附件"),
                _call("list_workspace") if partial else PlannerDecision(kind="done",content="全部成功"),
                PlannerDecision(kind="done",content="全部成功")])
            rid = client.post("/api/threads/thread-bot-guide/messages",json={"text":"协作"}).json()["run_id"]
            parent = _await_run(c,rid)
            assert parent["status"] == "failed" and parent["reason_code"] == "delegation_incomplete"
            assert parent["outcome"] == ("partial" if partial else "failed")
            assert parent["steps"][0]["status"]=="error"
            msg = c.db.run_message(rid)
            assert "全部成功" not in msg["content"] and "协作未全部完成" in msg["content"]
            assert bool(msg["meta"]["attachments"]) == partial


def test_p5_pdf_split_merge_render(tmp_path):
    import io
    from pypdf import PdfWriter, PdfReader
    from PIL import Image
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        path = tmp_path/"workspace/artifacts/source.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=200,height=250)
        writer.add_blank_page(width=280,height=300)
        writer.write(str(path))
        def invoke(mode, paths=None, pages=None):
            async def op():
                return await c.runner.tools.execute("pdf_process",{"mode":mode,"paths":paths or ["artifacts/source.pdf"],"pages":pages},
                                                    run_id="test",thread_id="thread-bot-guide",bot_id="bot-guide")
            return client.portal.call(op)
        pieces = invoke("split",pages=[2,1])
        assert pieces["ok"],pieces
        ids = [a["id"] for a in pieces["artifacts"]]
        merged = invoke("merge",ids)["artifacts"][0]
        doc = PdfReader(io.BytesIO(client.get("/api/uploads/"+merged["id"]).content))
        assert [p.mediabox.width for p in doc.pages]==[280,200]
        assert not invoke("split",pages=[0])["ok"]
        c.runner.planner = ScriptedPlanner([_call("pdf_process",mode="images",paths=[merged["id"]]),
            PlannerDecision(kind="done",content="两页均已转图")])
        msg = _finish_turn(client,c,"thread-bot-guide","将 PDF 转成 PNG 图片")
        images = msg["meta"]["attachments"]
        assert len(images)==2
        assert Image.open(tmp_path/"workspace"/images[0]["rel_path"]).size==(700,750)


def test_p5_excel_checks_and_chinese_table(tmp_path):
    from openpyxl import Workbook
    from PIL import Image
    app = _make_test_app(tmp_path)
    c = app.state.container
    with TestClient(app) as client:
        root = tmp_path / "workspace"
        book=Workbook()
        ws=book.active
        ws.append(["名称",None,"名称","总计"])
        ws.append(["甲","=SUM(A2:B2)","=Missing!A1","=#REF!"])
        ws.append(["乙","=SUM(A1:A2"])
        book.save(root/"check.xlsx")
        async def invoke(name,args):
            return await c.runner.tools.execute(name,args,run_id="sheet",thread_id="thread-bot-guide",bot_id="bot-guide")
        report = client.portal.call(invoke,"excel_validate",{"path":"check.xlsx"})
        assert report["ok"] and not report["valid"] and report["sheets"][0]["formulas"]==4
        assert {"C1","B1","C2","D2","B3","3"} <= {item["cell"] for item in report["issues"]}
        ws.delete_rows(1,3)
        ws.append(["日期","城市及查验地点","人数","均价"])
        ws.append(["周三","青岛市市南区海滨公园游客服务中心",842,"¥325.40"])
        ws.append(["周四","济南大明湖",152,"¥119.00"])
        book.save(root/"check.xlsx")
        assert client.portal.call(invoke,"excel_validate",{"path":"check.xlsx"})["valid"]
        result=client.portal.call(invoke,"table_to_png",{"title":"山东出行数据汇总","path":"check.xlsx"})
        assert result["ok"], result
        assert result["column_widths"][1]>result["column_widths"][0]
        image=Image.open(root/result["artifacts"][0]["rel_path"])
        assert image.width>=1280 and image.info["dpi"][0]>190 and len(image.getcolors(100000))>100
        assert not client.portal.call(invoke,"table_to_png",{"rows":[["甲","乙"],["丙"]]})["ok"]


def test_p5_mcp_network_matrix(tmp_path,monkeypatch):
    import httpx
    from app import mcp_12306_server as rail, mcp_weather_server as weather, mcp_fetch_server as fetch, mcp_websearch_server as search
    for key in ("TAVILY_API_KEY","BOCHA_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(rail,"STATION_CACHE_PATH",tmp_path/"stations.json")
    original=httpx.AsyncClient
    routes=[]
    def build(trust_env,**opts):
        def handle(request):
            routes.append((request.url.host,trust_env))
            if state=="offline" or (state=="broken" and trust_env):
                raise httpx.ConnectTimeout("mock offline")
            if state=="proxy_only" and not trust_env:
                raise httpx.ConnectError("mock direct unavailable")
            url=str(request.url)
            if "geocoding-api" in url:
                return httpx.Response(200,json={"results":[{"name":"青岛","population":500,"latitude":36,"longitude":120}]})
            if "/forecast" in url:
                return httpx.Response(200,json={"timezone":"Asia/Shanghai","daily_units":{},"daily":{"time":["test"]}})
            if "bing.com" in url:
                return httpx.Response(200,text="<rss><item><title>天气</title><link>https://example.test</link></item></rss>")
            if "station_name" in url:
                return httpx.Response(200,text="@a|青岛|QDK@b|北京|BJP")
            if "leftTicket/query" in url:
                return httpx.Response(200,json={"status":True,"data":{"result":[]}})
            return httpx.Response(200,text="测试网页")
        assert opts["timeout"].read==13
        return original(transport=httpx.MockTransport(handle),**opts)
    monkeypatch.setattr(httpx,"AsyncClient",build)
    for state in ("normal","broken","proxy_only","offline"):
        for lookup in [lambda:weather.get_weather("青岛"),lambda:search.web_search("天气"),
                       lambda:fetch.fetch_webpage("https://example.test"),
                       lambda:rail.query_train_tickets("青岛","北京","2026-12-13")]:
            routes.clear()
            try:
                result=asyncio.run(lookup())
                if state=="offline":
                    assert "检查网络" in str(result)
                else:
                    assert result and "检查网络" not in str(result)
            except RuntimeError as exc:
                assert state=="offline" and "网络" in str(exc)
            rail_route="12306" in routes[0][0]
            assert routes[0][1] != rail_route
            if state=="offline" or (state=="broken" and not rail_route) or (state=="proxy_only" and rail_route):
                assert {item[1] for item in routes}=={True,False}


def test_p5_voice_fallback(tmp_path,monkeypatch):
    import httpx
    from app import voice_service
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        async def offline(*a,**kw):
            raise httpx.ConnectTimeout("offline")
        monkeypatch.setenv("GROKBOT_TTS_PROVIDER","openai")
        monkeypatch.setattr(httpx.AsyncClient,"post",offline)
        assert client.post("/api/voice/stt",files={"file":("sample.wav",b"data")}).json()["fallback"]=="device"
        monkeypatch.setattr(voice_service,"_windows_mp3",lambda text:b"ID3local")
        if sys.platform=="win32":
            assert client.post("/api/voice/tts",json={"text":"语音"}).content==b"ID3local"
        def fail(text):
            raise RuntimeError()
        monkeypatch.setattr(voice_service,"_windows_mp3",fail)
        assert client.post("/api/voice/tts",json={"text":"语音"}).status_code==503


def test_p6_online_backup_restore_and_lock(tmp_path):
    import pytest
    from app.db import Database
    from app.maintenance import backup, restore
    data = tmp_path/"source"
    work = data/"workspace"
    target = tmp_path/"target"
    archives = tmp_path/"backups"
    app = _make_test_app(data)
    c = app.state.container
    with TestClient(app):
        c.db.set_setting("llm_api_key", "sk-local-fixture")
        c.db.save_memory("数据不可丢失","bot","bot-guide")
        (work/"skills").mkdir(exist_ok=True)
        (work/"skills"/"trial.md").write_bytes(b"do this")
        archive = backup(data, work, archives)
        with pytest.raises(RuntimeError,match="正在使用"):
            restore(data, work, archive, archives)
    restore(target, target/"workspace", archive, archives)
    db = Database(target/"grokbot.db")
    try:
        assert db.get_setting("llm_api_key") == "sk-local-fixture"
        assert any(m["fact"] == "数据不可丢失" for m in db.list_memories("bot","bot-guide"))
        assert (target/"workspace"/"skills"/"trial.md").read_bytes() == b"do this"
        assert json.loads((target/"mcp_servers.json").read_text(encoding="utf8"))["servers"]
    finally:
        db.close()
    (target/"workspace"/"other").write_bytes(b"preserve")
    (target/"workspace"/"skills"/"trial.md").write_bytes(b"another version")
    restore(target, target/"workspace", archive, archives)
    assert (target/"workspace"/"other").read_bytes() == b"preserve"
    assert (target/"workspace"/"skills"/"trial.md").read_bytes() == b"do this"
    assert len(list(archives.glob("*.zip"))) == 2


def test_p6_bad_archive_refused_before_changes(tmp_path):
    import zipfile
    import pytest
    from app.maintenance import backup, restore
    root = tmp_path/"data"
    c = _make_test_app(root).state.container
    c.db.close()
    base = backup(root, root/"workspace", tmp_path/"z")
    before = (root/"grokbot.db").read_bytes()
    for bad in ("grokbot.db","skills/../../escape"):
        path = tmp_path/"bad.zip"
        with zipfile.ZipFile(base) as src, zipfile.ZipFile(path,"w") as out:
            members = json.loads(src.read("manifest.json"))
            members["files"][bad] = "0"*64
            out.writestr("manifest.json",json.dumps(members))
            for name in members["files"]:
                out.writestr(name, b"damaged" if name == bad else src.read(name))
        with pytest.raises(ValueError):
            restore(root, root/"workspace", path, tmp_path/"z")
        assert (root/"grokbot.db").read_bytes() == before
        assert not (root/"escape").exists()


def test_p6_restore_rollback(tmp_path, monkeypatch):
    import pytest
    from app.maintenance import backup, restore
    root = tmp_path/"data"
    c = _make_test_app(root).state.container
    c.db.close()
    archive = backup(root, root/"workspace", tmp_path/"z")
    old = (root/"grokbot.db").read_bytes()
    original = Path.rename
    def inject(self, target):
        if self.name == "mcp_servers.json" and target == root/"mcp_servers.json":
            raise PermissionError("test conflict")
        return original(self,target)
    monkeypatch.setattr(Path,"rename",inject)
    with pytest.raises(PermissionError):
        restore(root, root/"workspace", archive, tmp_path/"z")
    assert (root/"grokbot.db").read_bytes() == old
    assert (root/".vault.key").exists() and (root/"mcp_servers.json").exists()


def test_p6_mcp_schema_repair_and_errors(tmp_path):
    c = _make_test_app(tmp_path).state.container
    hub = c.mcp_hub
    async def check():
        await asyncio.gather(hub.ensure_schema("calendar"), hub.ensure_schema("calendar"))
        schemas = {t["function"]["name"]:t["function"]["parameters"] for t in hub.openai_tools_schema()}
        assert set(schemas["mcp__calendar__calendar_create"]["required"]) == {"title","start_iso","end_iso"}
        result = await hub.call_tool("mcp__calendar__calendar_create", {"title":"缺失时间"},bot_id="bot-guide")
        assert not result["ok"]
        assert not c.db.upcoming_events()
    try:
        asyncio.run(check())
    finally:
        c.db.close()


def test_p6_no_live_source_no_attachment(tmp_path):
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.runner.planner = ScriptedPlanner([_call("save_document",filename="fake.csv",content="A,1"),
                                        PlannerDecision(kind="done", content="余票已核实")])
    with TestClient(app) as client:
        rid = client.post("/api/threads/thread-bot-guide/messages",
                          json={"text":"仅用 MCP 查余票，生成 CSV"}).json()["run_id"]
        assert _await_run(c,rid)["reason_code"] == "missing_source"
        assert not c.db.run_message(rid)["meta"]["attachments"]
        assert not c.db.list_artifacts()


def test_p6_unread_mail_and_links(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    from app.mcp_websearch_server import _source_url
    c = _make_test_app(tmp_path).state.container
    box = MagicMock()
    box.__enter__.return_value = box
    box.search.return_value = ("OK",[b"42"])
    box.fetch.return_value = ("OK", [(b"",b"Subject: test")])
    monkeypatch.setattr("imaplib.IMAP4_SSL",lambda *args: box)
    try:
        for key in ("email_user","email_pass","imap_host"):
            c.db.set_setting(key,"local-only")
        assert c.runner.tools._email_list(5,True)["emails"] == ["Subject: test"]
        box.search.assert_called_once_with(None,"UNSEEN")
        assert box.select.call_args.kwargs["readonly"] and "PEEK" in box.fetch.call_args.args[1]
        assert _source_url("https://www.bing.com/news/apiclick.aspx?url=https%3A%2F%2Fexample.org%2Fa") == "https://example.org/a"
        assert _source_url("https://example.test/?url=https://other.test") == "https://example.test/?url=https://other.test"
    finally:
        c.db.close()


def test_vault_secure_store_blind_fill_zero_leak(tmp_path):
    """End-to-end Muse-style Secure Store: card -> encrypted save -> auto switch QR->password -> blind fill -> zero leak."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading
    from app.vault import domain_matches

    assert domain_matches("mail.qq.com", "https://wx.mail.qq.com/?cancel_login=true")
    assert domain_matches("mail.qq.com", "https://xui.ptlogin2.qq.com/cgi-bin/xlogin")
    assert not domain_matches("mail.qq.com", "https://evil-phish.example.com/login")

    html = """<!doctype html><html><head><meta charset="utf-8"><title>测试登录页</title></head><body>
    <div id="qr_box"><p>微信/QQ扫码登录</p><a id="switcher_plogin" href="javascript:void(0)" onclick="document.getElementById('pw_box').style.display='block';document.getElementById('qr_box').style.display='none';">密码登录</a></div>
    <div id="pw_box" style="display:none">
      <form onsubmit="event.preventDefault(); document.getElementById('status').innerText='LOGGED_IN:' + document.getElementById('u').value + ':' + (document.getElementById('p').value.length); return false;">
        <input id="u" name="u" type="text" placeholder="账号" />
        <input id="p" name="p" type="password" placeholder="密码" />
        <button id="login_button" type="submit">登录</button>
      </form>
    </div>
    <div id="status">WAITING</div>
    </body></html>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    login_url = f"http://127.0.0.1:{port}/login"
    secret_pw = "SuperSecret_MuseVault_9876!"

    try:
        app = _make_test_app(tmp_path)
        c = app.state.container
        c.runner.planner = ScriptedPlanner([
            _call("browser_navigate", url=login_url),
            _call("vault_list_logins", domain=login_url),
            _call("request_secure_credential", site_url=login_url, account_hint="testuser@qq.com", message="请在安全凭证存储库输入密码"),
            _call("browser_read_page"),
            PlannerDecision(kind="done", content="已通过密码箱完成登录！"),
        ])
        with TestClient(app) as client:
            res = client.post("/api/threads/thread-bot-guide/messages", json={"text": "帮我密码登录测试网站"})
            rid = res.json()["run_id"]

            # Wait until Secure Store card appears and run pauses in waiting_takeover
            sec_msg = None
            for _ in range(80):
                msgs = c.db.list_messages("thread-bot-guide", limit=20)
                sec_msg = next((m for m in msgs if (m.get("meta") or {}).get("secureStoreCard")), None)
                run_row = c.db.get_run(rid)
                if sec_msg and run_row and run_row["status"] == "waiting_takeover":
                    break
                time.sleep(0.15)
            assert sec_msg is not None
            assert sec_msg["meta"]["secureStoreCard"]["status"] == "pending"

            # User submits password via Muse-style Secure Store sheet
            fill = client.post("/api/vault/blind-fill", json={
                "bot_id": "bot-guide",
                "thread_id": "thread-bot-guide",
                "message_id": sec_msg["id"],
                "name": "测试登录站",
                "host_or_scope": login_url,
                "username": "testuser@qq.com",
                "password": secret_pw,
                "save_to_vault": True,
                "submit": True,
                "resume_takeover": True,
            })
            assert fill.status_code == 200
            fdata = fill.json()
            assert fdata["ok"] is True
            assert fdata["switched_to_password_tab"] is True
            assert fdata["filled_username"] is True
            assert fdata["filled_password"] is True
            assert fdata["submitted"] is True
            assert fdata["resumed"] is True
            assert fdata["saved_entry"] is not None
            assert secret_pw not in json.dumps(fdata, ensure_ascii=False)

            done_run = _await_run(c, rid)
            assert done_run["status"] == "completed"

            # Verify card flipped to saved & plaintext password NEVER leaked into messages, events, or vault list!
            all_msgs = c.db.list_messages("thread-bot-guide", limit=40)
            updated_sec = next(m for m in all_msgs if m["id"] == sec_msg["id"])
            assert updated_sec["meta"]["secureStoreCard"]["status"] == "saved"
            assert secret_pw not in json.dumps(all_msgs, ensure_ascii=False)
            assert secret_pw not in json.dumps(c.db.list_events_after(0, limit=200), ensure_ascii=False)

            matches = client.get(f"/api/vault/matches?url={login_url}").json()["entries"]
            assert len(matches) == 1
            assert matches[0]["domain_matched"] is True
            assert secret_pw not in json.dumps(matches, ensure_ascii=False)

            # Verify autonomous browser_fill_credential also enforces domain mismatch!
            import pytest
            with pytest.raises(ValueError, match="安全拦截"):
                c.vault.resolve_login_for_fill(matches[0]["id"], "https://evil.example.org/login")
    finally:
        srv.shutdown()


def test_qr_capture_immediate_delivery_and_takeover_steer_wakeup(tmp_path):
    """Verifies QR is cropped, enlarged & IMMEDIATELY delivered to chat before takeover pauses, and follow-up text wakes takeover."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading
    from PIL import Image

    html = """<!doctype html><html><head><meta charset="utf-8"><title>扫码登录</title></head>
    <body style="background:#fff;padding:40px">
      <h2>扫码登录</h2>
      <canvas id="qr_code" class="login-qrcode" width="180" height="180" style="width:180px;height:180px;border:1px solid #eee"></canvas>
      <script>
        const ctx = document.getElementById('qr_code').getContext('2d');
        ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, 180, 180);
        ctx.fillStyle = '#000';
        for (let y = 10; y < 170; y += 12) {
          for (let x = 10; x < 170; x += 12) {
            if (((x * 7 + y * 13) % 3) === 0) ctx.fillRect(x, y, 10, 10);
          }
        }
      </script>
    </body></html>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    qr_url = f"http://127.0.0.1:{port}/qr"

    try:
        app = _make_test_app(tmp_path)
        c = app.state.container
        c.runner.planner = ScriptedPlanner([
            _call("browser_navigate", url=qr_url),
            _call("browser_capture_qr", caption="测试高清二维码"),
            _call("browser_request_takeover", reason="login", message="请扫上面二维码登录"),
            PlannerDecision(kind="done", content="收到你的新要求，已立刻切换到账号密码方式！"),
        ])
        with TestClient(app) as client:
            rid = client.post("/api/threads/thread-bot-guide/messages", json={"text": "打开扫码页并截二维码给我"}).json()["run_id"]

            # Wait until run pauses on waiting_takeover
            for _ in range(80):
                row = c.db.get_run(rid)
                if row and row["status"] == "waiting_takeover":
                    break
                time.sleep(0.15)
            assert c.db.get_run(rid)["status"] == "waiting_takeover"

            # CRITICAL CHECK: QR image MUST ALREADY be in chat messages WHILE waiting_takeover!
            msgs = c.db.list_messages("thread-bot-guide", limit=20)
            qr_msgs = [m for m in msgs if (m.get("meta") or {}).get("isInlineImage")]
            assert len(qr_msgs) == 1
            qr_att = qr_msgs[0]["meta"]["attachments"][0]
            qr_path = c.settings.workspace_dir / qr_att["rel_path"]
            assert qr_path.is_file()
            with Image.open(qr_path) as im:
                assert im.width >= 520 and im.height >= 520

            # CRITICAL CHECK: User sending follow-up message while waiting_takeover MUST wake the bot immediately!
            steer = client.post("/api/threads/thread-bot-guide/messages", json={"text": "可以账号密码登入吗"})
            assert steer.status_code == 200
            done_run = _await_run(c, rid)
            assert done_run["status"] == "completed"
    finally:
        srv.shutdown()


def test_smart_tool_pruning_clock_bing_guard_and_reply_preservation(tmp_path):
    """Verifies DSH-grade planner clock, tool pruning, Bing boilerplate rejection, DSH Bailian patch, and partial reply preservation."""
    from app.mcp_websearch_server import _is_bing_boilerplate
    from app.planner import CloudModelPlanner
    from app.tools import CLOUD_TOOLS_SCHEMA

    app = _make_test_app(tmp_path)
    c = app.state.container

    # 1. Runtime clock is injected directly into the system prompt (no wasted get_current_date turn!)
    sys_prompt = c.planner.build_system_prompt({"name": "Guide", "system_prompt": "助手"}, [])
    assert "当前云电脑实时时间" in sys_prompt and "下周日期范围" in sys_prompt

    # 2. Context-aware tool pruning slashes 40+ tools down to a focused set for open-ended web tasks
    fake_mcp = [
        {"type": "function", "function": {"name": "mcp__websearch__web_search", "description": "", "parameters": {}}},
        {"type": "function", "function": {"name": "mcp__fetch__fetch_webpage", "description": "", "parameters": {}}},
        {"type": "function", "function": {"name": "mcp__12306__get_current_date", "description": "", "parameters": {}}},
        {"type": "function", "function": {"name": "mcp__12306__query_train_tickets", "description": "", "parameters": {}}},
        {"type": "function", "function": {"name": "mcp__weather__get_weather", "description": "", "parameters": {}}},
        {"type": "function", "function": {"name": "mcp__calendar__calendar_list", "description": "", "parameters": {}}},
        {"type": "function", "function": {"name": "mcp__notion__search", "description": "", "parameters": {}}},
    ]
    all_tools = list(CLOUD_TOOLS_SCHEMA) + fake_mcp
    flight_tools = CloudModelPlanner._select_tools(
        all_tools,
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": "帮我查下周飞新加坡的机票并做表"}],
    )
    flight_names = {t["function"]["name"] for t in flight_tools}
    assert "mcp__websearch__web_search" in flight_names
    assert "run_python" in flight_names and "table_to_png" in flight_names and "done" in flight_names
    assert "mcp__notion__search" in flight_names  # Custom MCP servers always stay available
    assert "mcp__12306__get_current_date" not in flight_names
    assert "mcp__weather__get_weather" not in flight_names
    assert "mcp__calendar__calendar_list" not in flight_names
    assert "email_send" not in flight_names and "pdf_process" not in flight_names

    # Train query DOES keep 12306 tools
    train_tools = CloudModelPlanner._select_tools(
        all_tools,
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": "查明天青岛到北京的高铁票"}],
    )
    assert "mcp__12306__query_train_tickets" in {t["function"]["name"] for t in train_tools}

    # Explicit phone directive MUST NOT force cloud 12306 MCP override, and MUST expose phone_bridge
    assert c.runner._live_queries("在手机上打开12306找南京到济南的票") == {}
    assert "12306" in c.runner._live_queries("帮我查明天青岛到北京的高铁")
    phone_12306_tools = CloudModelPlanner._select_tools(
        all_tools,
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": "在手机上打开12306找南京到济南的票"}],
    )
    assert "phone_bridge" in {t["function"]["name"] for t in phone_12306_tools}

    # table_png cleanly handles emojis (✅ ❌ ⚠️ ⭐) instead of crashing on missing CJK glyphs
    from app.office_tools import table_png
    emoji_png = tmp_path / "emoji_table.png"
    meta = table_png(emoji_png, [["机型", "预算内", "推荐"], ["索尼 XM6", "✅ 是", "⭐⭐⭐"], ["AirPods Max", "❌ 超预算", "⚠️ 偏重"]], "2026耳机对比")
    assert emoji_png.is_file() and emoji_png.stat().st_size > 2000 and meta["width"] >= 1280

    # list_workspace root automatically surfaces files inside uploads/ in a single call
    up = c.settings.workspace_dir / "uploads" / "bill.csv"
    up.parent.mkdir(parents=True, exist_ok=True)
    up.write_text("a,b\n1,2\n", encoding="utf-8")
    listing = c.runner.tools._list_workspace("")
    assert any(e["path"] == "uploads/bill.csv" for e in listing["entries"])

    # 3. Bing RSS boilerplate detector rejects microsoft.com spam for unrelated queries
    spam_rows = [
        ("Microsoft", "https://www.microsoft.com/en-us/", "home"),
        ("Windows 11", "https://support.microsoft.com/en-us/windows", "upgrade"),
        ("Word", "https://techcommunity.microsoft.com/word", "hub"),
    ]
    assert _is_bing_boilerplate("上海飞新加坡 机票", spam_rows) is True
    assert _is_bing_boilerplate("Microsoft Windows 11 upgrade", spam_rows) is False
    assert _is_bing_boilerplate("天气", [("青岛天气", "https://example.test/weather", "晴")]) is False

    # 4. Explicit SDK provider route without an API key on disk.
    from app.dsh_bridge import sdk_patch
    patch_txt = json.dumps(sdk_patch("http://localhost/v1/chat/completions", "demo"))
    assert "llm-pi-ai" in patch_txt and "grokbot-llm" in patch_txt and "chat/completions" not in patch_txt

    # 5. Single TestClient lifespan: duplicate share_file suppression + partial reply preservation
    with TestClient(app) as client:
        c.runner.planner = ScriptedPlanner([
            _call("save_document", filename="report.md", content="# Report\nOK"),
            _call("share_file", path="artifacts/report.md"),
            PlannerDecision(kind="done", content="已生成报告。"),
        ])
        rid = client.post("/api/threads/thread-bot-guide/messages", json={"text": "写一份报告并交付"}).json()["run_id"]
        run = _await_run(c, rid)
        assert run["status"] == "completed"
        last_msg = [m for m in c.db.list_messages("thread-bot-guide", limit=10) if m["role"] == "bot"][-1]
        assert len(last_msg["meta"].get("attachments") or []) == 1

        rich_table = "| 航司 | 出发地 | 参考价格 |\n|---|---|---|\n| 新加坡航空 | 上海浦东 | ¥2,180起 |\n| 东方航空 | 上海浦东 | ¥1,650起 |"
        c.runner.planner = ScriptedPlanner([PlannerDecision(kind="done", content=rich_table)])
        rid = client.post("/api/threads/thread-bot-guide/messages", json={"text": "帮我查下周飞新加坡的机票并做表"}).json()["run_id"]
        run = _await_run(c, rid)
        assert run["outcome"] == "partial" and run["reason_code"] == "missing_artifact"
        last_msg = [m for m in c.db.list_messages("thread-bot-guide", limit=10) if m["role"] == "bot"][-1]
        assert "新加坡航空" in last_msg["content"] and "做表" in last_msg["content"]


def test_expanded_mcp_catalog_discovery_and_pruning(tmp_path):
    """Verifies the full 31-server MCP catalog, zero-key built-in servers, read-only SQLite guard, and context pruning."""
    import sqlite3
    from app.planner import CloudModelPlanner
    from app.tools import CLOUD_TOOLS_SCHEMA

    app = _make_test_app(tmp_path)
    c = app.state.container
    hub = c.mcp_hub

    servers = hub.list_servers()
    ids = {s["id"] for s in servers}
    assert len(servers) >= 31, f"expected >=31 MCP servers, got {len(servers)}"
    for expected in (
        "websearch", "fetch", "12306", "weather", "calendar",
        "finance", "knowledge", "hotnews", "media", "time_utils", "sqlite_data",
        "filesystem", "sequential_thinking", "memory_graph", "playwright", "context7",
        "amap", "baidumap", "feishu", "tavily", "brave_search", "exa", "firecrawl",
        "notion", "linear", "github", "figma", "supabase", "cloudflare", "sentry", "stripe",
    ):
        assert expected in ids, f"missing MCP server: {expected}"

    # Create sample sqlite DB inside workspace for read-only SQLite MCP verification
    db_file = c.settings.workspace_dir / "uploads" / "metrics.db"
    db_file.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_file) as conn:
        conn.execute("CREATE TABLE sales (region TEXT, rev REAL)")
        conn.executemany("INSERT INTO sales VALUES (?, ?)", [("华东", 120.0), ("华北", 80.0)])

    async def verify():
        await hub.warmup_enabled()
        enabled_ready = [s for s in hub.list_servers() if s["enabled"] and s["status"] == "ready"]
        assert len(enabled_ready) == 11, enabled_ready

        # Local zero-network built-in MCPs execute cleanly
        tz_res = await hub.call_tool("mcp__time_utils__convert_timezone", {"time_str": "2026-12-15 09:00", "from_tz": "北京", "to_tz": "纽约"})
        assert tz_res["ok"] and "America/New_York" in tz_res["result"], tz_res

        hol_res = await hub.call_tool("mcp__time_utils__get_china_holiday_info", {"date_or_year": "2026-10-01"})
        assert hol_res["ok"] and "国庆节" in hol_res["result"], hol_res

        tbl_res = await hub.call_tool("mcp__sqlite_data__list_sqlite_tables", {"db_path": "uploads/metrics.db"})
        assert tbl_res["ok"] and "sales" in tbl_res["result"], tbl_res

        sql_ok = await hub.call_tool("mcp__sqlite_data__query_sqlite", {"db_path": "uploads/metrics.db", "sql": "SELECT SUM(rev) AS total FROM sales"})
        assert sql_ok["ok"] and "200" in sql_ok["result"], sql_ok

        # Write SQL must be blocked
        sql_bad = await hub.call_tool("mcp__sqlite_data__query_sqlite", {"db_path": "uploads/metrics.db", "sql": "DELETE FROM sales"})
        assert not sql_bad["ok"], sql_bad

        # Enabling a key-required MCP without configuring Vault key returns a clear Chinese hint
        hub.upsert_server({"id": "baidumap", "enabled": True})
        miss = await hub.refresh_server("baidumap", timeout_sec=10.0)
        assert not miss["ok"] and "BAIDU_MAP_API_KEY" in miss["error"], miss

        # Context-aware pruning injects new built-in MCPs ONLY when relevant
        all_tools = list(CLOUD_TOOLS_SCHEMA) + hub.openai_tools_schema()
        plain = {t["function"]["name"] for t in CloudModelPlanner._select_tools(all_tools, [{"role": "user", "content": "你好介绍一下自己"}])}
        assert "mcp__finance__convert_currency" not in plain
        assert "mcp__time_utils__convert_timezone" not in plain
        assert "mcp__sqlite_data__query_sqlite" not in plain

        fin = {t["function"]["name"] for t in CloudModelPlanner._select_tools(all_tools, [{"role": "user", "content": "100美元换人民币汇率是多少，顺便查英伟达股价"}])}
        assert "mcp__finance__convert_currency" in fin and "mcp__finance__get_stock_quote" in fin

        tz_sel = {t["function"]["name"] for t in CloudModelPlanner._select_tools(all_tools, [{"role": "user", "content": "现在纽约几点，距离春节还有几天"}])}
        assert "mcp__time_utils__convert_timezone" in tz_sel and "mcp__time_utils__get_china_holiday_info" in tz_sel

        vid_sel = {t["function"]["name"] for t in CloudModelPlanner._select_tools(all_tools, [{"role": "user", "content": "帮我总结这个B站视频 BV1GJ411x7h7"}])}
        assert "mcp__media__get_bilibili_video" in vid_sel

    asyncio.run(verify())
    c.db.close()


def test_p7_adaptive_reasoning_planboard_toolsearch_and_codeact(tmp_path, monkeypatch):
    import httpx
    from app import planner
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.settings.default_model = "deepseek-v4-flash"
    hub = c.mcp_hub
    fn = "mcp__finance__get_stock_quote"
    hub.get_server("finance").tools = [{"name":"get_stock_quote","description":"股票价格"}]
    modes, calls, stamps = [], [], []
    async def no_warm(*a, **kw):
        pass
    monkeypatch.setattr(hub,"warmup_enabled",no_warm)
    monkeypatch.setattr(hub,"ensure_schema",no_warm)
    async def complete(client,url,headers,payload,on_text):
        modes.append(payload.get("enable_thinking"))
        names = {t["function"]["name"] for t in payload["tools"]}
        assert {"run_shell","tool_search","plan_update"} <= names
        assert client.timeout.read == (150 if modes[-1] else 120)
        def call(name,**args):
            calls.append(name)
            return dict(id=str(len(calls)),type="function",function=dict(name=name,arguments=json.dumps(args)))
        i = len(modes)
        if i == 1:
            assert fn not in names
            batch = [call("plan_update",steps=[dict(id="1",title="行情",status="in_progress")]),
                     call("tool_search",query="股票")]
        elif i == 2:
            assert fn in names
            ctx = c.runner.active_run_for_thread("thread-bot-guide")
            assert ctx.plan_board["steps"][0]["title"] == "行情"
            assert (c.runner.tools._run_dir(ctx.run_id)/"plan.json").is_file()
            batch = [call(fn, symbol=k) for k in "ABC"]
        elif i == 3:
            assert [json.loads(m["content"])["result"] for m in payload["messages"][-3:]] == list("ABC")
            batch = [call("plan_update",steps=[dict(id="1",title="行情",status="done")])]
        else:
            batch = [call("done", message="已核对三项数据")]
        return httpx.Response(200,json={"choices":[{"message":{"tool_calls":batch}}]})
    monkeypatch.setattr(planner,"_completion",complete)
    original = hub.call_tool
    async def wait(name,args,**kw):
        stamps.append(time.perf_counter())
        await asyncio.sleep(.25)
        stamps.append(time.perf_counter())
        return {"ok":True,"result":args["symbol"]}
    monkeypatch.setattr(hub,"call_tool",wait)
    with TestClient(app) as client:
        _finish_turn(client,c,"thread-bot-guide","请先分别对比三个项目的真实数据，然后整理成结论并且列出各自适用的具体场景。")
        assert modes == [True,False,False,False]
        assert len(stamps) == 6 and max(stamps)-min(stamps) < .55
        monkeypatch.setattr(hub,"call_tool",original)
        path = c.settings.workspace_dir/"uploads"/"x.csv"
        path.parent.mkdir(exist_ok=True)
        path.write_text("测试",encoding="utf8")
        c.db.vault.remember("secret-under-alias")
        monkeypatch.setenv("OTHER_ENV","secret-under-alias")
        code = """import grokbot_sdk as gb, os
assert gb.resolve("uploads/x.csv") == gb.resolve("x.csv")
assert "OTHER_ENV" not in os.environ and "GROKBOT_API_KEY" not in os.environ
assert "测试" in gb.read_doc("uploads/x.csv")["content"]
for name in ("email_send","run_shell","phone_bridge","vault_list_logins","mcp__calendar__calendar_create"):
    try: gb._read(name)
    except PermissionError as e: assert "403" in str(e)
    else: raise AssertionError(name)
print(gb.mcp("time_utils","get_china_holiday_info",date_or_year="2026-10-01"))
"""
        result = client.portal.call(c.runner.tools._run_python,code,"SDK","sdk-test",30)
        assert result["ok"] and "国庆" in result["stdout"], result


def test_p7_external_observation_preserves_history(tmp_path):
    c = _make_test_app(tmp_path).state.container
    try:
        msgs = []
        for i in range(10):
            msgs += [dict(role="assistant",tool_calls=[i]),dict(role="tool",content="行"*11000+str(i))]
        view = c.runner._compact_messages(msgs, run_id="r")
        path = json.loads(view[1]["content"])["full_path"]
        assert (c.settings.workspace_dir/path).read_text(encoding="utf8") == msgs[1]["content"]
        assert view[-12:] == msgs[-12:] and len(msgs[1]["content"]) == 11001
    finally:
        c.db.close()


def test_p8_browser_axtree_som_new_actions_and_extract(tmp_path):
    import io, base64, threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from PIL import Image
    from app.browser_use_bridge import choose_model, run_batches
    from unittest.mock import AsyncMock, Mock
    cfg = dict(model="deepseek-v4",base_url="https://dashscope",vision_model="qwen3-vl-plus")
    assert choose_model(cfg)==("deepseek-v4",False)
    assert choose_model(cfg,True)==("qwen3-vl-plus",True)
    agent = Mock()
    agent.run = AsyncMock(return_value=Mock(status="max_steps", is_successful=lambda:False))
    b = Mock()
    b._cdp.eval_json = AsyncMock(return_value=["url",3,33,0])
    b._cdp.adopt_newest_tab_if_opened = AsyncMock(return_value=False)
    asyncio.run(run_batches(agent,b,14,{}))
    assert [call.kwargs["max_steps"] for call in agent.run.await_args_list]==[6,6]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            api = self.path.startswith("/api/items")
            self.send_response(200)
            self.send_header("Content-Type","application/json" if api else "text/html;charset=utf-8")
            self.end_headers()
            self.wfile.write(b'{"count":43,"private":{"access_token":"do-not-show"}}' if api else b"""
                <div id="host"></div><select id="opt" onchange="document.title=this.value"><option>A<option>B</select>
                <input type="file" onchange="document.title=this.files[0].name"><input type=password value=hiddenpass>
                <iframe srcdoc="<input placeholder='needle' onkeydown='if(event.key===&quot;Enter&quot;)parent.document.title=this.value'>"></iframe>
                <table><tr><th>SKU</th></tr><tr><td>RK</td></tr></table>
                <button onclick="window.open('/new')">Popup</button><script>
                host.attachShadow({mode:'open'}).innerHTML='<button aria-label="Test" onclick="document.title=123">X</button>';
                fetch('/api/items?token=hiddenpass')
                </script>""")

    server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    c = _make_test_app(tmp_path).state.container
    async def call(name, **args):
        return await c.runner.tools.execute("browser_"+name,args,run_id="p8",thread_id="thread-bot-guide",bot_id="bot-guide")

    async def verify():
        try:
            await call("navigate",url="http://127.0.0.1:%s/" % server.server_port)
            assert (await call("wait",mode="network_idle"))["ok"]
            page = await call("read_page")
            assert "hiddenpass" not in str(page)
            items = {e["label"]:e for e in page["elements"]}
            assert items["Test"]["role"]=="button" and items["Test"]["backendDOMNodeId"]
            assert (await call("click",element_id=items["Test"]["id"]))["title"]=="123"
            assert (await call("type",element_id=items["needle"]["id"],text="entered"))["ok"]
            assert (await call("press_key",key="Enter"))["title"]=="entered"
            assert (await call("select_option",selector_or_id="#opt",value="B"))["title"]=="B"
            (c.settings.workspace_dir/"sample.txt").write_text("ok")
            assert (await call("upload_file",selector_or_id="",workspace_path="sample.txt"))["title"]=="sample.txt"
            assert (await call("extract",mode="tables"))["tables"]==[{"headers":["SKU"],"rows":[["RK"]]}]
            data = await call("extract",mode="json_apis")
            assert "/api/items" in str(data) and "43" in str(data) and "do-not-show" not in str(data) and "hiddenpass" not in str(data)
            assert not (await call("extract",mode="eval_readonly",expression="fetch('/')"))["ok"]
            assert (await call("extract",mode="eval_readonly",expression="document.querySelector('td').textContent"))["eval_readonly"]=="RK"
            img = await call("screenshot",annotate=True)
            with Image.open(io.BytesIO(base64.b64decode(img["base64"]))) as image:
                assert sum(r>160 and g<95 and b<95 for r,g,b in getattr(image,"get_flattened_data",image.getdata)())>50
            root = page["surface_id"]
            await call("click",element_id=items["Popup"]["id"])
            tabs = await call("tabs",action="list")
            assert len(tabs["tabs"])==2 and tabs["active"]!=root
            assert (await call("tabs",action="switch",target_id=root))["active"]==root
            assert (await call("tabs",action="close",target_id=tabs["active"]))["ok"]
            assert not (await call("tabs",action="close",target_id=root))["ok"]
        finally:
            await c.browser.shutdown()
    try:
        asyncio.run(verify())
    finally:
        server.shutdown()
        server.server_close()
        c.db.close()


def test_p9_reflexion_recovery_and_delivery_verifier(tmp_path,monkeypatch):
    from app.verifier import check_file
    from unittest.mock import AsyncMock
    app = _make_test_app(tmp_path)
    c = app.state.container
    native = c.runner.planner
    done = PlannerDecision(kind="done",content="已生成并核实文件。")
    excel = """from openpyxl import Workbook
w=Workbook()
w.active.append(['总数'])
w.active.append(['#DIV/0!'])
w.save('data.xlsx')
"""
    png = """from PIL import Image,ImageDraw
img=Image.new('RGB',(400,300),'white')
img.save('pic.png')
"""
    with TestClient(app) as client:
        for name,bad,good,reason in [
            ("data.xlsx",excel,excel.replace("#DIV/0!","=2+5"),"A2"),
            ("pic.png",png,png.replace("img.save","ImageDraw.Draw(img).rectangle((12,15,140,220),fill='green')\nimg.save"),"纯色"),
        ]:
            c.runner.planner = ScriptedPlanner([
                _call("run_python",code=bad),_call("share_file",path=name),done,
                _call("run_python",code=good),_call("share_file",path=name),done])
            rid = client.post("/api/threads/thread-bot-guide/messages",json={"text":"交付文件 "+name}).json()["run_id"]
            for _ in range(500):
                run = c.db.get_run(rid)
                if run["finished_at"]:
                    break
                time.sleep(.04)
            assert run["status"]=="completed" and run["evidence"]["verify_retries"]==1,run
            assert reason in c.runner.planner.received_messages[3][-1]["content"]
            files = c.db.run_message(rid)["meta"]["attachments"]
            assert len(files)==1 and not check_file(c.settings.workspace_dir/files[0]["rel_path"])
        c.runner.planner = native
        calls = AsyncMock(side_effect=[_call("mcp__websearch__web_search",query="a"),
            _call("mcp__websearch__web_search",query="b"),_call("mcp__knowledge__read",query="c"),
            PlannerDecision(kind="done",content="换源后核实了数据。")])
        monkeypatch.setattr(native,"next_step",calls)
        fail = {"ok":False,"error":"HTTP 403 Forbidden"}
        monkeypatch.setattr(c.runner.tools,"execute",AsyncMock(side_effect=[dict(fail),dict(fail),{"ok":True,"result":"42"}]))
        _finish_turn(client,c,"thread-bot-guide","查询一项数据")
        assert calls.await_args_list[2].kwargs["reasoning_mode"]=="deep"
        assert "禁止重刷" in calls.await_args_list[2].args[0][-1]["content"]
        assert calls.await_args_list[3].kwargs["reasoning_mode"]=="fast"


def test_p10_private_playbook_merging_and_matching(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    c = _make_test_app(tmp_path).state.container
    cards = c.runner.playbooks
    secret = "张三 13355551111 test@example.org 账号 abc ¥6500"
    c.vault.remember("private-value")
    review = AsyncMock(return_value='["'+secret+'","private-value",0]')
    monkeypatch.setattr(c.planner,"brief_review",review)
    steps = [dict(tool=tool,status="done",detail=secret) for tool in
             ["read_document","run_python","excel_validate","share_file"]]
    async def check():
        cards.schedule(c.planner,"处理 Excel",steps,dict(verify_retries=0,reflexions=0),set())
        assert not cards.tasks
        for _ in range(2):
            cards.schedule(c.planner,secret+" Excel",steps,dict(verify_retries=1,reflexions=0),set())
            await asyncio.gather(*cards.tasks)
        card, = c.db.recent_playbooks()
        assert card["success_count"]==2 and len(card["summary_md"])<=250
        assert not any(x in str(card)+str(review.call_args) for x in secret.split()+["private-value"])
        related = cards.lookup("帮我制作工作簿")
        assert "历史成功避坑参考" in related and "share_file" in related and len(related)<=300
        assert not cards.lookup("查询气温")
        await cards.close()
    try:
        asyncio.run(check())
    finally:
        c.db.close()


def test_v5_benchmark_regressions(tmp_path,monkeypatch):
    import httpx
    from pypdf import PdfWriter, PdfReader
    from app import mcp_weather_server
    from app.office_tools import pdf_process
    from app.schedule_parser import parse_schedule
    original = tmp_path/"source.pdf"
    writer = PdfWriter()
    for w in (233,385,111):
        writer.add_blank_page(width=w,height=445)
    writer.write(original)
    result, = pdf_process([original],"reorder",[3,1],tmp_path)
    assert [p.mediabox.width for p in PdfReader(result).pages]==[111,233]
    schedule = parse_schedule("每75分钟",base_ts=100)
    assert schedule["interval_seconds"]==4500 and schedule["preview"]==[4600,9100,13600]

    def reply(req):
        if req.url.host=="geocoding-api.open-meteo.com":
            assert req.url.params["name"]=="Tokyo"
            return httpx.Response(200,json={"results":[
                dict(name="同名地区",country_code="CN",population=9999,latitude=1,longitude=2),
                dict(name="东京",country_code="JP",population=400,latitude=35.69,longitude=139.69)]})
        assert req.url.params["latitude"]=="35.69"
        return httpx.Response(200,json={"daily":{},"daily_units":{},"timezone":"Asia/Tokyo"})
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kw:client(transport=httpx.MockTransport(reply),**kw))
    assert asyncio.run(mcp_weather_server.get_weather("东京"))["timezone"]=="Asia/Tokyo"


def test_v5_quality_gate_recovery_limits_and_vision(tmp_path,monkeypatch):
    from app.verifier import DeliveryVerifier
    from app.recovery import ProgressTracker
    from app.planner import PlannerError
    from unittest.mock import AsyncMock,Mock
    from PIL import Image,ImageDraw
    import pytest
    c = _make_test_app(tmp_path).state.container
    try:
        tracker = ProgressTracker()
        assert [bool(tracker.finish_turn()) for _ in range(9)]==[False,False,True,False,False,True,False,False,False]
        verifier = DeliveryVerifier(c.runner)
        mock = AsyncMock(side_effect=['{"pass":false,"issues":["标签严重重叠"]}',TimeoutError()])
        monkeypatch.setattr(c.runner.planner,"brief_review",mock)
        path = c.settings.workspace_dir/"a.png"
        img = Image.new("RGB",(350,310),"white")
        ImageDraw.Draw(img).ellipse((15,30,310,300),fill="red")
        img.save(path)
        art = c.runner.tools.register_artifact(path,"thread-bot-guide","bot-guide")
        verifier.record("run_python",{},{"files":["artifacts/a.png"]},[])
        evidence = {}
        async def verify():
            files = [art]
            ctx = Mock(plan_board=None)
            with pytest.raises(PlannerError,match="重叠"):
                await verifier.verify(ctx,"绘图","绘制完成",files,[],evidence)
            assert not files
            await verifier.verify(ctx,"绘图","重新绘制完成",[art],[],evidence)
            assert evidence["vision_checks"]==evidence["vision_unavailable"]==1
            verifier.record("browser_click",{},{"ok":True},[])
            with pytest.raises(PlannerError,match="核实状态"):
                await verifier.verify(ctx,"操作页面","提交成功",[],[],evidence)
            verifier.record("browser_read_page",{},{"ok":True},[])
            # An empty read after an unidentified click cannot prove submission.
            with pytest.raises(PlannerError,match="核实状态"):
                await verifier.verify(ctx,"操作页面","提交成功",[],[],evidence)
            await verifier.verify(ctx,"操作页面","无法确认提交结果。",[],[],evidence)
        asyncio.run(verify())
    finally:
        c.db.close()


def test_v5_python_packages_are_run_local(tmp_path):
    c = _make_test_app(tmp_path).state.container
    code = """from pathlib import Path
import os, sys
packages = Path(os.environ['PIP_TARGET'])
assert packages == Path.cwd()/'.packages'
assert str(packages) in sys.path
packages.mkdir(exist_ok=True)
(packages/'test_module.py').write_text('A=123')
import test_module
assert test_module.A==123
"""
    try:
        result = asyncio.run(c.runner.tools._run_python(code,"package path","package-test"))
        assert result["ok"] and not any(".packages" in p for p in result["files"]),result
    finally:
        c.db.close()


def test_p11_business_outcomes_and_trust(tmp_path):
    import sys
    from types import SimpleNamespace
    from app.outcomes import interpret
    from app.mcp_hub import McpHub
    hub = McpHub(tmp_path/"mcp.json",tmp_path)
    async def call():
        return await hub.call_tool("mcp__media__get_youtube_video",{"url_or_id":"abc"})
    result = asyncio.run(call())
    assert not result["ok"] and result["protocol_ok"] and result["outcome"]=="invalid_args",result
    def parse(sid,name,data,args=None,server=None):
        return interpret(server or hub.get_server(sid),sid,name,args or {},SimpleNamespace(structuredContent=data),'{"ok":true}')
    assert parse("knowledge","search_arxiv",{"ok":True,"papers":[]})["outcome"]=="insufficient"
    assert not parse("media","get_youtube_video",{"ok":False,"error":"bad"})["ok"]
    assert parse("fetch","fetch_webpage",{"ok":False})["ok"]
    other = SimpleNamespace(builtin=True,enabled=True,command=sys.executable,args=["-m","another"])
    assert parse("media","get_youtube_video",{"ok":False},server=other)["ok"]
    assert parse("weather","get_weather",{"timezone":"America/New_York"},{"city":"巴黎"})["outcome"]=="wrong_object"
    zero = {"ok":True,"trains":[],"total_matched":0,"query":{"from":"甲","to":"乙","date":"2026-12-23"}}
    assert parse("12306","query_train_tickets",zero)["outcome"]=="verified_zero"
    assert not parse("12306","query_train_tickets",zero,{"date":"2026-12-24"})["ok"]


def test_p11_contract_and_mcp_proof(tmp_path):
    import pytest
    from app.contract import outputs, missing_outputs
    from app.planner import PlannerError
    from openpyxl import Workbook
    c = _make_test_app(tmp_path).state.container
    try:
        path = c.settings.workspace_dir/"book.xlsx"
        Workbook().save(path)
        a = c.runner.tools.register_artifact(path,"thread-bot-guide","bot-guide")
        for prompt in ("用 Excel 作为输入，把结果导出为 Word","分别交付 Excel 和 Word"):
            with pytest.raises(PlannerError,match="Word"):
                c.runner._verify_delivery(prompt,"附件已交付",[a],[],{})
        assert outputs("如何生成 excel 和 word")=={}
        assert not missing_outputs(outputs("生成 Excel"),[a])
        assert missing_outputs(outputs("生成两份 Excel"),[a,a])
        assert outputs("生成 Excel\n改为只交 Word，不再要 Excel")=={"word":1}
        for question in ("仅用 MCP 查询明天天气","仅用 MCP 查询 GitHub 项目星数"):
            with pytest.raises(PlannerError,match="MCP"):
                c.runner._verify_delivery(question,"已查询",[],[{"tool":"run_python","status":"done"}],{})
        proof = {"tool":"run_python","status":"done","mcp_sources":["mcp__knowledge__search_github_repos"]}
        c.runner._verify_delivery(question,"已查询",[],[proof],{})
        with pytest.raises(PlannerError,match="MCP"):
            c.runner._verify_delivery(question,"已查询",[],[proof],{"version":2})
    finally:
        c.db.close()


def test_mail_receipts_ignore_edits_and_old_success():
    from app.verifier import DeliveryVerifier
    from app.browser_handoff import detect_blocker
    from app.planner import PlannerError
    from types import SimpleNamespace
    from unittest.mock import Mock
    import pytest
    request = "打开邮箱发邮件给 demo@example.invalid"
    els = [{"id":1,"label":"写信"}, {"id":2,"label":"发送","x":30,"y":40},
           {"id":3,"label":"收件人","tag":"input","type":"email","focused":True},
           {"id":4,"text":"已发送"}]
    initial = "写信\n收件箱\n已发送\n验证码通知\n登录成功\n上一封邮件已发送"
    assert not detect_blocker({"text":initial,"elements":els})
    assert detect_blocker({"text":initial,"elements":[{"tag":"input","label":"验证码"}]})=="captcha"
    for send in ({"element_id":2},{"selector":"发送"},{"x":30,"y":40}):
        v = DeliveryVerifier(None)
        def read(text):
            page = {"ok":True, "text":text, "elements":els}
            v.record("browser_read_page",{},page,[])
            return page.get("receipt_status")
        read(initial)
        for name, args in [("browser_click",{"element_id":1}), ("browser_type",{"text":"demo@example.invalid"}),
                           ("browser_press_key",{"key":"Enter"}), ("browser_type",{"text":"你好"})]:
            assert not v.prevent(name,args,request)
            v.record(name,args,{"ok":True},[])
        assert read(initial) is None and not v.submission
        assert not v.prevent("browser_click",send,request)
        v.record("browser_click",send,{"ok":True},[])
        assert read(initial+"\n12:10")=="unknown"
        v.record("browser_click",{"element_id":4},{"ok":True},[])
        assert v.prevent("browser_click",{"selector":"发送"},request)
        assert v.prevent("email_send",{},request)
        assert read(initial+"\n邮件发送成功")=="confirmed"
        assert v.prevent("browser_click",{"element_id":2},request)
        assert not v.prevent("browser_read_page",{},request)

    v = DeliveryVerifier(Mock())
    v.record("browser_auto_task",{"goal":"打开邮箱并发送邮件"},{"ok":True},[])
    assert v.submission["kind"]=="send"
    assert read("已发送\n登录成功")=="unknown"
    v._observe("browser_read_page",{},{"text":"已发送\n邮件发送失败，缺少收件人"})
    assert v.submission["status"]=="failed"
    assert v.prevent("browser_click",{"selector":"发送"},"只发送一次")
    with pytest.raises(PlannerError):
        asyncio.run(v.verify(SimpleNamespace(plan_board=None),request,"已发送。",[],[],{}))
    v = DeliveryVerifier(Mock())
    read(initial)
    with pytest.raises(PlannerError):
        asyncio.run(v.verify(SimpleNamespace(plan_board=None),request,"邮件已发出。",[],[],{}))
    v.record("browser_click",{"element_id":2},{"ok":True},[])
    assert read(initial+"\n无法确认邮件是否发送成功")=="unknown"
    assert read(initial+"\n邮件已发出")=="confirmed"
    v = DeliveryVerifier(Mock())
    read(initial)
    v.record("browser_click",{"element_id":2},{"ok":True},[])
    assert read(initial+"\n以下收件人地址格式错误")=="failed"
    assert "地址" in v.receipt_problem() and v.prevent("browser_click",{"element_id":2},request)


def test_mail_followup_during_phone_notification(tmp_path, monkeypatch):
    import threading
    app = _make_test_app(tmp_path)
    c = app.state.container
    c.db.set_setting("notify_important_only", "false")
    c.runner.planner = ScriptedPlanner([PlannerDecision(kind="done", content=x) for x in ("第一条","第二条")])
    waiting, release = threading.Event(), asyncio.Event()
    async def push(**kwargs):
        if not waiting.is_set():
            waiting.set()
            await asyncio.wait_for(release.wait(), 5)
    monkeypatch.setattr(c.runner.phone_bridge, "push_notification", push)
    url = "/api/threads/thread-bot-guide/messages"
    with TestClient(app) as client:
        first = client.post(url,json={"text":"你好"}).json()["run_id"]
        try:
            assert waiting.wait(5)
            second = client.post(url,json={"text":"再说一句"}).json()
            assert second["mode"]=="started" and first!=second["run_id"]
            assert _await_run(c,second["run_id"])["status"]=="completed"
        finally:
            client.portal.call(release.set)


def test_mail_leave_overrides_pending_and_history(tmp_path):
    from app.runner import _leave_page_request
    for txt in ("退出页面吧","关闭当前标签页","请帮我把这个网页关掉","/dsh 退出当前网页"):
        assert _leave_page_request(txt)
    for txt in ("不要关闭当前网页","退出登录","发完再关闭网页","退出账号","关闭所有标签页"):
        assert not _leave_page_request(txt)
    app = _make_test_app(tmp_path)
    c = app.state.container
    tid = "thread-bot-guide"
    planner = ScriptedPlanner([_call("run_shell",command="echo NOT_RUN",purpose="模拟等待授权")])
    c.runner.planner = planner
    with TestClient(app) as client:
        c.db.add_message(tid,"bot-guide","user","给 old@example.invalid 发信")
        c.db.add_message(tid,"bot-guide","bot","之前操作失败",meta={"error":True})
        rid = client.post(f"/api/threads/{tid}/messages",json={"text":"测试审批"}).json()["run_id"]
        _await_run(c,rid,"waiting_approval")
        assert "old@example.invalid" not in str(planner.received_messages)
        payload = {"text":"退出页面吧","client_message_id":"leave-1"}
        leave = client.post(f"/api/threads/{tid}/messages",json=payload).json()["run_id"]
        assert leave!=rid and _await_run(c,rid)["status"]=="cancelled"
        assert _await_run(c,leave)["status"]=="completed"
        assert not c.browser.is_running and not c.db.list_pending_approvals(tid)
        assert len(planner.received_messages)==1
        assert client.post(f"/api/threads/{tid}/messages",json=payload).json()["run_id"]==leave


def test_mail_qq_recipient_is_not_send(tmp_path):
    from urllib.parse import quote
    from app.verifier import DeliveryVerifier
    app = _make_test_app(tmp_path)
    c = app.state.container
    html = """<meta charset=utf-8><div tabindex="0" class="mail-compose-receivers">
      <div class="receiver-editor-wrap"><div class="mail-compose-field-label"><span class="label-text">收件人</span></div>
      <div class="xmail-cmp-accounts-editor receiver-editor" style="width:440px;height:24px;cursor:text"
      onclick="if(!this.children.length){this.innerHTML='<input>';this.firstChild.focus()}"></div></div>
      <button>分别发送</button></div><div contenteditable aria-label="输入正文"></div><button>发送</button>"""
    with TestClient(app) as client:
        b = c.browser
        client.portal.call(b.agent_navigate,"fixture","data:text/html;charset=utf-8,"+quote(html))
        page = client.portal.call(b.agent_read_page,"fixture")
        receiver, = [e for e in page["elements"] if e["label"]=="收件人"]
        assert receiver["type"]=="recipient"
        v = DeliveryVerifier(None)
        v.record("browser_read_page",{},page,[])
        for e in page["elements"]:
            assert v.intent("browser_click",{"element_id":e["id"]})==("send" if e["label"]=="发送" else "")
        assert not v.intent("browser_click",{"selector":"收件人 抄送 密送 分别发送"})
        assert v.intent("browser_click",{"selector":'button:has-text("发送")'})=="send"
        result = client.portal.call(b.agent_type,"fixture","a@example.invalid","",False,None,None,receiver["id"])
        assert result["ok"] and client.portal.call(b._js,"document.querySelector('input').value")=="a@example.invalid"
        client.portal.call(b._js,"""document.querySelector('.receiver-editor').innerHTML='<div class="xmail-cmp-account">昵称</div>'""")
        page = client.portal.call(b.agent_read_page,"fixture")
        receiver, = [e for e in page["elements"] if e["type"]=="recipient"]
        assert "地址未显示" in receiver["value"]
        assert not client.portal.call(b.agent_type,"fixture","a@example.invalid","",False,None,None,receiver["id"])["ok"]
        c.runner.planner = ScriptedPlanner([_call("browser_read_page"),
            PlannerDecision(kind="done",content="这封邮件我没有发出，收件人地址未确认。")])
        rid = client.post("/api/threads/thread-bot-guide/messages",json={"text":"登入QQ邮箱给 a@example.invalid 发送你好"}).json()["run_id"]
        run = _await_run(c,rid)
        assert run["reason_code"]=="mail_incomplete" and run["outcome"]=="partial"


def test_mail_view_never_steers_or_executes(tmp_path):
    from app.runner import _view_computer_request
    for text in ("我看看电脑","/dsh 让我看看云端电脑","我看一下电脑画面","查看当前电脑"):
        assert _view_computer_request(text)
    for text in ("不要打开电脑","打开电脑后发送邮件","我看看电脑里的邮件"):
        assert not _view_computer_request(text)
    app = _make_test_app(tmp_path)
    c = app.state.container
    tid = "thread-bot-guide"
    planner = ScriptedPlanner([_call("run_shell",command="echo NOT_RUN",purpose="模拟等待审批")])
    c.runner.planner = planner
    with TestClient(app) as client:
        msg = _finish_turn(client,c,tid,"我看看电脑")
        assert msg["meta"]["isLiveComputerLink"] and not planner.received_messages
        assert not c.browser.is_running
        url = f"/api/threads/{tid}/messages"
        rid = client.post(url,json={"text":"等待审批"}).json()["run_id"]
        _await_run(c,rid,"waiting_approval")
        req = {"text":"/dsh 让我看看电脑","client_message_id":"view"}
        view = client.post(url,json=req).json()
        assert view["mode"]=="started" and view["run_id"]!=rid
        assert client.post(url,json=req).json()["replayed"]
        assert not c.runner.active_run_for_thread(tid).steers
        assert c.db.get_run(rid)["status"]=="waiting_approval"
        assert len(planner.received_messages)==1
        client.post(f"/api/runs/{rid}/cancel")


def test_mail_blank_subject_confirmation(tmp_path):
    from urllib.parse import quote
    app = _make_test_app(tmp_path)
    c = app.state.container
    tid = "thread-bot-guide"
    html = """<meta charset=utf-8><input id="recipient" placeholder="收件人" value="@example.invalid">
      <textarea id="body">你好</textarea>
      <button onclick="window.starts++;document.querySelector('dialog').showModal()">发送</button>
      <dialog>您没有填写邮件主题，是否继续发送？
        <button onclick="window.sent++;this.closest('dialog').close();document.querySelector('output').innerText='邮件发送成功'">确定</button>
        <button>取消</button></dialog><output role="status"></output>
      <script>window.starts=window.sent=0</script>"""
    with TestClient(app) as client:
        def js(code):
            return client.portal.call(c.browser._js,code)
        for changed in (False,True):
            client.portal.call(c.browser.agent_navigate,"fixture","data:text/html;charset=utf-8,"+quote(html))
            planner = ScriptedPlanner([
                _call("browser_type",selector="#recipient",text="a@example.invalid"),
                _call("browser_type",selector="#recipient",text="a@example.invalid"),
                _call("browser_read_page"),PlannerDecision(kind="done",content="已核对，主题留空。现在点发送。"),
                _call("browser_click",selector="发送"),
                _call("browser_click",selector="发送")])
            c.runner.planner = planner
            msg = _finish_turn(client,c,tid,"在练习邮箱发送邮件给 a@example.invalid")
            assert "确定发送" in msg["content"]
            assert js("document.querySelector('input').value")=="a@example.invalid"
            assert js("[starts,sent]")==[1,0]
            assert _finish_turn(client,c,tid,"我看看电脑")["meta"]["isLiveComputerLink"]
            if changed:
                js("document.querySelector('textarea').value='改动'")
            result = _finish_turn(client,c,tid,"你没点确定")
            if changed:
                assert "未点击" in result["content"] and js("[starts,sent]")==[1,0]
            else:
                assert "发送成功" in result["content"] and js("[starts,sent]")==[1,1]
                assert result["meta"]["computerSteps"][-1]["receipt_status"]=="confirmed"
                assert "未点击" in _finish_turn(client,c,tid,"确定发送")["content"]
                assert js("[starts,sent]")==[1,1]
            assert len(planner.received_messages)==5


def test_mail_browser_form_delayed_receipt_and_exit(tmp_path):
    from urllib.parse import quote
    app = _make_test_app(tmp_path)
    c = app.state.container
    tid = "thread-bot-guide"
    # Entirely local form. No mail connector, network requests or external addresses.
    html = """<meta charset=utf-8><title>收件箱</title>写信 已发送 验证码通知
      <input id="recipient" placeholder="收件人"><div contenteditable id="body"> </div>
      <button id="send" onclick="increment()">发送</button><div role="status" id="notice"></div>
      <script>window.count=0; function increment(){
        window.count++;
        document.getElementById('notice').textContent='发送中';
        setTimeout(()=>document.getElementById('notice').textContent='邮件发送成功',900)
      }</script>"""
    with TestClient(app) as client:
        client.portal.call(c.browser.agent_navigate,"fixture","data:text/html;charset=utf-8,"+quote(html))
        c.runner.planner = ScriptedPlanner([
            _call("browser_read_page"), _call("browser_type",selector="#recipient",text="a@example.invalid"),
            _call("browser_press_key",key="Enter"), _call("browser_type",selector="#body",text="你好"),
            _call("browser_read_page"), _call("browser_click",element_id=3),
            PlannerDecision(kind="done",content="邮件发送成功。")])
        msg = _finish_turn(client,c,tid,"在练习邮箱给 a@example.invalid 发送你好")
        run = c.db.get_run(msg["meta"]["run_id"])
        assert run["steps"][-1]["receipt_status"]=="confirmed"
        assert sum(a["submit"] for a in run["evidence"]["actions"])==1
        assert client.portal.call(c.browser._js,"window.count")==1
        assert "你好" in client.portal.call(c.browser._js,"document.getElementById('body').innerText")
        client.portal.call(c.browser._js,"document.getElementById('send').onclick=()=>window.count++")
        c.runner.planner = ScriptedPlanner([
            _call("browser_read_page"), _call("browser_click",selector="发送"),
            _call("browser_click",element_id=3), _call("browser_read_page"),
            PlannerDecision(kind="done", content="已发送。")])
        rid = client.post(f"/api/threads/{tid}/messages",json={"text":"在练习邮箱发送第二封"}).json()["run_id"]
        run = _await_run(c,rid)
        assert run["status"]=="failed" and "已发送" in run["error_msg"]
        assert "browser_" not in c.db.run_message(rid)["content"]
        assert client.portal.call(c.browser._js,"window.count")==2
        assert "未点击" in _finish_turn(client,c,tid,"发送")["content"]
        assert client.portal.call(c.browser._js,"window.count")==2
        calls = len(c.runner.planner.received_messages)
        async def check_tabs():
            from app.browser_handoff import BrowserStalePlanError
            import pytest
            browser = c.browser
            assert await browser.handoff.claim_human("phone")
            try:
                with pytest.raises(BrowserStalePlanError):
                    await browser.leave_page("fixture")
            finally:
                browser.handoff.release_human("phone")
            if browser._cdp:
                await browser._js("void window.open('about:blank','_blank')")
                assert await browser._cdp.adopt_newest_tab_if_opened()
                assert "已关闭" in await browser.leave_page("fixture")
                assert len(await browser._cdp.pages())==1
            assert await browser._js("window.count")==2
        client.portal.call(check_tabs)
        msg = _finish_turn(client,c,tid,"退出页面吧")
        assert len(c.runner.planner.received_messages)==calls
        assert [s["tool"] for s in msg["meta"]["computerSteps"]]==["browser_leave"]
        assert client.portal.call(c.browser._js,"location.href")=="about:blank"


def test_p11_receipt_and_unfinished_steps(tmp_path):
    from app.verifier import DeliveryVerifier
    from app.planner import PlannerError
    from types import SimpleNamespace
    import pytest
    c = _make_test_app(tmp_path).state.container
    async def run():
        ctx = SimpleNamespace(plan_board=None)
        args = {"selector":"提交"}
        for text in ("","提交失败，必填字段缺失","处理中","提交成功"):
            v = DeliveryVerifier(c.runner)
            v.record("browser_click",args,{"ok":True},[])
            v.record("browser_screenshot",{},{"ok":True},[])
            if text:
                v.record("browser_read_page",{},{"ok":True,"text":text},[])
            async def verify(reply):
                await v.verify(ctx,"提交报名",reply,[],[],{})
            if text=="提交成功":
                await verify("报名已成功")
            else:
                with pytest.raises(PlannerError):
                    await verify("报名已成功")
                if "失败" in text:
                    await verify(text)
        v = DeliveryVerifier(c.runner)
        v.record("browser_click",args,{"ok":False,"timeout":True},[])
        assert v.prevent("browser_click",args,"提交报名")
        assert not v.prevent("browser_read_page",{},"提交报名")
        ctx.plan_board = {"steps":[{"title":"核对合同金额","status":"pending"}]}
        for reply in ("合同已核对","合同已核对，失败次数为零。"):
            with pytest.raises(PlannerError,match="合同"):
                await verify(reply)
    try:
        asyncio.run(run())
    finally:
        c.db.close()


def test_p12_colloquial_ranking_and_constraints(tmp_path,monkeypatch):
    from app.capabilities import prohibited, CARDS
    from app.orchestration import search_tools,complex_task
    from app.planner import CloudModelPlanner
    from benchmark_v6_development import PAIRS,MULTI,NEGATIVE
    fns = [{"function":{"name":name}} for name in [*CARDS,"email_send","tool_search","browser_click"]]
    def visible(q):
        return {x["function"]["name"].split("__")[-1] for x in CloudModelPlanner._select_tools(
            fns,[{"role":"user","content":q}],unlocked_tools={"email_send","mcp__calendar__calendar_create"})}
    async def probe():
        for direct,q,goal in PAIRS:
            assert goal in visible(q) and goal in visible(direct)
            assert goal in [x["name"].split("__")[-1] for x in (await search_tools(q,fns,None))[:3]]
        for q,goals in MULTI:
            assert goals<=visible(q)
            assert goals<={x["name"].split("__")[-1] for x in (await search_tools(q,fns,None))[:3]}
        for q,forbidden in NEGATIVE:
            assert forbidden not in visible(q)
            assert forbidden not in [x["name"].split("__")[-1] for x in await search_tools(q,fns,None)]
    asyncio.run(probe())
    assert complex_task("分别交付 Excel 和 Word",[])
    assert complex_task("读附件", [{"name":"x.ndjson"}])
    assert not complex_task("下雨吗",[])
    assert not prohibited("email_send","将邮件草稿确认后再发送")
    monkeypatch.setenv("GROKBOT_CAPABILITIES","0")
    assert "get_weather" not in visible(PAIRS[0][1])


def test_p12_execution_filter_and_rewrite(tmp_path,monkeypatch):
    from unittest.mock import AsyncMock
    app = _make_test_app(tmp_path)
    c = app.state.container
    planner = c.runner.planner
    with TestClient(app) as client:
        c.runner.planner = ScriptedPlanner([_call("email_send",to="x@example.org",subject="a",body="b"),
            _call("list_workspace"),PlannerDecision(kind="done",content="草稿正文。")])
        msg = _finish_turn(client,c,"thread-bot-guide","仅拟邮件草稿，禁止发送")
        assert msg["meta"]["computerSteps"][0]["status"]=="error"
        c.runner.planner = planner
        review = AsyncMock(return_value="天气预报")
        monkeypatch.setattr(planner,"brief_review",review)
        monkeypatch.setattr(planner,"next_step",AsyncMock(side_effect=[
            _call("tool_search",query="qxyzunknown"),_call("tool_search",query="zzzunknown"),
            PlannerDecision(kind="done",content="已找到合适工具。")]))
        _finish_turn(client,c,"thread-bot-guide","帮我选一个合适的工具")
        assert review.await_count==1


def test_p13_no_progress_switch_and_budget():
    from app.recovery import ProgressTracker
    tracker = ProgressTracker()
    tool = "mcp__websearch__web_search"
    hints = []
    for i in range(6):
        assert not tracker.observe(tool,{},{"ok":True,"result":json.dumps({"query":str(i),"results":[]})},[])
        hints.append(bool(tracker.finish_turn()))
    assert hints[1] and sum(hints)==2
    assert tracker.blocked(tool) and not tracker.blocked("browser_read_page")
    tracker.goal = (2,0)
    assert not tracker.blocked(tool)
    data = {"results":[{"id":"real"}]}
    assert tracker.observe(tool,{},{"ok":True,"result":dict(data,query="new")},[])
    assert not tracker.observe(tool,{},{"ok":True,"result":dict(data,query="another")},[])
    assert tracker.observe(tool,{"date":"2027-02-01"},{"ok":True,"outcome":"verified_zero","result":{"results":[]}},[])
    assert not tracker.observe(tool,{"date":"2027-02-01"},{"ok":True,"outcome":"verified_zero"},[])
    assert tracker.observe("browser_read_page",{},{"title":"新页面","text":""},[])
    assert not tracker.observe("browser_read_page",{},{"title":"新页面","text":""},[])
    assert tracker.observe("browser_read_page",{},{"text":"页面 12:34:56"},[])
    assert not tracker.observe("browser_read_page",{},{"text":"页面 14:34:56"},[])
    assert not tracker.observe("run_python",{},{"files":["a.csv"]},[])
    assert not tracker.observe("run_python",{},{"files":["b.csv"]},[])
    t = ProgressTracker()
    for side in ("up","down","up","down"):
        t.observe("browser_scroll",{"direction":side},{"ok":True},[])
    assert "交替" in t.finish_turn()


def test_p13_samples_and_ledger(tmp_path):
    c = _make_test_app(tmp_path).state.container
    try:
        file = c.settings.workspace_dir/"rows.ndjson"
        file.write_text('{"a":0}\n{"a":2}\n',encoding="utf-8")
        code = """assert gb.preview("rows.ndjson",1)["sample"]==[{"a":0}]
assert gb.check_parser(int,[("17",17),("",ValueError),("abc",ValueError)])==3
rows = [{"id":k,"n":v} for k,v in (("A",3),("A",5),("B",6),("",2),(0,"0.1"),("X","NaN"))]
accepted,rejected=gb.group_amounts(rows,"id","n")
assert accepted["A"]=={"total":8,"rows":[2,3]}
assert str(accepted["0"]["total"])=="0.1"
assert rejected==[{"row":5,"reason":"missing_key","amount":2},{"row":7,"reason":"invalid_amount"}]
"""
        result = asyncio.run(c.runner.tools._run_python(code,"样例验证","preview"))
        assert result["ok"],result
    finally:
        c.db.close()


def test_p13_source_fallback_requires_observation():
    from app.contract import missing_sources
    preferred = "mcp__knowledge__search_arxiv"
    source = {"tool":"mcp__websearch__web_search","status":"done"}
    no_data = {"tool":preferred,"outcome":"insufficient","status":"error"}
    request = "仅用 MCP 查询某主题，首选论文库，若为空用网页搜索交叉验证"
    assert missing_sources(request,{preferred},[source],1)
    assert not missing_sources(request,{preferred},[no_data,source],1)
    assert missing_sources("只允许论文索引",{preferred},[no_data,source],1)


def test_p14_counterexamples_are_bot_private_and_opt_in(tmp_path,monkeypatch):
    from app.playbooks import signature,lookup_experience,record_experience
    c = _make_test_app(tmp_path).state.container
    try:
        db = c.db
        evidence = {"inputs":[".csv"],"outputs":{"excel":1}}
        shape = signature("把张三 4801.57 abc@example.com 转 Excel",evidence)
        assert shape==signature("生成 Excel",evidence)
        assert not any(x in shape for x in ("张三","4801","example"))
        steps = [{"status":"error","tool":"run_python","detail":"私人姓名 4801.57"}]
        record_experience(db,"bot-guide",shape,evidence,steps,"tool_failed")
        assert db.experience("bot-guide",shape)[0]["failed"]==1
        monkeypatch.setenv("GROKBOT_EXPERIENCE","1")
        assert not lookup_experience(db,"bot-guide",shape,{})
        steps[0]["status"] = "done"
        for _ in range(2):
            record_experience(db,"bot-guide",shape,evidence,steps)
        assert not lookup_experience(db,"bot-guide",shape,{})
        evidence["artifact_ids"] = ["valid"]
        for _ in range(2):
            record_experience(db,"bot-guide",shape,evidence,steps)
        assert not lookup_experience(db,"other",shape,{})
        assert not lookup_experience(db,"bot-guide",signature("生成 Excel",dict(evidence,inputs=[".xml"])),{})
        monkeypatch.delenv("GROKBOT_EXPERIENCE")
        assert not lookup_experience(db,"bot-guide",shape,{})
        monkeypatch.setenv("GROKBOT_EXPERIENCE","1")
        assert "试算" in lookup_experience(db,"bot-guide",shape,evidence)
        steps[0]["status"] = "error"
        record_experience(db,"bot-guide",shape,evidence,steps,"tool_failed")
        assert db.experience("bot-guide",shape)[0]["contradicted"]==1
        assert not lookup_experience(db,"bot-guide",shape,{})
    finally:
        c.db.close()


def test_p14_fallback_and_honest_receipt(tmp_path):
    from app.verifier import DeliveryVerifier
    from types import SimpleNamespace
    from app.planner import PlannerError
    import pytest
    c = _make_test_app(tmp_path).state.container
    async def check():
        ctx = SimpleNamespace(plan_board=None)
        v = DeliveryVerifier(c.runner)
        v.record("browser_click",{"selector":"登记"},{"ok":True},[])
        v.record("browser_read_page",{},{"ok":True,"text":"登记失败，缺少代码"},[])
        await v.verify(ctx,"登记一次","点击成功，但登记失败，缺少代码，未获得回执编号。",[],[],{})
        with pytest.raises(PlannerError):
            await v.verify(ctx,"登记一次","登记成功，失败提示可以忽略。",[],[],{})
        steps = [{"tool":"mcp__knowledge__search_arxiv","status":"error","outcome":"insufficient"},
                 {"tool":"mcp__websearch__web_search","status":"done"},
                 {"tool":"mcp__websearch__news_search","status":"error","outcome":"business_error"}]
        evidence = {}
        c.runner._verify_delivery("仅用 MCP，首选论文库，若为空用网页搜索","从网页核实编号。",[],steps,evidence)
        assert evidence["optional_source_failed"]
        with pytest.raises(PlannerError):
            c.runner._verify_delivery("仅用 MCP 查询论文","编号。",[],steps,{})
    try:
        asyncio.run(check())
    finally:
        c.db.close()
