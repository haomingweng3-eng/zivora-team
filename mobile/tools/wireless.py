"""Wireless entry to the running desktop. Only one-use pairing can issue a handset session."""
import asyncio, json, re, shutil, datetime, hashlib, ipaddress, os, ssl, subprocess, sys
from pathlib import Path
import aiohttp
from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

root = Path.home()/".zivora"/"wireless"

def find_cloudflared():
    command = shutil.which("cloudflared")
    if not command:
        raise SystemExit("未检测到 cloudflared，请先运行 brew install cloudflared，或改用 --private-network (Tailscale)。")
    return command


def extract_tunnel_url(line):
    match = re.search(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.trycloudflare\.com(?=$|[\s/|])", line, re.I)
    return match.group().lower() if match else None


def build_tunnel_hosts(tunnel_url):
    if extract_tunnel_url(tunnel_url) != tunnel_url.lower():
        raise ValueError("无效的 Cloudflare 隧道地址")
    hostname = tunnel_url.lower().removeprefix("https://")
    return {hostname, hostname + ":443"}


def validate_host_and_origin(host, origin, hosts):
    return host.lower() in hosts and (origin is None or origin == "https://" + host)


def publish_route(origin_port, mode, address):
    import fcntl
    announcement = (root / f"route-{origin_port}-{mode}").open("a+")
    fcntl.flock(announcement, fcntl.LOCK_EX | fcntl.LOCK_NB)
    announcement.seek(0)
    announcement.truncate()
    announcement.write(address)
    announcement.flush()
    return announcement


pem = serialization.Encoding.PEM
def keyfile(name):
    path = root/name
    if path.exists():
        return serialization.load_pem_private_key(path.read_bytes(),None)
    key = ec.generate_private_key(ec.SECP256R1())
    with path.open("xb") as out:
        os.chmod(path,0o600)
        out.write(key.private_bytes(pem,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    return key

def certificate():
    ca = keyfile("issuer.key")
    now = datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,"Zivora private desktop")])
    def base(key, days):
        return (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(days=1))
                .not_valid_after(now+datetime.timedelta(days=days)))
    # Keep the original trust anchor for installed builds. Use the same CA key and
    # subject so previously paired devices can validate the new server certificate.
    public = root/"issuer-v2.pem"
    if not public.exists():
        public.write_bytes(base(ca,3650).add_extension(x509.BasicConstraints(ca=True,path_length=0),True)
                           .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca.public_key()),False)
                           .add_extension(x509.KeyUsage(digital_signature=False,content_commitment=False,
                               key_encipherment=False,data_encipherment=False,key_agreement=False,
                               key_cert_sign=True,crl_sign=True,encipher_only=False,decipher_only=False),True)
                           .sign(ca,hashes.SHA256()).public_bytes(pem))
    leaf = keyfile("server.key")
    names = [x509.DNSName(host),x509.IPAddress(ipaddress.ip_address(ip)),x509.IPAddress(ipaddress.ip_address("10.0.2.2"))]
    cert = x509.CertificateBuilder()
    cert = (cert.subject_name(x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,host)]))
            .issuer_name(name).public_key(leaf.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-datetime.timedelta(days=1)).not_valid_after(now+datetime.timedelta(days=120))
            .add_extension(x509.SubjectAlternativeName(names),False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key()),False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf.public_key()),False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),False)
            .add_extension(x509.BasicConstraints(ca=False,path_length=None),True)
            .sign(ca,hashes.SHA256()))
    (root/"server.pem").write_bytes(cert.public_bytes(pem))
    return public

def prepare_android(public):
    res = Path(__file__).resolve().parents[1]/"android/app/src/main/res"
    (res/"raw").mkdir(exist_ok=True)
    (res/"raw/zivora_desktop.pem").write_bytes(public.read_bytes())
    (res/"xml/network_security_config.xml").write_text(f"""<?xml version="1.0" encoding="utf-8"?>
<network-security-config>
    <base-config cleartextTrafficPermitted="true" />
    <domain-config cleartextTrafficPermitted="false">
        <domain>{host}</domain><domain>{ip}</domain><domain>10.0.2.2</domain>
        <trust-anchors><certificates src="@raw/zivora_desktop"/></trust-anchors>
    </domain-config>
</network-security-config>
""")

async def relay_ws(request, url, headers):
    async with client.ws_connect(url, headers=headers, max_msg_size=32<<20) as upstream:
        ws = web.WebSocketResponse(max_msg_size=32<<20)
        await ws.prepare(request)
        async def pump(src,dst):
            async for msg in src:
                if msg.type == aiohttp.WSMsgType.BINARY: await dst.send_bytes(msg.data)
                elif msg.type == aiohttp.WSMsgType.TEXT: await dst.send_str(msg.data)
        jobs=[asyncio.create_task(pump(a,b)) for a,b in [(ws,upstream),(upstream,ws)]]
        try:
            await asyncio.wait(jobs,return_when=asyncio.FIRST_COMPLETED)
        finally:
            # aiohttp cancels handlers on disconnect, including during wait().
            for job in jobs:
                if not job.done():
                    job.cancel()
            await asyncio.gather(*jobs,return_exceptions=True)
            await ws.close()
        return ws

def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

async def handle(request):
    if not validate_host_and_origin(request.host, request.headers.get("Origin"), hosts):
        raise web.HTTPForbidden()
    path=request.path
    if path == "/api/wireless-pair" and request.method=="POST":
        body=await request.json()
        supplied=body.get("code") if isinstance(body, dict) else None
        if not isinstance(supplied,str) or not re.fullmatch(r"[0-9]{9}",supplied):
            raise web.HTTPBadRequest()
        async with client.post(origin+"/api/auth/handset-claim",json={"code":supplied},allow_redirects=False) as result:
            if result.status==429: raise web.HTTPTooManyRequests()
            if result.status==403: raise web.HTTPForbidden()
            if result.status!=200: raise web.HTTPServiceUnavailable()
            login=await result.json()
            with grants.open("a") as out: print(digest(login["token"]),file=out)
            return web.json_response(login,headers={"Cache-Control":"no-store"})
    if not path.startswith("/api/") and not path.startswith("/grok/"): raise web.HTTPNotFound()
    if any(s in (".","..") for s in path.split("/")) or "\\" in path or "%" in path: raise web.HTTPBadRequest()
    if path.startswith("/grok/"):
        if request.method not in ("GET","HEAD"): raise web.HTTPForbidden()
    else:
        if path.startswith("/api/auth/") and path!="/api/auth/logout": raise web.HTTPForbidden()
        auth=request.headers.get("Authorization","").removeprefix("Bearer ") or request.query.get("token","")
        if not auth or not grants.exists() or digest(auth) not in grants.read_text().splitlines(): raise web.HTTPUnauthorized()
    headers={k:v for k,v in request.headers.items() if k.lower() in {
        "authorization","content-type","range","if-none-match","last-event-id","x-zivora-phone","accept"}}
    url=origin+request.raw_path
    if path=="/api/control" and request.headers.get("Upgrade","").lower()=="websocket":
        return await relay_ws(request,url,headers)
    body=request.content if request.can_read_body else None
    async with client.request(request.method,url,headers=headers,data=body,allow_redirects=False) as src:
        response=web.StreamResponse(status=src.status,headers={k:v for k,v in src.headers.items()
            if k.lower() not in {"transfer-encoding","connection","keep-alive","set-cookie","content-encoding","content-length"}})
        await response.prepare(request)
        async for block in src.content.iter_any():
            try:
                await response.write(block)
            except ConnectionResetError:
                # Switching chats closes the old downstream stream. Exit the upstream
                # context immediately, but never swallow errors reading the desktop.
                if request.transport is not None and not request.transport.is_closing():
                    raise
                response.force_close()
                break
        return response

async def lifetime(app):
    global client
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None,sock_connect=6),
                                    cookie_jar=aiohttp.DummyCookieJar()) as client:
        yield

def private_endpoint():
    command = shutil.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    if not Path(command).is_file():
        raise SystemExit("跨网络连接需要在电脑和手机安装 Tailscale 并加入同一个私人网络。https://tailscale.com/download")
    info = json.loads(subprocess.check_output([command,"status","--json"],timeout=10))
    name = info.get("Self",{}).get("DNSName","").lower().rstrip(".")
    if info.get("BackendState") != "Running" or not re.fullmatch(r"[a-z0-9.-]+\.ts\.net",name):
        raise SystemExit("请先登录 Tailscale，连接私人网络并启用 MagicDNS。")
    return command, name + ":8443"


if __name__=="__main__":
    mesh = "--private-network" in sys.argv
    tunnel = "--tunnel" in sys.argv
    if mesh and tunnel:
        raise SystemExit("--private-network 和 --tunnel 只能选择一种。")
    if tunnel:
        command = find_cloudflared()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (mesh or tunnel):
        host = subprocess.check_output(["scutil","--get","LocalHostName"],text=True).strip()+".local"
        ip = os.environ.get("ZIVORA_LAN_IP") or subprocess.check_output(["ipconfig","getifaddr","en0"],text=True).strip()
        if not ipaddress.ip_address(ip).is_private:
            raise SystemExit("请连接私人 Wi-Fi")
        public = certificate()
        if "--prepare" in sys.argv:
            prepare_android(public)
            sys.exit()
    origin_port = int(next(arg for arg in sys.argv[1:] if not arg.startswith("--")))
    origin = f"http://127.0.0.1:{origin_port}"
    grants = root / f"paired-{origin_port}"
    relay = announcement = None
    if tunnel:
        hosts = set()
        bind = "127.0.0.1"
        port = int(os.environ.get("ZIVORA_TUNNEL_PORT", "18889"))
        tls = None
    elif mesh:
        command,endpoint=private_endpoint()
        hosts={endpoint}
        bind="127.0.0.1"
        port=int(os.environ.get("ZIVORA_PRIVATE_PORT","18889"))
        tls=None
    else:
        port=int(os.environ.get("ZIVORA_LAN_PORT","18879"))
        bind=os.environ.get("ZIVORA_LAN_BIND",ip)
        hosts={f"{h}:{port}" for h in (host.lower(),ip,"10.0.2.2")}
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(root/"server.pem", root/"server.key")
    app=web.Application(client_max_size=4096)
    app.cleanup_ctx.append(lifetime)
    app.router.add_route("*","/{rest:.*}",handle)
    async def monitor():
        while relay.poll() is None:
            await asyncio.sleep(1)
        raise web.GracefulExit()

    async def run_tunnel():
        global announcement
        proc = await asyncio.create_subprocess_exec(
            command, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            # Continue draining logs after discovery so the child cannot block on a full pipe.
            async for raw in proc.stdout:
                if announcement is None:
                    url = extract_tunnel_url(raw.decode(errors="replace"))
                    if url:
                        hosts.update(build_tunnel_hosts(url))
                        announcement = publish_route(origin_port, "tunnel", url)
                        print(f"手机配对地址 {url}   在电脑端 Zivora 点「连接手机」生成配对码", flush=True)
            print(f"cloudflared 已退出（{await proc.wait()}），请检查网络连接。", file=sys.stderr)
        finally:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 5)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()

    def tunnel_finished(task):
        if not task.cancelled():
            if task.exception():
                print(f"隧道启动失败：{task.exception()}", file=sys.stderr)
            raise web.GracefulExit()

    def ready(_):
        global relay,monitor_task,announcement
        if tunnel:
            monitor_task = asyncio.create_task(run_tunnel())
            monitor_task.add_done_callback(tunnel_finished)
            return
        if mesh:
            # End TLS inside the private network and preserve HTTP Host, SSE and WS.
            relay=subprocess.Popen([command,"serve","--tls-terminated-tcp=8443",f"tcp://127.0.0.1:{port}"])
            monitor_task=asyncio.create_task(monitor())
            print(f"私人网络服务启动中，请等待 Tailscale 确认可用。手机地址 {endpoint}   在电脑端 Zivora 点「连接手机」生成配对码",flush=True)
        elif bind in ("localhost", "::1") or bind.startswith("127."):
            print(f"仅监听本机 {bind}:{port}，未开放局域网连接。", flush=True)
        else:
            print(f"无线连接  {host.lower()}:{port}  或  {ip}:{port}   在电脑端 Zivora 点「连接手机」生成配对码",flush=True)
        # Publish only externally bound routes. The kernel releases the lock even
        # after a crash, so the desktop never advertises a dead gateway on restart.
        if mesh or bind == ip:
            announcement = publish_route(origin_port, "private" if mesh else "lan",
                                         endpoint if mesh else f"{host.lower()}:{port}")

    try:
        web.run_app(app,host=bind,port=port,ssl_context=tls,print=ready,
                    access_log=None,handler_cancellation=True,shutdown_timeout=2)
    finally:
        if announcement:
            announcement.close()
        if relay and relay.poll() is None:
            relay.terminate()
            relay.wait(timeout=5)
