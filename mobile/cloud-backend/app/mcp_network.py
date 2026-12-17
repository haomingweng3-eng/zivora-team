"""Bounded retries for the built-in, read-only information providers."""
import asyncio
from contextlib import AsyncExitStack
from functools import wraps

import httpx


class LookupClient:
    """Prefer OS/environment routing. Keep the working route for dependent requests."""
    def __init__(self, *, direct_first=False, **options):
        self.options = options
        self.preferred = not direct_first
        self.stack = AsyncExitStack()
        self.clients = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.stack.aclose()

    async def _client(self, trust_env):
        if trust_env not in self.clients:
            try:
                client = httpx.AsyncClient(trust_env=trust_env, timeout=httpx.Timeout(13, connect=4), **self.options)
            except (ImportError, ValueError) as exc:
                raise httpx.ProxyError("代理配置不可用") from exc
            self.clients[trust_env] = await self.stack.enter_async_context(client)
        return self.clients[trust_env]

    async def lookup(self, method, url, **kwargs):
        for route in (self.preferred, not self.preferred):
            try:
                client = await self._client(route)
                async with asyncio.timeout(14):
                    response = await client.request(method, url, **kwargs)
                self.preferred = route
                return response
            except (httpx.TransportError, TimeoutError):
                continue
        raise httpx.ConnectError("联网查询失败，请检查网络或系统代理后重试") from None

    async def get(self, url, **kwargs):
        return await self.lookup("GET", url, **kwargs)

    async def post(self, url, **kwargs):
        # Only the search providers use POST. Never use this for write actions.
        return await self.lookup("POST", url, **kwargs)


def network_limit(fn):
    @wraps(fn)
    async def limited(*args, **kwargs):
        try:
            async with asyncio.timeout(29):
                return await fn(*args, **kwargs)
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(f"数据源返回 HTTP {exc.response.status_code}，请稍后重试或切换来源") from None
        except (httpx.HTTPError, TimeoutError):
            raise RuntimeError("联网查询不可用，请检查网络或系统代理后重试") from None
        except (KeyError, TypeError):
            raise RuntimeError("数据源格式已变化，请稍后再试或换用浏览器") from None
    return limited
