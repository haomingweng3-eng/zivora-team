# Zivora 前后端联调指南

**先对接根目录的 FastAPI 服务。** 电脑网页和手机协作模式都使用同一个账户和会话。队友已有自己的界面时，先接会话列表、消息、状态和停止，再接手机能力。手机直连模型模式绕开共享服务，跨端验收时关闭“新任务优先直连 DeepSeek”。

## 1. 从哪里改

| 工作 | 先看这些文件 | 边界 |
|---|---|---|
| 电脑网页与手机完整网页 | [入口](../web/grok/index.html)、[接口适配器](../web/grok/orca-adapter.js)、[手机交互](../web/grok/orca-mobile.js)、[手机样式](../web/grok/orca-mobile.css) | 适配器负责请求、SSE、消息和任务状态。优先改可读源码，避免直接修改 assets 下的编译文件 |
| Android 本地聊天页 | [LocalDesk.tsx](../mobile/src/components/LocalDesk.tsx)、[desk.ts](../mobile/src/services/desk.ts)、[bridge.ts](../mobile/src/services/bridge.ts) | 组件负责展示。Partner 的 sendRemote、refresh、onRequest 负责提交、同步和响应请求 |
| Android 原生桥 | [ZivoraLink.kt](../mobile/android/app/src/main/kotlin/com/phonework/grokbot/ZivoraLink.kt)、[DesktopActivity.kt](../mobile/android/app/src/main/kotlin/com/phonework/grokbot/DesktopActivity.kt)、[MobileUseBridgePlugin.kt](../mobile/android/app/src/main/kotlin/com/phonework/grokbot/MobileUseBridgePlugin.kt) | 分别负责共享 API、完整网页容器和原生操作。手机控制循环在 [DshL2Runner.kt](../mobile/engine-core/src/main/kotlin/com/phonework/l2/DshL2Runner.kt) |
| 接口与事件 | [main.py](../server/main.py)、[account.py](../server/openmuse/api/account.py)、[chats.py](../server/openmuse/api/chats.py)、[ui.py](../server/openmuse/ui.py) | 路由、鉴权、客户端可见消息和事件格式 |
| 模型、记忆、伙伴 | [agent.py](../server/openmuse/agent.py)、[recall.py](../server/openmuse/recall.py)、[collaboration.py](../server/openmuse/collaboration.py)、[relay.py](../server/openmuse/relay.py) | 工具选择、历史召回、伙伴分工和回传。执行层在 work_agent_sdk |
| 可选设备与服务 | [control.py](../server/openmuse/api/control.py)、[mobile/cloud-backend](../mobile/cloud-backend)、[启动工具](../mobile/tools/start-partner.py) | 工作电脑画面、独立云端执行服务和配对工具。基础聊天不依赖它们 |

手机有两种界面。改 LocalDesk 不会改变网页视图，改 web/grok 也不会自动更新打包在 APK 里的 React 组件。共享业务逻辑应放在服务端。mobile/server 和 mobile/cloud-backend 都不承担共享会话主接口。

## 2. 先跑服务

从仓库根目录执行。建议使用独立测试数据目录。模型密钥只放在本地 server/.env 或进程环境中。已有 ~/.orca/api.env 的机器也会加载该文件，切换供应商时先核对配置。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e . -r server/requirements.txt
OPENMUSE_DATA_DIR="$HOME/.zivora/team-dev" PORT=18876 bash scripts/start_local.sh
```

网页在 [本地聊天页](http://127.0.0.1:18876/grok/)，接口参数可查 [Swagger](http://127.0.0.1:18876/docs) 和 [OpenAPI JSON](http://127.0.0.1:18876/openapi.json)。使用同源请求。已有其他前端开发服务器时，将 /api 反向代理到 127.0.0.1:18876，关闭 SSE 缓冲，并为 /api/control 开启 WebSocket 转发。不要把启用免密 demo 的服务直接暴露到公网。

在线模型可参考下列本地配置。使用自己账户可用的模型名。手机 android-step 接口当前单独指定官方 DeepSeek 和 deepseek-flash，切换聊天模型不会自动替换该接口。

```dotenv
OPENMUSE_MODEL_API=compatible
OPENMUSE_BASE_URL=https://api.deepseek.com/v1
OPENMUSE_MODEL=deepseek-flash
OPENMUSE_API_KEY=替换为开发者自己的密钥
```

另开终端运行 [接口自检](../scripts/check-integration.py)。第一条会在本地演示账户创建一条测试对话、配对并核对任务 ID。第二条另建对话，调用在线模型，可能计费。脚本使用两个 HTTP 客户端并保留测试对话，不需要连接手机。

```bash
.venv/bin/python scripts/check-integration.py
.venv/bin/python scripts/check-integration.py --send
```

## 3. 两端共用的接口

下表省略 /api 前缀。C 代表 /chats/{chat_id}。除健康检查、登录和配对码兑换外，HTTP 请求带 Authorization: Bearer 加本端 token。别把 token 打印进日志。开发环境 POST /auth/demo 的请求体为 {}，返回 token。正式账号使用 [账户路由](../server/openmuse/api/account.py)。

| 顺序 | 接口 | 前端处理 |
|---|---|---|
| 1 | GET /health、GET /bots、GET /chats | 区分伙伴 id 和会话 id。列表只用作概览 |
| 2 | POST /chats | 传 title，可带 bot_id。保存返回的 id。群聊使用 member_ids，当前手机接入只支持个人对话 |
| 3 | GET C/messages、GET C/status | 前者读 messages、artifacts、actions，后者读 activity、requests、workers、seq。手机任务另有 phone_task_id 和 revision |
| 4 | POST C/messages | 纯文本请求见下方。成功只代表已接收，按 message_id 合并乐观消息，不能当作任务已完成 |
| 5 | GET C/stream | SSE 首次 snapshot 建立视图，后续按事件增量更新。断线使用 Last-Event-ID 或 after 游标。收到新 snapshot 时替换旧视图。账户级 /events 只作列表等变更通知 |
| 6 | GET C/receipts/{nonce} | nonce 是本次 client_message_id。超时先查回执。重试同一条消息沿用同一 UUID，用户改口生成新 UUID |
| 7 | POST C/stop、GET C/resume、POST C/resume | 停止后重新拉状态。恢复时先读 pending，仅对可恢复项提交 turn_id、request_id、client_surface。切换设备查看原对话不需要重新发任务 |
| 8 | POST /uploads、GET /uploads/{upload_id} | 上传用 multipart 的 file 字段，返回 id、url、sha256。消息 attachments 传上传 ID。编辑和部分附件场景不支持 client_message_id，按 MessageIn 和 post_message 检查 |
| 9 | GET /memory、GET /memory/week | 读共享记忆和周计划，结合 memory_revision 刷新。手机本地笔记另有授权范围 |

纯文本提交示例。实际发送时每次新消息生成新的 UUID。

```json
{"client_surface":"desktop","client_message_id":"a5e4acbf-6054-4712-955e-6323b2f65380","text":"把刚才的安排改到周五下午"}
```

状态展示建议沿用 orca-adapter.js 的 restoreWork 和 reconcileActivity。running 显示任务进度，waiting 检查 requests，伙伴仍在工作时展示 workers。idle 后读回最新消息、错误和成果。界面不要只根据 HTTP 200 或连接关闭判断完成。409 时重新取状态，废弃旧 revision 的操作。403 时检查账户和绑定设备，422 时检查请求字段。

## 4. 真机配对与操作回传

1. 按根目录 README 构建。测试机已安装其他签名版本时先确认签名，避免卸载丢失数据。USB 开发使用下列命令。

```bash
adb devices
adb install -r mobile/android/app/build/outputs/apk/debug/app-debug.apk
adb reverse tcp:18876 tcp:18876
```

2. 左侧端口是手机，右侧是电脑服务。若使用已有的 18875 设备版，改用 `adb reverse tcp:18876 tcp:18875`。两端必须连接同一服务和数据目录。
3. 电脑点“连接手机”取得配对码。对应 POST /auth/handset-code，手机 POST /auth/handset-claim 提交 code 换自己的 token。手机后续请求带 X-Zivora-Phone，值是本安装稳定保存的随机标识，至少 32 字符。不能每次随机生成。
4. 手机 GET /chats?phone_only=true&include_desktop=true，选择已有会话后 POST C/phone 绑定。新开手机会话可用 POST /chats 并传 phone=true 和新的 phone_task_id。手机发消息沿用该任务 ID，桌面接续沿用 chat_id。
5. 手机轮询 C/status，发现 PhoneRequest 后按 data.source 路由。mobile_use 需要 Android 无障碍服务和设备授权。原生执行器按需调用 POST C/requests/{request_id}/android-step。phone_observations 是观察次数，不能当作点击成功次数。
6. 回传前再次核对请求仍在且 revision 未变化。POST C/requests/{request_id} 提交下方结构。停止、改口或换设备后不要重放旧操作。下单、付款、发送等实际动作要遵守用户当次授权。

```json
{"revision":"从最新 status 原样取值","value":{"result":"本次实际核验到的内容"}}
```

## 5. 合并前验收

- 同一对话从手机发起，电脑改条件，手机读到新结果。核对 chat_id、phone_task_id、消息 ID 和重复提交次数。
- 执行期间改口、停止，再重连。核对旧动作不再执行、已完成的消息没有重复。用另一部未绑定设备验证拒绝旧请求。
- 多伙伴任务检查每个分工的状态、最终汇总和文件是否可打开。切换对话后核对历史决定和新更正。
- 同时检查本地聊天页和完整网页。离开 App 后能否继续控制手机、异网恢复、商品卡和支付前交接需单独真机测试。

## 6. 本次交接范围

电脑基线 c5ca304，包含原工作区修改和两份新增测试。手机来源为 phone-work 的浅克隆，现有 11c9d16、821db34、db790e5 三次提交按顺序重放到 mobile/，原提交号写在提交说明中，随后纳入九个修改文件。更早的手机历史未包含。手机原工作流保存在 mobile/.github 下，GitHub 不会自动运行该子目录的工作流。

本次验证包括独立克隆构建、服务端 171 项测试和双客户端在线接续。构建使用本机缓存的校验过的 Sherpa AAR。此前真机淘宝任务曾在模型读取超时后中断，超时重试修改尚未完成真机复验。工作电脑预览和异网接续也未作为本次交接的通过项。请在团队授权范围内使用，第三方资源说明见根目录 README。

## 7. 跨对话和协作联调

- 同一账号、同一伙伴另开私聊，用项目名追问更正后的决定和理由。总助手可按授权回查其他伙伴。关闭记忆、隐藏会话及群聊均应检查隔离。
- 群聊请求带唯一的 client_message_id，同时点名两名非主持成员。轮询 GET /api/chats/{id}/status，按 workers 的 name、activity 和公开 progress 展示。两份报告送达后应经历 summarizing 再回到 idle。重新获取 messages 读取汇总。同一次重试复用原编号。单点一名成员或同时点名主持人的请求不走这条自动收尾路径。私聊统筹收尾可参考最多三条相关偏好，群聊收尾不读取私人偏好。
- 手机端按消息的 cards[].card.kind 渲染 shopping、weather、places。卡片仅呈现结果。商家、商品、规格与总额需在付款前再次核对并获得授权。运行 node --experimental-strip-types mobile/tools/test-task-view.mjs 验证展示数据转换。
- 本轮 DeepSeek 在线接口复验通过。虚构展牌改为竹板、650 元后，新对话能给出变更原因。双客户端同一任务先得到 126 元，改人数后得到 90 元。两名群成员分别给出活动名和费用，最后收到合并答复。以上是接口结果，手机安装、触屏表现及异网恢复仍需真机验证。
