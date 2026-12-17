# Phone Work

面向软件项目比赛的个人智能工作站。手机端提出任务、查看过程、接管浏览器或审批操作，云端执行检索、计算、网页交互与文件交付。项目内部使用 Grok Bot 作为应用名，属于独立项目。

**当前版本**　Android v3.1.6 · 云端执行内核 V6

## 示例任务

> 核对发货和签收记录，给我一份可编辑的差异明细和简短说明。原文件别动。

用户可以在执行中补充“取消单单列，不计入差额”。系统会重新核对交付要求，对分批签收和缺失单号的记录分别处理。可用 [合成数据演示](cloud-backend/tests/demo_v6.py) 检查两份结果。

## 项目结构

| 目录 | 内容 |
|---|---|
| [src](src) | React、TypeScript 和 Vite 移动端界面 |
| [android](android) | Capacitor Android 应用、语音和手机操作桥 |
| [engine-core](engine-core) | Kotlin 执行引擎和单元测试 |
| [cloud-backend](cloud-backend) | FastAPI 后端、智能体调度、MCP、浏览器及交付校验 |
| [tools](tools) | 命令行客户端 |

## 本地运行

Windows 下准备 Node.js 22、Python 3.12 和 Chrome 或 Edge。在项目根目录打开 PowerShell，依次运行以下命令。

```powershell
npm ci
npm run build
.\cloud-backend\start-local.bat
```

浏览器打开 [本地工作站](http://127.0.0.1:18870)，在设置中配置模型服务。启动脚本会创建 Python 虚拟环境，并监听局域网地址。请在可信网络中使用，避免直接将本地服务暴露到公网。模型服务可能产生费用。

Android 构建使用 JDK 21 和 Android SDK。执行 `npm run cap:sync` 后，按 [构建工作流](.github/workflows/build-apk.yml) 下载指定版本的 Sherpa ONNX AAR，再进入 `android` 目录执行 `.\gradlew.bat assembleDebug`。目前面向 arm64-v8a。

## 测试与评测

首次启动完成后，在项目根目录使用独立的 PowerShell 会话运行回归测试。

```powershell
$env:GROKBOT_DATA_DIR = Join-Path $env:TEMP ('phone_work_' + [guid]::NewGuid().ToString('N'))
$env:GROKBOT_WORKSPACE_DIR = Join-Path $env:GROKBOT_DATA_DIR 'workspace'
.\cloud-backend\.venv\Scripts\python.exe -m pytest cloud-backend\tests\test_cloud_e2e.py -q
```

- [V6 验收报告与复现方法](cloud-backend/V6_IMPLEMENTATION_AND_ACCEPTANCE.md)
- [真模型内部评测脚本](cloud-backend/tests/benchmark_v6.py)

本地后端回归通过 95 项。36 道内部任务中，V5 通过 33 道，V6 首轮通过 28 道，修复后同题复测通过 36 道。测试使用固定数据和本地网页，仍需独立出题检验泛化能力。

仓库不包含模型密钥、登录状态、个人工作区、设备备份、签名材料、历史 APK 或本机交接笔记。初次运行需自行配置服务并授权所需设备权限。
