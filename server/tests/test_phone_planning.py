import unittest
from unittest.mock import AsyncMock, Mock

import httpx
from fastapi import HTTPException

from openmuse.api.chats import _plan_phone_action


class PhonePlanningTest(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_rechecks_request_before_inference_and_delivery(self):
        client = Mock(post=AsyncMock(side_effect=[httpx.ReadTimeout("slow"), httpx.Response(200, json={"ok": True})]))
        check = AsyncMock()
        self.assertEqual(await _plan_phone_action(client, "test", [], [], check), {"ok": True})
        self.assertEqual(client.post.await_count, 2)
        self.assertEqual(check.await_count, 2)

    async def test_changed_request_during_timeout_stops_retry(self):
        client = Mock(post=AsyncMock(side_effect=httpx.ReadTimeout("slow")))
        with self.assertRaises(HTTPException) as caught:
            await _plan_phone_action(client, "test", [], [], AsyncMock(side_effect=HTTPException(409)))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(client.post.await_count, 1)
