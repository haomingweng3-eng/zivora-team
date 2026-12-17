import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from openmuse.db import Database


class HandsetPairingTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Database(Path(folder.name) / "pairing.db")
        self.addCleanup(self.db.close)
        self.a = self.db.create_user("a@example.test", "A", "unused").id
        self.b = self.db.create_user("b@example.test", "B", "unused").id
        self.db.add_token("issuer-a", self.a)
        self.db.add_token("issuer-b", self.b)

    def test_one_claim_per_code_and_owner(self):
        old = self.db.issue_handset_code(self.a, "issuer-a")
        other = self.db.issue_handset_code(self.b, "issuer-b")
        fresh = self.db.issue_handset_code(self.a, "issuer-a")
        self.assertIsNone(self.db.claim_handset_code(old))
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(self.db.claim_handset_code, [fresh, fresh]), [self.a, None])
        self.assertEqual(self.db.claim_handset_code(other), self.b)

    def test_expiry_logout_and_workspace_pairing(self):
        self.db.set_pairing_code(self.a, "workspace", 10**10)
        code = self.db.issue_handset_code(self.a, "issuer-a")
        with patch("openmuse.db.time.time", return_value=10**10):
            self.assertIsNone(self.db.claim_handset_code(code))
        self.db.delete_token("issuer-a")
        self.assertIsNone(self.db.claim_handset_code(code))
        self.assertEqual(self.db.take_pairing_code("workspace"), self.a)
