# Zivora (知意而行)

自包含的可运行仓库，汇总了前端界面、OpenMuse 后端服务、WorkAgentSDK 运行时与桌面启动脚本。

## 目录结构

- `web/` — 前端静态资源（`grok/`、原生卡片资源、`airlines/`、`connectors/`、`memory.html`、`skills.html`）
- `server/` — OpenMuse FastAPI / Hypercorn 后端与单元测试（`server/tests/`）
- `work_agent_sdk/` — WorkAgentSDK 运行时与设备/浏览器工具链
- `mobile/` — Android / Capacitor 手机端协作工程（React 前端 `mobile/src/`、Android 壳与桥接 `mobile/android/`、Kotlin 执行核心 `mobile/engine-core/`、无线/隧道脚本 `mobile/tools/`）
- `device/` — 工作电脑设备端示例配置
- `scripts/` — 启动脚本（`start_demo_18875.sh`、`Zivora.command`、`start_screen.sh`）

## 本机运行

使用 Python 3.11+。在仓库根目录执行以下命令。模型密钥由本机环境或 server/.env 提供，可参考 server/.env.example。启动网页不要求 Lima，推理需有效的模型配置。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e . -r server/requirements.txt
bash scripts/start_local.sh
```

浏览器访问 http://127.0.0.1:18876/ 。此入口仅监听本机，使用独立数据目录 ~/.zivora/local，关闭命令行工具。若使用工作浏览器，可用 .venv/bin/python -m playwright install chromium 安装浏览器。邮件默认连接本机 Mailpit 测试邮箱。

已有 orca-workspace 虚拟机、设备代理及 ~/.orca/api.env 的 Mac 可使用 scripts/Zivora.command 启动设备版。

## 手机端构建（`mobile/`）

需要 Node.js 20+、JDK 17 与 Android SDK。构建调试版 APK：

```bash
cd mobile
npm install
npm run build
npx cap copy android
./android/gradlew -p android :app:assembleDebug
```

产物位于 `mobile/android/app/build/outputs/apk/debug/app-debug.apk`。无线/USB 协作脚本位于 `mobile/tools/start-partner.py`（支持 `--tunnel` 快速公网隧道）。

## 来源与范围

本地整理版，非云端原始分支。work_agent_sdk 与 OpenMuse 源自 nativefunc/WorkAgentSDK，已修改，授权文本见 work_agent_sdk/LICENSE。web/grok 包含第三方客户端编译资源，仅供本地研究审阅，未获得公开再分发授权。

## 回归检查

```bash
PYTHONPATH="$PWD:$PWD/server" .venv/bin/python -m unittest server.tests.test_revision_weather server.tests.test_email_draft server.tests.test_relay_work_log server.tests.test_device_availability
```
