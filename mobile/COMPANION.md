# Zivora 手机伙伴 · 研究版

普通新任务优先使用已启用的 DeepSeek 直连或已连接的 Zivora。电脑任务留在原对话中。没有配置协作方时才默认进入手机模型。用户也可以主动选「这次先用手机」或「手机快读」。这个起始选择来自可用能力和用户设置，任务中查什么、要不要追问、是否委托由模型通过原生工具调用决定。没有训练一个判断中文意图的路由器。

| 位置 | 实际职责 |
| --- | --- |
| [LocalDesk](src/components/LocalDesk.tsx) 与 [Partner](src/services/desk.ts) | 手机上的对话、证据节选、同意范围、回执、文件依据变化、模型工具调用、电脑交接和恢复 |
| [能力描述](src/services/phoneTools.ts) 与 [日历](src/services/schedule.ts) | 把可用的能力提供给模型。用系统时间、真实占用算出有界空档，确认写入前再核对 |
| [Android](android/app/src/main/kotlin/com/phonework/grokbot) 与 [JNI](android/app/src/main/cpp/pocket.cpp) | 本机截图识字、语义检索、Mobile Use 日志、文件核验、Keystore、DeepSeek 文字与图片、GGUF 原生模板推理 |
| Zivora 电脑端的 `server/openmuse/agent.py` | 在手机发起的会话中按需用 `consult_phone` 请求信息或操作，挂起并从原会话继续。可让已配对的 Cloud Computer 在自己的工作区执行 |
| [启动入口](tools/start-partner.py) | 本机服务端口 18876 和 18870。工作区在 `~/.zivora/phone-cloud/workspace`，个人电脑资料在 `~/.zivora/phone-demo`。首次连接用授权 USB 发起，手机确认。没有开公网隧道 |

## 做法与限制

- 参考 [GAgent 的长期记忆提炼入口](https://github.com/shenhao-stu/GAgent/blob/e9fb1ec18a83432fbc566602176f80b8fdd9ce48/app/src/main/assets/ga_runtime/gacore/ga.py#L513-L525)。这里给经验保留原始成功依据，允许用户修订或删除。模型自报完成、失败和受保护记录不能直接升级成技能。技能以可检索方法保存，不自动回放点击，没有更新模型权重。
- [LongMemEval-V2 的检索实现](https://github.com/xiaowu0162/LongMemEval-V2/blob/main/memory_modules/agentrunbook_r.py#L1222-L1243) 将不同来源分开检索。这里让模型按个人事实、操作经历、已验证做法或混合范围查询。查工作电脑已交付文件可用只读预览，不需要再启一个工作任务。手机上的记忆更新可以只替换已引用原句，保留同条记录里的其他信息。
- 参考 [ColBERT 的逐词匹配](https://github.com/stanford-futuredata/ColBERT/blob/main/colbert/modeling/colbert.py#L116-L157)，在 [BGE 原始隐状态](android/app/src/main/kotlin/com/phonework/grokbot/PersonalMemory.kt) 上算归一化词向量的平均 MaxSim。Mac 端 ONNX 小实验用 12 条构造记录、14 个手工问题，带检索指令的 CLS 首位命中 10 个，无前缀平均 MaxSim 命中 13 个。问题参与了选型，不能推算真实命中率。单问多目标时仍会漏召回。
- [DeepSeek 官方看图接口](https://api-docs.deepseek.com/zh-cn/guides/vision/) 用于需要颜色、位置和图表关系的提问。普通截图识字用手机 PP-OCRv5。看图确认页展示准备发送的内容，图片本轮使用，工具循环中可能重复传输。
- 本地「手机快读」只带本次选中材料，去掉工具和往期对话。Android 14 双核模拟器上，一次短通知冷启动约 67.8 秒，驻留后另一条更新约 21 秒。旧版完整工具上下文同一冷启动通知超过 170 秒仍在运行。只说明场景差异，不作为设备基准或严格加速比。

## 复现

手机补丁基于 `11c9d16292f76bcb259a54f4897fc80e7e18dc60`，电脑端补丁基于 `ceb6e65a7982c2d88fbdb3783504e4cf82d7ccfe`。如使用交付目录的补丁，请分别在这两个干净版本上执行 `git apply --check` 和 `git apply`。本机工作区已含改动。

按[现有 Android 构建流程](.github/workflows/build-apk.yml) 准备 Node、JDK、SDK 36、Build Tools 36.0.0、NDK 28.2.13676358 和 sherpa-onnx 1.13.8 AAR。该流程使用 Node 22 和 JDK 21。本次本机使用 Node 26 和 JDK 25。离线缓存缺少 Android Lint 依赖时，仅打包跳过了 lintVitalRelease。

```bash
npm ci
npm run cap:sync
bash tools/prepare-semantic.sh
bash tools/prepare-llama.sh
(cd android && bash gradlew -PzivoraDemo :app:assembleDebug :app:assembleRelease)
sdk="$ANDROID_HOME/build-tools/36.0.0"
"$sdk/apksigner" sign --v4-signing-enabled false --ks "$HOME/.android/debug.keystore" \
  --ks-key-alias androiddebugkey --ks-pass pass:android --key-pass pass:android \
  --out Zivora-轻量版.apk android/app/build/outputs/apk/release/app-release-unsigned.apk
bash tools/package-companion.sh /path/to/MiniCPM5-2B-Q4_K_M.gguf "$PWD/Zivora.apk"
```

最后一步可选，使用[指定版本的模型文件](https://huggingface.co/openbmb/MiniCPM5-2B-GGUF/tree/8ad02b786ab81e33d465e1c80562640c55ab2877)。[来源与许可](android/app/src/main/assets/LocalDesk-NOTICE.txt)已随 APK 分发。导入的独立模型优先于内置模型。可选 Qwen3.5 4B 文件只在 Mac 验过推理，尚未确认目标手机的时延和内存。

运行电脑服务需要已配置的 Zivora 环境、Cloud Computer 的 Python 依赖、`adb` 和自己的 DeepSeek 配置。可用 `PYTHON_BIN`、`ZIVORA_REPO`、`DEEPSEEK_API_KEY` 指定。进入两个 APK 所在目录运行 `python /path/to/phone-work/tools/start-partner.py --pair-usb`，再次运行时可省略参数。启动器只在安装包 SHA-256 与当前目录对应包一致时发送定向配对邀请。手动模式用 `--show-code`。
