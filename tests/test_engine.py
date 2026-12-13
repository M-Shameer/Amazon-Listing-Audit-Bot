"""Shared audit engine: one Chrome for several audits at once (no real browser)."""

import threading
import time
import unittest
from unittest import mock

from services import audit_engine
from modules.amazon_session import PROFILE_GATE


class FakeBrowser:
    starts = 0
    order = []

    def __init__(self):
        self.upcoming = []
        self.next_url = None
        self.auto_set_tried = False
        self.prompted = False

    def start(self):
        FakeBrowser.starts += 1

    def close(self):
        pass


def fake_read(browser, url, *args, **kwargs):
    FakeBrowser.order.append(url)
    time.sleep(0.01)
    return {"product_url": url, "overall_status": "NO RULE-BASED ISSUES FOUND", "errors": [],
            "_done": False, "content": {}, "content_display": {}, "design_check": {},
            "timings": {}, "buy_box": {}}


def fake_analyse(result, *args, **kwargs):
    result.pop("_done", None)
    time.sleep(0.02)
    result["analysed"] = True
    return result


def items(prefix, count):
    return [{"url": f"https://www.amazon.co.uk/dp/{prefix}{n:08d}", "asin": f"{prefix}{n:08d}"}
            for n in range(count)]


class EngineTests(unittest.TestCase):

    def setUp(self):
        audit_engine.reset_engine()
        FakeBrowser.starts = 0
        FakeBrowser.order = []
        self.patches = [
            mock.patch.object(audit_engine, "AmazonBrowser", FakeBrowser),
            mock.patch.object(audit_engine, "PAGE_GAP_SECONDS", 0),
            mock.patch.object(audit_engine, "MEDIUM_GAP_SECONDS", 0),
            mock.patch.object(audit_engine, "PACE_FILE", None),
            mock.patch.object(audit_engine, "read_product_page", fake_read),
            mock.patch.object(audit_engine, "analyse_product", fake_analyse),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        audit_engine.reset_engine()
        for patch in self.patches:
            patch.stop()

    def test_two_audits_share_one_chrome_and_take_turns(self):
        engine = audit_engine.get_engine()
        first = engine.submit(items("A1", 4))
        second = engine.submit(items("B1", 4))

        results_a = first.wait()
        results_b = second.wait()

        self.assertEqual(FakeBrowser.starts, 1)
        self.assertTrue(all(r["analysed"] for r in results_a + results_b))
        # Results come back in the order the products were given.
        self.assertEqual([r["asin"] for r in results_a], [i["asin"] for i in items("A1", 4)])
        # Turns alternate: B's first product is read before A's last.
        self.assertLess(FakeBrowser.order.index(items("B1", 4)[0]["url"]),
                        FakeBrowser.order.index(items("A1", 4)[3]["url"]))

    def test_other_tool_gets_the_profile(self):
        engine = audit_engine.get_engine()
        engine.submit(items("C1", 2)).wait()      # Chrome is now open and holds the profile

        got = []

        def other_tool():
            with PROFILE_GATE.exclusive(timeout=10):
                got.append(True)

        thread = threading.Thread(target=other_tool)
        thread.start()
        thread.join(timeout=10)

        self.assertEqual(got, [True])

        # The engine opens Chrome again for the next audit.
        engine.submit(items("D1", 1)).wait()
        self.assertEqual(FakeBrowser.starts, 2)

    def test_upcoming_products_are_loaded_ahead(self):
        engine = audit_engine.get_engine()
        with engine._lock:
            engine._batches.append(audit_engine.Batch(items("E1", 5), "x", None, False, False))
            self.assertEqual(len(engine._upcoming(3)), 3)


class SecurityCheckTests(unittest.TestCase):
    """Amazon's check is never bypassed: the user solves it, or the audit stops."""

    def setUp(self):
        audit_engine.reset_engine()
        self.reads = []

        def blocked_once(browser, url, *args, **kwargs):
            self.reads.append(url)
            if len(self.reads) == 1:
                return {"overall_status": "BLOCKED BY AMAZON", "errors": [], "_done": True}
            return fake_read(browser, url)

        self.patches = [
            mock.patch.object(audit_engine, "AmazonBrowser", FakeBrowser),
            mock.patch.object(audit_engine, "PAGE_GAP_SECONDS", 0),
            mock.patch.object(audit_engine, "MEDIUM_GAP_SECONDS", 0),
            mock.patch.object(audit_engine, "PACE_FILE", None),
            mock.patch.object(audit_engine, "SLOW_GAP_SECONDS", 0),
            mock.patch.object(audit_engine, "read_product_page", blocked_once),
            mock.patch.object(audit_engine, "analyse_product", fake_analyse),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        audit_engine.reset_engine()
        for patch in self.patches:
            patch.stop()

    def test_solved_by_user_then_continues(self):
        with mock.patch.object(audit_engine.AuditEngine, "_let_user_solve", return_value=True):
            results = audit_engine.get_engine().submit(items("F1", 3)).wait()
        self.assertEqual(len(self.reads), 4)          # the blocked product is read again
        self.assertTrue(all(r.get("analysed") for r in results))

    def test_not_solved_stops_at_once(self):
        with mock.patch.object(audit_engine.AuditEngine, "_let_user_solve", return_value=False):
            results = audit_engine.get_engine().submit(items("G1", 5)).wait()
        self.assertEqual(len(self.reads), 1)          # no more pages after the check
        self.assertTrue(all(r["overall_status"] == "BLOCKED BY AMAZON" for r in results))


class PaceTests(unittest.TestCase):

    def test_slows_after_a_check_and_speeds_up_again(self):
        pace = audit_engine.Pace(None)
        self.assertEqual((pace.gap(), pace.ahead()), (audit_engine.PAGE_GAP_SECONDS, 2))
        pace.security_check()
        self.assertEqual((pace.gap(), pace.ahead()), (audit_engine.MEDIUM_GAP_SECONDS, 1))
        pace.security_check()
        pace.security_check()
        self.assertEqual((pace.gap(), pace.ahead()), (audit_engine.SLOW_GAP_SECONDS, 0))
        for _ in range(audit_engine.CLEAN_PAGES_TO_SPEED_UP):
            pace.clean_page()
        self.assertEqual(pace.level, 1)

    def test_level_is_kept_for_today_only(self):
        import tempfile, json, os
        folder = tempfile.mkdtemp()
        file = os.path.join(folder, "pace.json")
        pace = audit_engine.Pace(file)
        pace.security_check()
        self.assertEqual(audit_engine.Pace(file).level, 1)          # survives a restart
        with open(file, "w") as handle:
            json.dump({"day": "2000-01-01", "level": 2}, handle)
        self.assertEqual(audit_engine.Pace(file).level, 0)          # a new day: normal speed


if __name__ == "__main__":
    unittest.main()
