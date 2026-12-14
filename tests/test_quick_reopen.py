from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from hosts.python.quick_reopen import QuickReopen, reopen_key


class QuickReopenTests(unittest.TestCase):
    def test_keys_isolate_profiles_and_frontends(self):
        with TemporaryDirectory() as root:
            root = Path(root)
            library = root / "JadeView.dll"
            front = root / "web"
            a = reopen_key(root / "profile", library, front, None)
            self.assertEqual(a, reopen_key(root / "profile", library, front, None))
            self.assertNotEqual(a, reopen_key(root / "other", library, front, None))
            self.assertNotEqual(a, reopen_key(root / "profile", library, front, ""))

    @unittest.skipUnless(os.name == "nt", "uses Windows named events")
    def test_only_parked_owner_accepts_reopen(self):
        key = uuid4().hex
        owner, activator = QuickReopen(key), QuickReopen(key)
        other = QuickReopen(uuid4().hex)
        try:
            self.assertFalse(activator.activate_existing())
            self.assertTrue(owner.park())
            self.assertFalse(other.activate_existing())
            self.assertFalse(activator.park())
            with ThreadPoolExecutor(max_workers=1) as launch:
                accepted = launch.submit(activator.activate_existing)
                self.assertTrue(owner.wait())
                owner.confirm()
                self.assertTrue(accepted.result(2))
            owner.close()
            self.assertFalse(activator.activate_existing())
        finally:
            owner.close()
            activator.close()
            other.close()
