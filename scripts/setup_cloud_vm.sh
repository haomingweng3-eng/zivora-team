#!/usr/bin/env bash
# Run from a trusted checkout on a dedicated Ubuntu VM.
set -euo pipefail
cd "$(dirname "$0")/.."
mode=${1:-all}
[[ $EUID == 0 && $# -le 1 && ($mode == all || $mode == device) ]] || {
  echo "Usage: sudo bash scripts/setup_cloud_vm.sh [all|device]" >&2; exit 2;
}
. /etc/os-release
[[ "$ID" == ubuntu && ($VERSION_ID == 22.04 || $VERSION_ID == 24.04) ]] || exit 2
case "$(dpkg --print-architecture)" in
  amd64) arch=x64 ;;
  arm64) arch=arm64 ;;
  *) echo "Requires amd64 or arm64" >&2; exit 2 ;;
esac
root=/opt/zivora
config=/etc/zivora
device_home=/var/lib/zivora-device
local_url=http://127.0.0.1:18875
if [[ -f $config/mode && $(cat "$config/mode") != "$mode" ]]; then
  echo "Existing deployment uses another mode. See docs/CLOUD_DEPLOY.md" >&2; exit 1
fi
install -d -m 755 "$root" "$config"
echo "$mode" > "$config/mode"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl python3-venv xz-utils xvfb openbox xdotool x11-utils \
  bubblewrap socat ripgrep fonts-noto-cjk fonts-noto-color-emoji
for user in zivora-device zivora-server; do
  if [[ $user == zivora-server && $mode == device ]]; then continue; fi
  id "$user" >/dev/null 2>&1 || useradd --system --create-home -d "/var/lib/$user" -s /usr/sbin/nologin "$user"
  chmod 700 "/var/lib/$user"
done

# Ubuntu 22.04 ships Python 3.10. Keep both runtimes private to this deployment.
python3 -m venv "$root/bootstrap"
"$root/bootstrap/bin/pip" install -q uv
export UV_PYTHON_INSTALL_DIR="$root/python"
uv="$root/bootstrap/bin/uv"
"$uv" python install 3.12
[[ -x $root/env/bin/python ]] || "$uv" venv --python 3.12 "$root/env"
py="$root/env/bin/python"
deps=(. Pillow playwright)
if [[ $mode == all ]]; then deps+=(-r server/requirements.txt openai cryptography); fi
"$uv" pip install --python "$py" "${deps[@]}"
export PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers
"$py" -m playwright install --with-deps chromium
if [[ ! -x $root/node/bin/node ]]; then
  version=$(curl -fsSL https://nodejs.org/dist/latest-v22.x/SHASUMS256.txt |
    sed -n "s/^.*  node-\(v22[.][0-9]*[.][0-9]*\)-linux-$arch[.]tar[.]xz$/\1/p")
  [[ $version =~ ^v22\.[0-9]+\.[0-9]+$ ]] || exit 1
  file=node-$version-linux-$arch.tar.xz
  (
    cd "$root"
    curl -fsSLO "https://nodejs.org/dist/$version/$file"
    curl -fsSL "https://nodejs.org/dist/$version/SHASUMS256.txt" | grep "  $file$" | sha256sum -c -
    mkdir -p node
    tar -xJf "$file" -C node --strip-components=1
  )
fi
export PATH="$root/node/bin:$root/env/bin:/usr/local/bin:/usr/bin:/bin"
npm install --prefix "$root/node" -g @anthropic-ai/sandbox-runtime
install -m 755 device/start-device.sh "$root/"
install -m 644 device/srt-settings.json "$root/"
unit() {
  local name=$1 owner=$2 command=$3 extra=${4:-} directory=${5:-$root}
  cat > "/etc/systemd/system/zivora-$name.service" <<UNIT
[Unit]
Description=Zivora $name
After=network-online.target
Wants=network-online.target
[Service]
User=$owner
WorkingDirectory=$directory
Environment=PATH=$PATH DISPLAY=:99 PLAYWRIGHT_BROWSERS_PATH=$PLAYWRIGHT_BROWSERS_PATH
$extra
UMask=0077
ExecStart=$command
Restart=always
RestartSec=5
[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable "zivora-$name.service"
  systemctl restart "zivora-$name.service"
}
unit display zivora-device '/usr/bin/Xvfb :99 -screen 0 1920x1080x24 -nolisten tcp'
unit wm zivora-device '/usr/bin/openbox'
if [[ $mode == all ]]; then
  install -d "$root/server" "$root/web"
  cp -R server/openmuse "$root/server/"
  install -m 644 server/main.py "$root/server/"
  cp -R web/. "$root/web/"
  # The bundled Grok renderer expects a session already present on the origin.
  cat > "$root/web/login.html" <<'HTML'
<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>登录 Zivora</title><style>body{font:16px system-ui;margin:15vh auto;width:min(90%,22rem)}input,button{font:inherit;padding:.7em;width:100%;box-sizing:border-box;margin:.4em 0}</style>
<h1>Zivora</h1><form><input type="email" placeholder="邮箱" required autocomplete="username">
<input type="password" placeholder="密码" required autocomplete="current-password"><button>登录</button></form><p></p>
<script>
document.querySelector('form').onsubmit=async e=>{
 e.preventDefault()
 const [email,password]=e.target.elements
 const result=await fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify({email:email.value,password:password.value})})
 password.value=''
 if(!result.ok){document.querySelector('p').textContent='登录失败，请检查账号或稍后重试';return}
 sessionStorage.setItem('orca.next.token',(await result.json()).token)
 location.replace('/grok/')
}
</script></html>
HTML
  if [[ ! -s $config/server.env ]]; then
    read -rsp "DeepSeek API key: " key; echo
    [[ $key =~ ^[a-zA-Z0-9._-]+$ ]] || exit 2
    (umask 077; cat > "$config/server.env" <<ENV
OPENMUSE_API_KEY=$key
OPENMUSE_MODEL_API=compatible
OPENMUSE_BASE_URL=https://api.deepseek.com/v1
OPENMUSE_MODEL=deepseek-v4-pro
OPENMUSE_WORKER_MODEL=deepseek-v4-pro
OPENMUSE_NODE=device
OPENMUSE_DEVICE_LOCATION=cloud
OPENMUSE_DEVICE_WORKSPACE=$device_home/OpenMuse/workspace
OPENMUSE_BROWSER_HEADLESS=false
OPENMUSE_WEB_DIR=$root/web
OPENMUSE_DATA_DIR=/var/lib/zivora-server
OPENMUSE_DEMO_OPEN=0
ENV
    )
    unset key
  fi
  unit server zivora-server "$py -m hypercorn main:app --bind 127.0.0.1:18875" \
    "EnvironmentFile=$config/server.env" "$root/server"
  curl -fsS --retry 20 --retry-connrefused --retry-delay 1 "$local_url/api/health"
  echo
fi

if [[ ! -s $device_home/.openmuse/device.json ]]; then
  install -d -m 700 -o zivora-device "$device_home/.openmuse"
  # Exchange the short-lived code without putting credentials in argv or logs.
  "$py" - "$mode" "$local_url" "$device_home/.openmuse/device.json" <<'PY'
import getpass, json, os, re, shutil, sys, urllib.error, urllib.request
mode, server, path = sys.argv[1:]
def post(route, data, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(server + "/api/" + route, json.dumps(data).encode(), headers)
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)
with open("/dev/tty") as tty:
    sys.stdin = tty
    if mode == "all":
        account = dict(email=input("Zivora email: "), password=getpass.getpass("Zivora password (8+): "))
        try:
            login = post("auth/register", account)
        except urllib.error.HTTPError as error:
            if error.code != 409:
                raise
            login = post("auth/login", account)
        token = login["token"]
        try:
            code = post("device/code", {}, token)["code"]
        finally:
            post("auth/logout", {}, token)
    else:
        server = input("Backend HTTPS origin: ").strip().rstrip("/")
        if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(:[0-9]+)?", server):
            sys.exit("Expected https://host[:port]")
        code = getpass.getpass("Six-digit device code: ").strip()
    data = post("device/claim", {"code":code})
    if mode == "all":
        data["url"] = "ws://127.0.0.1:18875/work_agent_sdk/nodes"
    elif not data["url"].startswith("wss://"):
        sys.exit("Set OPENMUSE_PUBLIC_URL on the backend and issue a new code")
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump(data, f)
    shutil.chown(path, user="zivora-device", group="zivora-device")
PY
fi
unit device zivora-device "$root/start-device.sh" "Environment=PYTHON=$py OPENMUSE_HEADLESS=1"
if [[ $mode == all ]]; then
  if [[ ! -x /usr/bin/cloudflared ]]; then
    curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg
    echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' > /etc/apt/sources.list.d/zivora-cloudflared.list
    apt-get update
    apt-get install -y cloudflared
  fi
  if [[ ! -s $config/tunnel.token ]]; then
    read -rsp "Cloudflare named tunnel token (empty keeps server local): " tunnel; echo
    if [[ -n $tunnel ]]; then (umask 077; printf '%s' "$tunnel" > "$config/tunnel.token"); fi
  fi
  if [[ -s $config/tunnel.token ]]; then
    unit tunnel nobody '/usr/bin/cloudflared tunnel --no-autoupdate run --token-file ${CREDENTIALS_DIRECTORY}/token' \
      "LoadCredential=token:$config/tunnel.token"
  fi
fi
sleep 3
systemctl is-active zivora-display zivora-wm zivora-device
if [[ $mode == all ]]; then
  systemctl is-active zivora-server
  if [[ -s $config/tunnel.token ]]; then systemctl is-active zivora-tunnel; fi
fi
echo "Check the signed-in /api/device response for online=true."
