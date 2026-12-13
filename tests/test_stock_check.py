"""Stock & Buy Box check (no browser)."""

import unittest
from unittest import mock

from services import audit_engine, stock_check_service as stock
from services.stock_check_service import (
    parse_list, template_csv, stand_alone, issues_for_sku, family_of,
    ISSUE_OUT_OF_STOCK, ISSUE_STAND_ALONE, ISSUE_NO_BUY_BOX, ISSUE_BUY_BOX_LOST,
    ISSUE_COUNT, ISSUE_NOT_SHOWING,
)


def family(colours, packs):
    rows, n = [], 0
    for pack in packs:
        for colour in colours:
            n += 1
            rows.append({"asin": f"B0{n:08d}", "colour": colour, "size": pack, "variation": pack})
    return rows


FAMILY = family(["Black", "Ivory", "Navy"], ["Pack of 2", "Pack of 4"])
ALL = [row["asin"] for row in FAMILY]


def page(asin, stock="IN STOCK", verdict="HELD BY YOUR SELLER", dotted=(), page_family=None,
         found=True, availability="In stock", seller="Me"):
    return {
        "asin": asin, "opened_asin": asin, "overall_status": "CHECKED", "errors": [],
        "page_found": found, "stock": stock, "dotted": list(dotted),
        "family": FAMILY if page_family is None else page_family,
        "buy_box": {"featured_offer_verdict": verdict, "availability": availability,
                    "seller": seller},
    }


SKU = {"sku": "SATIN-PC", "variations": 2, "colours": 3, "total": 6,
       "url": "https://www.amazon.co.uk/dp/B000000001"}


class ListTests(unittest.TestCase):

    def test_template_reads_back_without_the_example(self):
        skus, problems = parse_list("t.csv", template_csv())
        self.assertEqual(skus, [])

    def test_parse_rows_and_links(self):
        data = ("Parent SKU,Number of Variations,Number of Colours,Total Listings (optional),Listing Link\n"
                "SATIN-PC,2,18,35,https://www.amazon.co.uk/Satin/dp/B0ABCDEF12?th=1\n"
                "DUVET,4,10,,B0ZZZZZZZ1\n"
                "NOLINK,1,1,,\n").encode()
        skus, problems = parse_list("list.csv", data)
        self.assertEqual([s["sku"] for s in skus], ["SATIN-PC", "DUVET"])
        self.assertEqual(skus[0]["url"], "https://www.amazon.co.uk/dp/B0ABCDEF12")
        self.assertEqual((skus[0]["variations"], skus[0]["colours"], skus[0]["total"]), (2, 18, 35))
        self.assertIsNone(skus[1]["total"])
        self.assertEqual(len(problems), 1)

    def test_semicolon_csv_and_other_column_names(self):
        data = "SKU;Variations;Colors;Link\nA1;2;5;B0ABCDEF12\n".encode()
        skus, _ = parse_list("list.csv", data)
        self.assertEqual(skus[0]["colours"], 5)


class IssueTests(unittest.TestCase):

    def test_all_fine_gives_no_rows(self):
        results = [page(asin) for asin in ALL]
        self.assertEqual(issues_for_sku(SKU, results), [])

    def test_out_of_stock_and_buy_box(self):
        results = [page(asin) for asin in ALL]
        results[1] = page(ALL[1], stock="OUT OF STOCK", verdict="NO FEATURED OFFER",
                          availability="Currently unavailable.")
        results[2] = page(ALL[2], verdict="NO FEATURED OFFER")
        results[3] = page(ALL[3], verdict="HELD BY ANOTHER SELLER", seller="Other Ltd")
        issues = {(row["ASIN"], row["Issue"]) for row in issues_for_sku(SKU, results)}
        self.assertEqual(issues, {(ALL[1], ISSUE_OUT_OF_STOCK), (ALL[2], ISSUE_NO_BUY_BOX),
                                  (ALL[3], ISSUE_BUY_BOX_LOST)})

    def test_stand_alone_when_in_stock_siblings_show_dotted(self):
        results = [page(asin) for asin in ALL]
        # Black / Pack of 2 page: its siblings (same pack, same colour) show dotted.
        results[0] = page(ALL[0], dotted=[ALL[1], ALL[2], ALL[3]])
        rows = issues_for_sku(SKU, results)
        self.assertEqual([(r["ASIN"], r["Issue"]) for r in rows], [(ALL[0], ISSUE_STAND_ALONE)])
        self.assertEqual(rows[0]["Colour"], "Black")

    def test_stand_alone_when_page_lists_no_variations(self):
        results = [page(asin) for asin in ALL]
        results[4] = page(ALL[4], page_family=[FAMILY[4]])
        rows = issues_for_sku(SKU, results)
        self.assertEqual([(r["ASIN"], r["Issue"]) for r in rows], [(ALL[4], ISSUE_STAND_ALONE)])

    def test_really_out_of_stock_sibling_is_not_stand_alone(self):
        results = [page(asin) for asin in ALL]
        results[1] = page(ALL[1], stock="OUT OF STOCK", verdict="NO FEATURED OFFER",
                          availability="Currently unavailable.")
        results[0] = page(ALL[0], dotted=[ALL[1]])      # dotted because it IS out of stock
        issues = {(r["ASIN"], r["Issue"]) for r in issues_for_sku(SKU, results)}
        self.assertNotIn((ALL[0], ISSUE_STAND_ALONE), issues)

    def test_counts(self):
        sku = dict(SKU, colours=18, total=35)
        rows = issues_for_sku(sku, [page(asin) for asin in ALL])
        details = [r["Details"] for r in rows if r["Issue"] == ISSUE_COUNT]
        self.assertIn("Colours: 18 in your list, 3 on Amazon.", details)
        self.assertIn("Listings: 35 in your list, 6 on Amazon.", details)

    def test_page_not_showing(self):
        results = [page(asin) for asin in ALL]
        results[5] = page(ALL[5], found=False)
        rows = issues_for_sku(SKU, results)
        self.assertEqual([(r["ASIN"], r["Issue"]) for r in rows], [(ALL[5], ISSUE_NOT_SHOWING)])


class RunTests(unittest.TestCase):
    """The whole check through the shared engine with fake pages."""

    def setUp(self):
        audit_engine.reset_engine()
        self.opened = []

        class FakeBrowser:
            def __init__(self):
                self.upcoming, self.next_url = [], None
                self.auto_set_tried = self.prompted = False

            def start(self):
                pass

            def close(self):
                pass

        def fake_read(browser, url):
            asin = stock._asin_of_url(url)
            self.opened.append(asin)
            # B000000006 is only listed on its siblings' pages, not on the first page.
            page_family = FAMILY[:5] if asin == ALL[0] else FAMILY
            return page(asin, page_family=page_family,
                        verdict="NO FEATURED OFFER" if asin == ALL[5] else "HELD BY YOUR SELLER")

        self.patches = [
            mock.patch.object(audit_engine, "AmazonBrowser", FakeBrowser),
            mock.patch.object(audit_engine, "PAGE_GAP_SECONDS", 0),
            mock.patch.object(audit_engine, "MEDIUM_GAP_SECONDS", 0),
            mock.patch.object(audit_engine, "PACE_FILE", None),
            mock.patch.object(stock, "read_stock_page", fake_read),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        audit_engine.reset_engine()
        for patch in self.patches:
            patch.stop()

    def test_finds_every_listing_and_reports_only_problems(self):
        report = stock.run_stock_check([SKU])
        self.assertEqual(sorted(self.opened), ALL)               # each page once
        self.assertEqual(report["checked"], 6)
        self.assertEqual([(r["ASIN"], r["Issue"]) for r in report["issues"]],
                         [(ALL[5], ISSUE_NO_BUY_BOX)])


if __name__ == "__main__":
    unittest.main()


class PriceSuppressedTests(unittest.TestCase):
    """Amazon's 'Price higher than typical': in stock, but no Buy Box."""

    FACTS = {
        "purchase_area": ["Price higher than typical Learn more Add to List", "#desktop_buybox"],
        "price": ["", ""], "availability": ["", ""], "delivery": ["", ""],
        "other_offers": ["", ""], "seller": ["", ""], "dispatches_from": ["", ""],
        "add_to_basket": "", "buy_now": "", "see_all_buying_options": "",
        "suppressed_text": "Price higher than typical Amazon strives to offer customers high "
                           "quality pricing. We have recently seen better prices on Amazon",
    }

    class FakePage:
        def __init__(self, facts):
            self.facts = facts

        def evaluate(self, script, arg=None):
            return self.facts

    def read(self, facts):
        from modules.buybox_audit import read_buy_box_from_page
        return read_buy_box_from_page(self.FakePage(facts), {"verified": True}, "Me")

    def test_reported_as_no_buy_box_not_out_of_stock(self):
        buy_box = self.read(self.FACTS)
        self.assertEqual(buy_box["featured_offer_verdict"], "NO FEATURED OFFER")
        self.assertIn("PRICE HIGHER THAN TYPICAL", buy_box["buy_box_status"])
        self.assertEqual(stock.stock_state(buy_box), "IN STOCK")

    def test_issue_row_says_price(self):
        results = [page(asin) for asin in ALL]
        results[0]["buy_box"] = self.read(self.FACTS)
        rows = issues_for_sku(SKU, results)
        self.assertEqual([(r["ASIN"], r["Issue"]) for r in rows], [(ALL[0], ISSUE_NO_BUY_BOX)])
        self.assertIn("Price higher than typical", rows[0]["Details"])

    def test_normal_buy_box_read_in_one_call(self):
        facts = dict(self.FACTS, purchase_area=["£24.99 In stock Add to Basket", "#desktop_buybox"],
                     add_to_basket="#add-to-cart-button", seller=["Me", "#sellerProfileTriggerId"],
                     price=["£24.99", ".a-price .a-offscreen"], suppressed_text="In stock")
        buy_box = self.read(facts)
        self.assertEqual(buy_box["featured_offer_verdict"], "HELD BY YOUR SELLER")
