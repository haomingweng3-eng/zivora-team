"""Serve this checkout's UI against the existing, paired Zivora service."""
import asyncio
from pathlib import Path

from aiohttp import ClientConnectorError, ClientSession, ClientTimeout, DummyCookieJar, WSMsgType, web

ROOT = (Path(__file__).resolve().parents[1] / 'web').resolve()
HOST = '127.0.0.1'
PORT = 18978
UPSTREAM = 'http://127.0.0.1:18875'
HOP = {'host', 'connection', 'keep-alive', 'transfer-encoding', 'upgrade', 'proxy-connection'}


async def client(app):
    async with ClientSession(cookie_jar=DummyCookieJar(), auto_decompress=False,
                             timeout=ClientTimeout(total=None, sock_connect=5)) as session:
        app['client'] = session
        yield


async def relay(src, dest):
    async for message in src:
        if message.type == WSMsgType.BINARY:
            await dest.send_bytes(message.data)
        elif message.type == WSMsgType.TEXT:
            await dest.send_str(message.data)


async def serve(request):
    if request.host != f'{HOST}:{PORT}' or request.headers.get('Origin', f'http://{HOST}:{PORT}') != f'http://{HOST}:{PORT}':
        raise web.HTTPForbidden()
    if not request.path.startswith('/api/'):
        path = (ROOT / request.path.lstrip('/')).resolve()
        if path.is_dir():
            path = (path / 'index.html').resolve()
        if not path.is_relative_to(ROOT) or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={'Cache-Control': 'no-store'})

    session = request.app['client']
    url = UPSTREAM + request.raw_path
    try:
        if request.headers.get('Upgrade', '').lower() == 'websocket':
            async with session.ws_connect(url, max_msg_size=32 << 20) as remote:
                local = web.WebSocketResponse(max_msg_size=32 << 20)
                await local.prepare(request)
                tasks = [asyncio.create_task(relay(a,b)) for a,b in [(remote,local),(local,remote)]]
                try:
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                return local
        headers = {k:v for k,v in request.headers.items() if k.lower() not in HOP}
        async with session.request(request.method, url, headers=headers, allow_redirects=False,
                                   data=request.content if request.can_read_body else None) as remote:
            response = web.StreamResponse(status=remote.status)
            for k,v in remote.headers.items():
                if k.lower() not in HOP:
                    response.headers.add(k,v)
            await response.prepare(request)
            async for chunk in remote.content.iter_any():
                await response.write(chunk)
            return response
    except ClientConnectorError as error:
        raise web.HTTPBadGateway(text='工作服务未启动') from error


app = web.Application()
app.cleanup_ctx.append(client)
app.router.add_route('*', '/{path:.*}', serve)
web.run_app(app, host=HOST, port=PORT, access_log=None, handler_cancellation=True)
