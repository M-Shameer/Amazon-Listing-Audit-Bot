"""Saved Listings, stock filters and editing specification sets (v0.25)."""

import os
import tempfile
import unittest
from unittest import mock

from services import stock_check_service as stock
from services import spec_service


class SavedListingsTests(unittest.TestCase):

    def setUp(self):
        folder = tempfile.mkdtemp()
        self.patch = mock.patch.object(stock, "SAVED_LIST",
                                       stock.Path(os.path.join(folder, "list.csv")))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def test_edit_and_save(self):
        saved, problems = stock.save_listings([
            {"sku": "SATIN-PC", "variations": 2.0, "colours": 18, "total": None,
             "url": "https://www.amazon.co.uk/Satin/dp/B0ABCDEF12?th=1"},
            {"sku": "NO-LINK", "url": ""},
            {"sku": None, "url": None},
        ])
        self.assertEqual([item["sku"] for item in saved], ["SATIN-PC"])
        self.assertEqual(len(problems), 1)
        loaded, _ = stock.load_saved_list()
        self.assertEqual(loaded[0]["url"], "https://www.amazon.co.uk/dp/B0ABCDEF12")
        self.assertEqual(loaded[0]["variations"], 2)

    def test_add_new_listing_and_update_by_name(self):
        stock.add_listing("Duvet Stripe", "B0AAAAAAA1")
        stock.add_listing("Satin PC", "https://www.amazon.co.uk/dp/B0BBBBBBB1", colours=18)
        stock.add_listing("Duvet Stripe", "B0CCCCCCC1")          # same name: link updated
        loaded, _ = stock.load_saved_list()
        self.assertEqual(len(loaded), 2)
        duvet = next(item for item in loaded if item["sku"] == "Duvet Stripe")
        self.assertTrue(duvet["url"].endswith("B0CCCCCCC1"))
        with self.assertRaises(ValueError):
            stock.add_listing("", "B0AAAAAAA1")


class FilterTests(unittest.TestCase):

    def test_missing_and_buy_box_shown_first(self):
        issues = [{"Issue": name} for name in (
            stock.ISSUE_NOT_SHOWING, stock.ISSUE_COUNT, stock.ISSUE_NO_BUY_BOX,
            stock.ISSUE_OUT_OF_STOCK, stock.ISSUE_STAND_ALONE, stock.ISSUE_BUY_BOX_LOST)]
        shown = stock.filter_issues(issues, stock.DEFAULT_GROUPS)
        self.assertEqual([row["Issue"] for row in shown],
                         [stock.ISSUE_NOT_SHOWING, stock.ISSUE_COUNT, stock.ISSUE_NO_BUY_BOX])
        self.assertEqual(len(stock.filter_issues(issues, list(stock.ISSUE_GROUPS))), 6)
        self.assertEqual(stock.count_by_group(issues)["Missing"], 2)


class SpecEditTests(unittest.TestCase):

    def test_table_back_to_rows(self):
        table = [
            {"Product Type": "Duvet Cover Set", "Size": "Single", "Number of Items": 2.0,
             "Fabric Type": "Microfibre"},
            {"Product Type": "Duvet Cover Set", "Size": "King", "Number of Items": float("nan"),
             "Fabric Type": None},
            {"Product Type": None, "Size": None, "Number of Items": None, "Fabric Type": None},
            {"Product Type": "Duvet Cover Set", "Size": None, "Number of Items": 3,
             "Fabric Type": ""},
        ]
        data, problems = spec_service.table_to_data(table, ["Fitted Sheet Pocket Depth"])
        self.assertEqual(len(data["rows"]), 2)
        self.assertEqual(data["rows"][0]["values"]["Number of Items"], "2")
        self.assertEqual(data["rows"][1]["values"]["Number of Items"], "")
        self.assertIn("Fitted Sheet Pocket Depth", data["fields"])
        self.assertEqual(len(problems), 1)

    def test_update_saved_set_and_download(self):
        import sqlite3

        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row

        class Keep:
            """The same in-memory database for every call (close does nothing)."""
            def __getattr__(self, name):
                return getattr(connection, name)

            def close(self):
                pass

        with mock.patch.object(spec_service, "get_connection", lambda: Keep()):
            parsed = {"fields": ["Number of Items"], "errors": [], "rows": [
                {"product_type": "Duvet Cover Set", "size": "Single",
                 "values": {"Number of Items": "4"}}]}
            set_id = spec_service.save_spec_set("ES-DCS", "es.xlsx", parsed)

            table = spec_service.rows_as_table(spec_service.get_spec_set(set_id)["data"])
            table[0]["Number of Items"] = "2"                    # the correction
            spec_service.update_spec_set(set_id, table)

            saved = spec_service.get_spec_set(set_id)
            self.assertEqual(saved["data"]["rows"][0]["values"]["Number of Items"], "2")
            self.assertEqual(saved["name"], "ES-DCS")

            from openpyxl import load_workbook
            from io import BytesIO
            book = load_workbook(BytesIO(spec_service.spec_set_workbook(saved)))
            self.assertEqual(book.active["C2"].value, "2")
            # The downloaded file can be uploaded again as a template.
            self.assertFalse(spec_service.parse_template(spec_service.spec_set_workbook(saved))["errors"])


if __name__ == "__main__":
    unittest.main()
