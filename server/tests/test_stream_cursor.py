import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from work_agent_sdk.events import QueueChanged

from openmuse.api.chats import router
from openmuse.auth import issue_token
from openmuse.db import Database
from openmuse.state import AppState, set_app_state


def parse_sse(text):
    items = []
    for block in text.strip().split("\n\n"):
        if not block or block.startswith(":"):
            continue
        event_id = None
        data = None
        for line in block.splitlines():
            if line.startswith("id: "):
                event_id = int(line[4:])
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        items.append((event_id, data))
    return items


class FakeRelay:
    def __init__(self, seq):
        self.seq = seq

    def last_seq(self, chat_id):
        return self.seq


class FakeSession:
    def __init__(self, chat_id, stored):
        self.id = self.chat_id = chat_id
        self.stored = stored
        self.calls = []

    async def history(self):
        return []

    async def children(self):
        return []

    async def pending(self):
        return []

    async def info(self):
        return SimpleNamespace(activity="idle", queued=0, metadata={})

    async def events(self, *, after=0, snapshot=False, children=False, live=True):
        self.calls.append({"after": after, "snapshot": snapshot})
        for seq, event in self.stored:
            if seq > after:
                yield event


class StreamCursorTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        self.db = Database(directory / "openmuse.db")
        self.addCleanup(self.db.close)
        self.user = self.db.create_user("stream@example.test", "Stream", "unused")
        self.chat = self.db.add_chat("chat-stream", self.user.id, "Stream")
        events = [(seq, QueueChanged(session_id=self.chat.id, seq=seq, items=[{}] * seq))
                  for seq in range(1, 6)]
        self.session = FakeSession(self.chat.id, events)
        state = AppState(SimpleNamespace(data_dir=directory, database=directory / "openmuse.db"), self.db)
        self.relay = state.relay = FakeRelay(3)

        async def session_for(chat_id):
            return self.session

        state.runner = SimpleNamespace(session=session_for)
        app = FastAPI()
        app.include_router(router)
        set_app_state(state)
        self.addCleanup(set_app_state, None)
        self.client = TestClient(app)
        self.client.headers["Authorization"] = f"Bearer {issue_token(self.user)}"

    def stream(self, **kwargs):
        response = self.client.get(f"/api/chats/{self.chat.id}/stream", **kwargs)
        self.assertEqual(response.status_code, 200)
        return parse_sse(response.text)

    def test_uncaptioned_document_keeps_receipt_in_history_and_stream(self):
        from unittest.mock import AsyncMock
        from openmuse import ui
        from work_agent_sdk.core.messages import UserMessage

        files = [{"id": "up_example", "name": "清单.txt", "mime": "text/plain", "size": 20}]
        message = UserMessage(text=ui.FILES_PREFIX + json.dumps(files), client_message_id="a" * 32)
        self.session.history = AsyncMock(return_value=[message])
        response = self.client.get(f"/api/chats/{self.chat.id}/messages")
        self.assertEqual(response.status_code, 200)
        stored, = response.json()["messages"]
        live = ui.Converter().message(message)
        self.assertEqual(stored["text"], "")
        for record in (stored, live):
            self.assertEqual(record["files"], files)
            self.assertEqual(record["client_message_id"], message.client_message_id)

    def test_fresh_connection_snapshots_then_streams_after_relay_seq(self):
        items = self.stream()
        self.assertEqual(items[0][0], items[0][1]["seq"])
        self.assertEqual(items[0][1]["type"], "snapshot")
        self.assertEqual([event_id for event_id, _ in items[1:]], [4, 5])
        self.assertEqual(self.session.calls[-1], {"after": 3, "snapshot": True})

    def test_reconnect_after_query_cursor_replays_only_missed_events(self):
        self.relay.seq = 5
        items = self.stream(params={"after": 4})
        self.assertEqual([event_id for event_id, _ in items], [5])
        self.assertEqual(items[0][1]["type"], "queue")
        self.assertEqual(self.session.calls[-1], {"after": 4, "snapshot": False})

    def test_last_event_id_header_wins_and_suppresses_duplicate_snapshot(self):
        items = self.stream(headers={"Last-Event-ID": "2"}, params={"after": 4})
        self.assertEqual([event_id for event_id, _ in items], [3, 4, 5])
        self.assertNotIn("snapshot", [data["type"] for _, data in items])
        self.assertEqual(self.session.calls[-1], {"after": 2, "snapshot": False})

    def test_idle_snapshot_supplies_browser_resume_id_without_rebuilding_history(self):
        from unittest.mock import AsyncMock, patch
        from openmuse import ui
        self.relay.seq = 5
        initial, = self.stream()
        self.assertEqual(initial[0], 5)
        self.session.history = AsyncMock(return_value=[SimpleNamespace(role="user")])
        with patch.object(ui.Converter, "message", side_effect=AssertionError("unexpected rebuild")):
            self.assertEqual(self.stream(headers={"Last-Event-ID": str(initial[0])}), [])

    def test_reconnect_from_latest_cursor_is_empty_not_a_snapshot(self):
        self.relay.seq = 5
        self.assertEqual(self.stream(params={"after": 5}), [])

    def test_ahead_of_relay_requires_fresh_snapshot(self):
        items = self.stream(params={"after": 5})
        self.assertEqual(items[0][1]["type"], "snapshot")
        self.assertEqual([event_id for event_id, _ in items[1:]], [4, 5])

    def test_invalid_cursor_falls_back_to_fresh_snapshot(self):
        items = self.stream(params={"after": -1})
        self.assertEqual(items[0][1]["type"], "snapshot")
        self.assertEqual([event_id for event_id, _ in items[1:]], [4, 5])


if __name__ == "__main__":
    unittest.main()
