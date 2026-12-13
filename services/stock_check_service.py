"""
Stock & Buy Box check (version 0.23).

A quick check, NOT a full listing audit. For each parent SKU in the
user's list (SKU, number of variations, number of colours, one listing
link) it finds every child ASIN from the listing's own variation table
and opens each child page ONCE to see:

1. Is the detail page showing?            (not "page not found")
2. Is it in stock?                        (not "Currently unavailable")
3. Is it STAND-ALONE?                     (Amazon glitch: this listing
   shows, but its in-stock siblings show dotted / unavailable on its
   page, or are missing from its variation list)
4. Is there a Buy Box?                    (not only "See All Buying
   Options"; and who holds it)

It also compares the number of colours and variations Amazon shows with
the numbers in the list. Only PROBLEMS are returned.

Everything goes through the shared audit engine (one Chrome, polite pace,
security checks solved by the user, never bypassed). Nothing is clicked.
"""

import csv
import io
import math
import re
from datetime import datetime
from pathlib import Path

from modules.buybox_audit import (
    read_buy_box_from_page, VERDICT_NONE, VERDICT_LOST, VERDICT_NOT_VERIFIED, VERDICT_BLOCKED,
)
from modules.amazon_session import is_security_challenge
from config.settings_manager import load_settings
from services.variation_service import extract_dimension_map, read_total_variations


SAVED_LIST = Path(__file__).resolve().parent.parent / "data" / "stock_check_list.csv"

TEMPLATE_COLUMNS = ["Parent SKU", "Number of Variations", "Number of Colours",
                    "Total Listings (optional)", "Listing Link"]

EXAMPLE_ROW = ["EXAMPLE-SATIN-PC", "2", "18", "35",
               "https://www.amazon.co.uk/dp/B0XXXXXXXX  (delete this example row)"]

# Column names accepted when the list is read back.
_ALIASES = {
    "sku": ("parent sku", "sku", "parent", "parent sku name"),
    "variations": ("number of variations", "variations", "no of variations",
                   "listing variations", "number of listing variations"),
    "colours": ("number of colours", "number of colors", "colours", "colors",
                "no of colours", "no of colors"),
    "total": ("total listings (optional)", "total listings", "total variations",
              "total asins", "number of listings"),
    "link": ("listing link", "link", "url", "listing url", "product link", "asin"),
}

ASIN_PATTERN = re.compile(r"\b(B0[A-Z0-9]{8})\b", re.IGNORECASE)

# Issue names (one per row in the output).
ISSUE_NOT_SHOWING = "❌ Detail page not showing"
ISSUE_OUT_OF_STOCK = "❌ Out of stock"
ISSUE_STAND_ALONE = "⚠️ Stand-alone (siblings dotted)"
ISSUE_NO_BUY_BOX = "❌ Buy Box missing"
ISSUE_BUY_BOX_LOST = "⚠️ Buy Box with another seller"
ISSUE_NOT_READ = "⚠️ Could not be checked"
ISSUE_COUNT = "⚠️ Count does not match"

# The filter buttons above the results table: {button: issues it shows}.
# "Missing" and "Buy Box missing" are on at the start.
ISSUE_GROUPS = {
    "Missing": (ISSUE_NOT_SHOWING, ISSUE_COUNT),
    "Buy Box missing": (ISSUE_NO_BUY_BOX,),
    "Out of stock": (ISSUE_OUT_OF_STOCK,),
    "Stand-alone": (ISSUE_STAND_ALONE,),
    "Buy Box with another seller": (ISSUE_BUY_BOX_LOST,),
    "Could not be checked": (ISSUE_NOT_READ,),
}
DEFAULT_GROUPS = ["Missing", "Buy Box missing"]


def filter_issues(issues, groups):
    """Only the issues of the chosen filter buttons."""
    wanted = {issue for group in groups for issue in ISSUE_GROUPS.get(group, ())}
    return [row for row in issues if row["Issue"] in wanted]


def count_by_group(issues):
    return {group: sum(1 for row in issues if row["Issue"] in names)
            for group, names in ISSUE_GROUPS.items()}


# =========================================
# THE LIST (TEMPLATE)
# =========================================

def template_csv():
    """The empty list to download (UTF-8 with BOM so Excel opens it cleanly)."""

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(TEMPLATE_COLUMNS)
    writer.writerow(EXAMPLE_ROW)
    return ("﻿" + buffer.getvalue()).encode("utf-8")


def _number(value):
    match = re.search(r"\d+", str(value or ""))
    return int(match.group()) if match else None


def listing_url(value):
    """A link or a bare ASIN -> a product link (or "" if neither)."""

    text = str(value or "").strip()
    match = ASIN_PATTERN.search(text)

    if not match:
        return ""

    return f"https://www.amazon.co.uk/dp/{match.group(1).upper()}"


def _table_from_upload(name, data):
    """Rows (lists of text) from a .csv or .xlsx upload."""

    if str(name).lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
        return [["" if cell is None else str(cell) for cell in row]
                for row in sheet.iter_rows(values_only=True)]

    text = data.decode("utf-8-sig", errors="replace")
    sample = text[:2000]

    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel

    return list(csv.reader(io.StringIO(text), dialect))


def parse_list(name, data):
    """
    Read the user's list. Returns (skus, problems).
    Each SKU: {"sku", "variations", "colours", "total", "url"}.
    """

    table = [row for row in _table_from_upload(name, data) if any(str(c).strip() for c in row)]

    if not table:
        return [], ["The file is empty."]

    header = [str(cell).strip().lower() for cell in table[0]]
    columns = {}

    for key, names in _ALIASES.items():
        for position, title in enumerate(header):
            if title in names and key not in columns:
                columns[key] = position

    missing = [label for key, label in (("sku", "Parent SKU"), ("link", "Listing Link"))
               if key not in columns]

    if missing:
        return [], ["Column(s) not found: " + ", ".join(missing)
                    + ". Use the template's column names."]

    def cell(row, key):
        position = columns.get(key)
        return row[position].strip() if position is not None and position < len(row) else ""

    skus, problems, seen = [], [], set()

    for number, row in enumerate(table[1:], start=2):

        sku = cell(row, "sku")

        if not sku or sku.upper().startswith("EXAMPLE"):
            continue

        url = listing_url(cell(row, "link"))

        if not url:
            problems.append(f"Row {number} ({sku}): no Amazon link or ASIN, so it is skipped.")
            continue

        if sku in seen:
            problems.append(f"Row {number}: SKU {sku} appears twice; the first row is used.")
            continue

        seen.add(sku)

        skus.append({
            "sku": sku,
            "variations": _number(cell(row, "variations")),
            "colours": _number(cell(row, "colours")),
            "total": _number(cell(row, "total")),
            "url": url,
        })

    if not skus and not problems:
        problems.append("No SKUs found. Fill in at least one row under the column names.")

    return skus, problems


def save_list(name, data):
    SAVED_LIST.parent.mkdir(parents=True, exist_ok=True)
    if str(name).lower().endswith((".xlsx", ".xlsm")):
        skus, _ = parse_list(name, data)
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(TEMPLATE_COLUMNS)
        for item in skus:
            writer.writerow([item["sku"], item["variations"] or "", item["colours"] or "",
                             item["total"] or "", item["url"]])
        data = buffer.getvalue().encode("utf-8")
    SAVED_LIST.write_bytes(data)


def save_listings(listings):
    """
    Save the whole Saved Listings list (after editing it in the app).
    listings: [{"sku", "variations", "colours", "total", "url"}]
    Rows without a name or a valid link are left out. Returns (saved, problems).
    """

    rows, problems, seen = [], [], set()

    for number, item in enumerate(listings, start=1):

        name = " ".join(str(item.get("sku") or "").split())
        url = listing_url(item.get("url"))

        if not name and not url:
            continue

        if not name or not url:
            problems.append(f"Row {number}: needs both a name and an Amazon link or ASIN; left out.")
            continue

        if name in seen:
            problems.append(f"Row {number}: the name '{name}' is used twice; the first is kept.")
            continue

        seen.add(name)
        rows.append({"sku": name, "variations": _number(item.get("variations")),
                     "colours": _number(item.get("colours")), "total": _number(item.get("total")),
                     "url": url})

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(TEMPLATE_COLUMNS)
    for item in rows:
        writer.writerow([item["sku"], item["variations"] or "", item["colours"] or "",
                         item["total"] or "", item["url"]])

    SAVED_LIST.parent.mkdir(parents=True, exist_ok=True)
    SAVED_LIST.write_bytes(buffer.getvalue().encode("utf-8"))

    return rows, problems


def add_listing(name, link, variations=None, colours=None, total=None):
    """Add one listing to the saved list (or update the one with the same name)."""

    url = listing_url(link)
    name = " ".join(str(name or "").split())

    if not name or not url:
        raise ValueError("Give the listing a name and a valid Amazon UK link or ASIN.")

    current, _ = load_saved_list()
    others = [item for item in current if item["sku"] != name]
    old = next((item for item in current if item["sku"] == name), {})

    others.append({
        "sku": name, "url": url,
        "variations": variations or old.get("variations"),
        "colours": colours or old.get("colours"),
        "total": total or old.get("total"),
    })

    save_listings(others)
    return url


def load_saved_list():
    if SAVED_LIST.exists():
        return parse_list(SAVED_LIST.name, SAVED_LIST.read_bytes())
    return [], []


# =========================================
# READING ONE PAGE (runs on the engine's Chrome thread)
# =========================================

# ASINs whose option is shown dotted / unavailable in the variation list.
DOTTED_JS = r"""
() => {
    const roots = document.querySelectorAll(
        '#twister, #twister_feature_div, #twisterContainer, [id^="inline-twister"], #variation_color_name, #variation_size_name, #variation_style_name');
    const dotted = new Set();
    const shown = new Set();
    const pattern = /unavailable|disabled|swatch-?unavail|a-button-disabled/i;
    const asinOf = (node) => {
        const raw = node.getAttribute('data-asin') || node.getAttribute('data-defaultasin')
                 || node.getAttribute('data-csa-c-item-id') || node.getAttribute('data-dp-url') || '';
        const m = raw.toUpperCase().match(/B0[A-Z0-9]{8}/);
        return m ? m[0] : '';
    };
    for (const root of roots) {
        for (const node of root.querySelectorAll('[data-asin], [data-defaultasin], [data-csa-c-item-id], [data-dp-url]')) {
            const asin = asinOf(node);
            if (!asin) continue;
            shown.add(asin);
            const box = node.closest('li') || node;
            const button = box.querySelector('.a-button, button, span[role="button"]');
            const text = [box.className, node.className, button ? button.className : '',
                          box.getAttribute('aria-disabled') === 'true' ? 'disabled' : ''].join(' ');
            if (pattern.test(text)) dotted.add(asin);
        }
    }
    return {dotted: Array.from(dotted), shown: Array.from(shown)};
}
"""


def _asin_of_url(url):
    match = ASIN_PATTERN.search(str(url or ""))
    return match.group(1).upper() if match else ""


def stock_state(buy_box):
    """IN STOCK / OUT OF STOCK / UNKNOWN from the purchase area facts."""

    availability = str(buy_box.get("availability", "")).lower()

    if buy_box.get("price_suppressed"):
        return "IN STOCK"          # in stock, but Amazon hides Add to Basket (price)

    if any(word in availability for word in ("currently unavailable", "out of stock",
                                             "temporarily out of stock", "no longer available")):
        return "OUT OF STOCK"

    if buy_box.get("add_to_basket_visible") or buy_box.get("buy_now_visible"):
        return "IN STOCK"

    if "in stock" in availability or "left in stock" in availability:
        return "IN STOCK"

    if buy_box.get("see_all_buying_options_visible"):
        return "IN STOCK"          # offers exist, only the Buy Box is missing

    return "UNKNOWN"


def read_stock_page(browser, url):
    """
    Open one listing and read only: page showing, stock, Buy Box, and its
    variation list. A few seconds. Must run on the browser's thread.
    """

    asin = _asin_of_url(url)

    result = {
        "product_url": url,
        "asin": asin,
        "overall_status": "CHECKED",
        "errors": [],
        "page_found": False,
        "opened_asin": "",
        "stock": "UNKNOWN",
        "buy_box": {},
        "family": [],
        "family_reported": None,
        "dotted": [],
        "shown": [],
    }

    try:
        page, location = browser.open_product(url)
    except Exception as error:
        result["overall_status"] = "FAILED"
        result["errors"].append("The page could not be opened: " + str(error))
        return result

    if location.get("security_challenge") or is_security_challenge(page):
        result["overall_status"] = "BLOCKED BY AMAZON"
        result["errors"].append("Amazon showed a security check. It was not bypassed.")
        return result

    if not location.get("verified"):
        result["overall_status"] = "LOCATION NOT VERIFIED"
        result["errors"].append(location.get("help") or "Amazon is not using your saved postcode.")
        return result

    result["http_status"] = location.get("http_status")

    try:
        result["page_found"] = page.locator("#productTitle").count() > 0
    except Exception:
        result["page_found"] = False

    result["opened_asin"] = _asin_of_url(page.url) or asin

    if not result["page_found"]:
        return result

    try:
        buy_box = read_buy_box_from_page(page, location, load_settings().get("expected_seller", ""))
        result["buy_box"] = buy_box
        result["stock"] = stock_state(buy_box)
    except Exception as error:
        result["errors"].append("Buy Box could not be read: " + str(error))

    try:
        html = page.content()
        rows, _ = extract_dimension_map(html)
        result["family"] = rows
        result["family_reported"] = read_total_variations(html)
    except Exception as error:
        result["errors"].append("Variation list could not be read: " + str(error))

    try:
        options = page.evaluate(DOTTED_JS) or {}
        result["dotted"] = options.get("dotted") or []
        result["shown"] = options.get("shown") or []
    except Exception:
        pass

    return result


# =========================================
# DECIDING THE ISSUES (pure; unit tested)
# =========================================

def _issue(sku, asin, colour, variation, issue, detail, url=""):
    return {
        "Parent SKU": sku,
        "ASIN": asin,
        "Colour": colour,
        "Variation": variation,
        "Issue": issue,
        "Details": detail,
        "Link": url or (f"https://www.amazon.co.uk/dp/{asin}" if asin else ""),
    }


def family_of(results):
    """Every family member seen on any page: {asin: {"colour", "variation"}}."""

    family = {}

    for result in results:
        for row in result.get("family") or []:
            family.setdefault(row["asin"], {
                "colour": row.get("colour", ""),
                "variation": row.get("variation") or row.get("size", ""),
            })

    return family


def stand_alone(result, family, by_asin):
    """
    Amazon's stand-alone glitch on this page? Returns (True/False, detail).
    Looks only at close siblings (same colour or same variation) that are
    IN STOCK on their own page, so real out-of-stock siblings or colours
    that don't exist in a pack size are not counted.
    """

    asin = result.get("asin")
    me = family.get(asin) or {}

    if result.get("stock") != "IN STOCK" or len(family) < 2:
        return False, ""

    page_family = {row["asin"] for row in result.get("family") or []}

    if len(page_family) <= 1:
        return True, (f"This page shows no other variations (the family has "
                      f"{len(family)} listings).")

    neighbours = [
        other for other, info in family.items()
        if other != asin and (
            (me.get("colour") and info.get("colour") == me.get("colour"))
            or (me.get("variation") and info.get("variation") == me.get("variation"))
        )
    ]

    in_stock = [other for other in neighbours
                if (by_asin.get(other) or {}).get("stock") == "IN STOCK"]

    if not in_stock:
        return False, ""

    dotted = set(result.get("dotted") or [])
    missing = {other for other in in_stock if other not in page_family}
    wrong = [other for other in in_stock if other in dotted or other in missing]

    if wrong and len(wrong) >= math.ceil(len(in_stock) / 2):
        return True, (f"{len(wrong)} of {len(in_stock)} in-stock siblings show dotted or "
                      f"missing on this page (e.g. {', '.join(sorted(wrong)[:3])}).")

    return False, ""


def issues_for_sku(sku, results):
    """Only the problems of one parent SKU, one row per problem."""

    rows = []
    family = family_of(results)
    by_asin = {r.get("asin"): r for r in results if r.get("asin")}
    name = sku["sku"]

    for result in results:

        asin = result.get("asin", "")
        info = family.get(asin) or {}
        colour, variation = info.get("colour", ""), info.get("variation", "")
        status = result.get("overall_status")

        if status != "CHECKED":
            rows.append(_issue(name, asin, colour, variation, ISSUE_NOT_READ,
                               (result.get("errors") or [status])[0], result.get("product_url")))
            continue

        if not result.get("page_found"):
            detail = "Amazon shows 'page not found' or a different page."
            if result.get("http_status") == 404:
                detail = "Amazon answers 'page not found' (404)."
            rows.append(_issue(name, asin, colour, variation, ISSUE_NOT_SHOWING, detail))
            continue

        opened = result.get("opened_asin")
        if opened and asin and opened != asin:
            rows.append(_issue(name, asin, colour, variation, ISSUE_NOT_SHOWING,
                               f"The link opens another ASIN ({opened})."))
            continue

        if result.get("stock") == "OUT OF STOCK":
            availability = (result.get("buy_box") or {}).get("availability") or "Currently unavailable"
            rows.append(_issue(name, asin, colour, variation, ISSUE_OUT_OF_STOCK, availability))
            continue

        alone, detail = stand_alone(result, family, by_asin)
        if alone:
            rows.append(_issue(name, asin, colour, variation, ISSUE_STAND_ALONE, detail))

        buy_box = result.get("buy_box") or {}
        verdict = buy_box.get("featured_offer_verdict")

        if verdict == VERDICT_NONE:
            detail = "Only 'See All Buying Options' is shown (no Add to Basket)."
            if buy_box.get("price_suppressed"):
                detail = ("Amazon shows 'Price higher than typical' and hides Add to Basket "
                          "(check the price).")
            rows.append(_issue(name, asin, colour, variation, ISSUE_NO_BUY_BOX, detail))
        elif verdict == VERDICT_LOST:
            rows.append(_issue(name, asin, colour, variation, ISSUE_BUY_BOX_LOST,
                               "Held by " + (buy_box.get("seller") or "another seller") + "."))
        elif verdict in (VERDICT_NOT_VERIFIED, VERDICT_BLOCKED):
            rows.append(_issue(name, asin, colour, variation, ISSUE_NOT_READ,
                               "Buy Box could not be read: "
                               + str(buy_box.get("buy_box_status", "")).capitalize()))

    rows += count_issues(sku, family)

    return rows


def count_issues(sku, family):
    """Colours / variations / listings on Amazon vs the numbers in the list."""

    rows = []

    if not family:
        return [_issue(sku["sku"], "", "", "", ISSUE_COUNT,
                       "No variations were found on the listing page.", sku["url"])]

    colours = {info["colour"] for info in family.values() if info.get("colour")}
    variations = {info["variation"] for info in family.values() if info.get("variation")}

    checks = [
        ("colours", len(colours), "Colours"),
        ("variations", len(variations), "Variations"),
        ("total", len(family), "Listings"),
    ]

    for key, found, label in checks:
        expected = sku.get(key)
        if expected and found != expected:
            rows.append(_issue(sku["sku"], "", "", "", ISSUE_COUNT,
                               f"{label}: {expected} in your list, {found} on Amazon.",
                               sku["url"]))

    return rows


# =========================================
# RUNNING THE CHECK
# =========================================

def run_stock_check(skus, progress_callback=None):
    """
    Check the chosen SKUs. Returns a report:
      {"issues": [...], "checked": n, "skus": n, "seconds": s, "stopped": reason}
    progress_callback(done, total, text) is called while it runs.
    """

    from services.audit_engine import get_engine

    engine = get_engine()
    started = datetime.now()

    def report(done, total, text):
        if progress_callback:
            progress_callback(done, total, text)

    # 1. One page per SKU: the listing link (it lists the whole family).
    first = engine.submit([{"url": s["url"], "asin": _asin_of_url(s["url"])} for s in skus],
                          "Stock Check", reader=read_stock_page, quick=True)

    first_results = first.wait(lambda read, done, total: report(done, total, "Reading the families"))

    stopped = next((r for r in first_results
                    if r.get("overall_status") in ("BLOCKED BY AMAZON", "LOCATION NOT VERIFIED")), None)

    for result in first_results:
        # The link may be the parent ASIN; Amazon then opens one child.
        if result.get("opened_asin") and result.get("page_found"):
            result["asin"] = result["opened_asin"]

    per_sku = {s["sku"]: [r] for s, r in zip(skus, first_results)}

    # 2. Every other child ASIN of every family (a second round picks up
    #    members that only a sibling's page listed).
    for round_number in (1, 2):

        if stopped:
            break

        items, owners = [], []

        for sku in skus:
            results = per_sku[sku["sku"]]
            seen = {r.get("asin") for r in results} | {r.get("opened_asin") for r in results}
            for asin in family_of(results):
                if asin not in seen:
                    items.append({"url": f"https://www.amazon.co.uk/dp/{asin}", "asin": asin})
                    owners.append(sku["sku"])

        if not items:
            break

        batch = engine.submit(items, "Stock Check", reader=read_stock_page, quick=True)

        label = "Checking every listing" if round_number == 1 else "Checking listings found on sibling pages"
        results = batch.wait(lambda read, done, total: report(done, total, label))

        for owner, item, result in zip(owners, items, results):
            result["asin"] = result.get("asin") or item["asin"]
            per_sku[owner].append(result)

        stopped = stopped or next((r for r in results if r.get("overall_status")
                                   in ("BLOCKED BY AMAZON", "LOCATION NOT VERIFIED")), None)

    issues = []
    for sku in skus:
        issues += issues_for_sku(sku, per_sku[sku["sku"]])

    order = {ISSUE_NOT_SHOWING: 0, ISSUE_OUT_OF_STOCK: 1, ISSUE_STAND_ALONE: 2, ISSUE_NO_BUY_BOX: 3,
             ISSUE_BUY_BOX_LOST: 4, ISSUE_COUNT: 5, ISSUE_NOT_READ: 6}
    issues.sort(key=lambda row: (row["Parent SKU"], order.get(row["Issue"], 9), row["Colour"]))

    checked = sum(len(results) for results in per_sku.values())
    seconds = round((datetime.now() - started).total_seconds(), 1)

    return {
        "issues": issues,
        "checked": checked,
        "skus": len(skus),
        "seconds": seconds,
        "per_listing": round(seconds / checked, 1) if checked else None,
        "stopped": (stopped.get("errors") or [stopped.get("overall_status")])[0] if stopped else "",
        "checked_at": datetime.now().astimezone().strftime("%d %b %Y %H:%M"),
    }
