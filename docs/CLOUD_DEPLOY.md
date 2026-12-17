# 在 Ubuntu 云主机部署 Zivora

使用独立的 Ubuntu 22.04 或 24.04 VM，建议 4 vCPU、8 GB 内存、至少 25 GB 可用磁盘，支持 amd64 和 arm64。准备 systemd、sudo、可用的用户命名空间和出站网络。只向管理地址开放 SSH。无需开放 18875、5900、6080 或 X11。租机、模型调用和流量按服务商计费。

从统一仓库根目录把受信任的代码传到 VM。以下命令只传部署所需内容，排除本地环境和运行数据。请替换 SSH 地址。

```bash
ssh ubuntu@vm 'mkdir -p ~/Zivora'
tar --exclude='__pycache__' --exclude='.env*' -czf - \
  pyproject.toml README.md work_agent_sdk server/main.py server/openmuse \
  server/requirements.txt web device scripts/setup_cloud_vm.sh |
  ssh ubuntu@vm 'tar -xzf - -C ~/Zivora'
ssh -t ubuntu@vm
cd ~/Zivora
```

## 全天运行后端和工作电脑

1. 在 Cloudflare 创建远程管理的命名隧道，将专用主机名路由到 `http://127.0.0.1:18875`。先用 Access 或来源 IP 白名单限制整个站点，尤其要阻止公网自由注册和调用模型。手机原生请求无法交互完成 Access 浏览器挑战，可使用受控网络的出口 IP 白名单。不要把令牌发到聊天里。使用[命名隧道令牌文件](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/run-parameters/#token-file)，[临时隧道不支持 SSE](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/)。
2. 在 VM 上执行 `sudo bash scripts/setup_cloud_vm.sh all`。按提示输入 DeepSeek 密钥、Zivora 邮箱、至少八位的独立强密码和隧道令牌。留空令牌可先在回环地址验收，之后重跑补齐。安装器创建或登录账户，申请一次性配对码，兑换后通过本机 WebSocket 连接设备。默认关闭免密演示登录。
3. 打开 `https://你的域名/login.html` 登录，进入 `/grok/`。手机使用相同 HTTPS 地址和账户。若需生成外部链接，将 `OPENMUSE_PUBLIC_URL=https://你的域名` 写入 `/etc/zivora/server.env`，重启后端。已配对的同机设备仍走回环。
4. 服务随系统启动。后端使用单进程 Hypercorn，设备以独立账户运行仓库内的 `device/start-device.sh` 和 `work_agent_sdk.cli device`，在 Xvfb 的 `:99` 上使用 Openbox 和 [Playwright Chromium](https://playwright.dev/python/docs/browsers)。无需运行 Mac 的 `start_screen.sh`。

## 只把云主机作为现有后端的工作电脑

此模式不部署后端和入站隧道。已有后端须使用 `OPENMUSE_NODE=device`，设置 `OPENMUSE_PUBLIC_URL=https://你的域名`，保证 VM 能访问 HTTPS 和 `wss://你的域名/work_agent_sdk/nodes`。请将 `OPENMUSE_DEVICE_WORKSPACE` 设为 `~/OpenMuse/workspace` 或设备账户可写的独立目录。先确认目标账号，重新配对会改变该账号的工作电脑。

1. 在 VM 上运行 `sudo bash scripts/setup_cloud_vm.sh device`，等安装完成并提示输入地址后再申请配对码。
2. 在已有后端的电脑设置中申请六位码，或在已登录的同源 Zivora 网页控制台运行下列代码。配对码十分钟有效，只能使用一次。

```js
const response = await fetch('/api/device/code', {
  method: 'POST', headers: {Authorization: 'Bearer ' + sessionStorage.getItem('orca.next.token')}
})
if (response.ok) console.log((await response.json()).code)
```

3. 在 VM 输入 HTTPS 根地址和六位码。安装器向 `POST /api/device/claim` 提交 `{"code":"六位码"}`，将返回的设备名、令牌、WebSocket 地址和工作区写入 `/var/lib/zivora-device/.openmuse/device.json`，权限为 0600。无需复制用户令牌。配对失败或码过期时重新申请并重跑。

## 验收与维护

```bash
sudo systemctl status zivora-device zivora-display zivora-wm --no-pager
sudo journalctl -u zivora-device -n 40 --no-pager
# 仅 all 模式
curl -fsS http://127.0.0.1:18875/api/health
sudo journalctl -u zivora-server -u zivora-tunnel -n 40 --no-pager
```

在已登录的网页检查 `GET /api/device` 返回的 `online` 和 `capabilities`，再用一次真实浏览器任务核对页面与回执。进程存活仅证明已启动。若设备离线，先检查 WebSocket 地址、隧道路由及访问策略。若命令执行失败，核对宿主的 bubblewrap、AppArmor 和用户命名空间支持，保留沙箱。若手机回退轮询，检查代理是否缓冲 `text/event-stream`。

重跑同一模式会重装依赖、重启服务并复用配置。升级前备份 `/etc/zivora`、`/var/lib/zivora-server` 和 `/var/lib/zivora-device`，保护其中的密钥和浏览器会话。更换工作电脑时先在账户中解除配对，停止旧设备服务，再将旧设备配置移到仅管理员可读的备份位置。切换部署模式请用独立 VM，避免误用旧账户。
