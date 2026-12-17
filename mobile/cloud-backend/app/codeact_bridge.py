"""Per-invocation, loopback-only RPC. No general tool dispatch or forwarded credentials."""
import asyncio
import contextlib
import json
import secrets
from .outcomes import bundled

from .orchestration import READ_NAMES


@contextlib.asynccontextmanager
async def read_bridge(executor, run_id, thread_id, bot_id, sources=None):
    secret = secrets.token_urlsafe(32)
    handlers = set()
    capacity = asyncio.Semaphore(10)

    async def handle(reader, writer):
        task = asyncio.current_task()
        handlers.add(task)
        status, value = 403, {"error": "只允许本轮已启用的只读工具"}
        try:
            async with asyncio.timeout(5):
                request = await reader.readuntil(b"\r\n\r\n")
                first, *lines = request.decode("ascii").split("\r\n")
                headers = {k.lower(): v.strip() for line in lines if line for k,v in [line.split(":",1)]}
                if first != "POST /read HTTP/1.1" or not secrets.compare_digest(
                        headers.get("authorization", ""), "Bearer " + secret):
                    raise PermissionError()
                size = int(headers["content-length"])
                if not 1 <= size <= 65536:
                    raise ValueError()
                msg = json.loads(await reader.readexactly(size))
            name, args = msg["name"], msg["args"]
            if not isinstance(args, dict) or name not in READ_NAMES | {"read_document", "list_workspace"}:
                raise PermissionError()
            if name.startswith("mcp__"):
                sid = name.split("__")[1]
                server = executor.mcp_hub.get_server(sid)
                if not bundled(server,sid):
                    raise PermissionError()
            async with capacity, asyncio.timeout(45):
                result = await executor.execute(name, args, run_id=run_id, thread_id=thread_id, bot_id=bot_id)
            value = executor.db.vault.clean(result)
            if sources is not None and name.startswith("mcp__") and result.get("ok") and name not in sources:
                sources.append(name)
            status = 200
        except PermissionError:
            pass
        except Exception as exc:
            if type(exc).__name__ != "ApprovalRequired":
                status, value = 400, {"error": type(exc).__name__}
        finally:
            try:
                body = json.dumps(value, ensure_ascii=False).encode()
                writer.write(f"HTTP/1.1 {status} Result\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()+body)
                with contextlib.suppress(OSError, TimeoutError):
                    await asyncio.wait_for(writer.drain(), 2)
            finally:
                writer.close()
                handlers.discard(task)

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield {"GB_PORT": str(server.sockets[0].getsockname()[1]), "GB_AUTH":secret}
    finally:
        server.close()
        await server.wait_closed()
        for task in list(handlers):
            task.cancel()
        await asyncio.gather(*handlers, return_exceptions=True)
