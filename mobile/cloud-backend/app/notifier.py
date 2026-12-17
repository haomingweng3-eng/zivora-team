"""Opt-in offline alerts. Destination URLs are private Vault entries."""
import asyncio
from urllib.parse import urlsplit

import httpx


async def send_external(vault, title, body):
    text = title + "\n" + body
    channels = {
        "FEISHU_WEBHOOK": {"msg_type": "text", "content": {"text": text}},
        "DINGTALK_WEBHOOK": {"msgtype": "text", "text": {"content": text}},
        "WECOM_WEBHOOK": {"msgtype": "text", "text": {"content": text}},
        "BARK_URL": {"title": title, "body": body},
    }

    async def post(url, payload):
        try:
            if urlsplit(url).scheme != "https":
                return
            async with httpx.AsyncClient(timeout=4, trust_env=False) as client:
                await client.post(url, json=payload)
        except (httpx.HTTPError, ValueError):
            pass  # Phone replay is independent of webhook availability.

    await asyncio.gather(*(post(url, data) for key, data in channels.items()
                           if (url := vault.lookup(key))))
