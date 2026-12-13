"""
Stock & Buy Box page (version 0.23).

1. Saved Listings (shared with the Variation Matrix): download the
   template, upload it once, or edit the list in the app.
2. It is saved and used next time.
3. Choose all SKUs or only some, click the button, and leave it.
4. Only problems are shown. Filter buttons: "Missing" and "Buy Box
   missing" are on at the start; out of stock, stand-alone, Buy Box with
   another seller and could-not-check can be turned on.
"""

import io

import streamlit as st
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from services.issue_report import rows_to_tsv
from services.stock_check_service import (
    run_stock_check, filter_issues, count_by_group, ISSUE_GROUPS, DEFAULT_GROUPS,
)
from ui.saved_listings import render_saved_listings_manager


COLUMNS = ["Parent SKU", "ASIN", "Colour", "Variation", "Issue", "Details", "Link"]

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _workbook(issues):
    book = Workbook()
    sheet = book.active
    sheet.title = "Stock & Buy Box issues"
    sheet.append(COLUMNS)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0F5F63")
    for row in issues:
        sheet.append([row.get(column, "") for column in COLUMNS])
    for letter, width in zip("ABCDEFG", (18, 13, 18, 20, 30, 60, 38)):
        sheet.column_dimensions[letter].width = width
    sheet.freeze_panes = "A2"
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def render_stock_page():

    # ---- 1. The list (shared with the Variation Matrix) ----

    st.subheader("1. Saved Listings")

    st.caption(
        "One row per parent listing: a name (Parent SKU), the number of variations (e.g. 2 for "
        "Pack of 2 and Pack of 4, or 3 for 2/3/4 pieces), the number of colours, the total "
        "listings if you know it, and the link (or ASIN) of ANY one listing of that parent. "
        "The same list is used on the Variation Matrix page."
    )

    skus = render_saved_listings_manager("stock_lists")

    if not skus:
        st.info("Download the template, fill it in and upload it, or add listings in the table.")
        return

    # ---- 2. Which SKUs ----

    st.subheader("2. Choose and run")

    names = [s["sku"] for s in skus]

    check_all = st.toggle("Check all SKUs", value=True, key="stock_all")

    chosen = names if check_all else st.multiselect(
        "SKUs to check now", names, key="stock_chosen",
        placeholder="Type or pick SKUs…",
    )

    expected = sum((s["total"] or (s["variations"] or 1) * (s["colours"] or 1))
                   for s in skus if s["sku"] in chosen)

    if chosen:
        st.caption(f"{len(chosen)} SKU(s), about {expected} listing(s): roughly "
                   f"{max(1, round(expected * 2 / 60))} minute(s). You can leave it running.")

    if st.button("▶️ Run Stock & Buy Box Check", type="primary", disabled=not chosen,
                 use_container_width=True):

        progress = st.progress(0.0, text="Starting…")

        def on_progress(done, total, text):
            progress.progress(min(done / total, 1.0) if total else 0.0,
                              text=f"{text}: {done} of {total}")

        selected = [s for s in skus if s["sku"] in chosen]

        st.session_state["stock_report"] = run_stock_check(selected, on_progress)

        progress.empty()

    # ---- 3. Problems only ----

    report = st.session_state.get("stock_report")

    if not report:
        return

    st.subheader("3. Problems found")

    all_issues = report["issues"]

    # Filter buttons: "Missing" and "Buy Box missing" are on at the start.
    counts = count_by_group(all_issues)
    options = list(ISSUE_GROUPS)

    def label(group):
        return f"{group} ({counts.get(group, 0)})"

    try:
        groups = st.pills("Show", options, selection_mode="multi", default=DEFAULT_GROUPS,
                          format_func=label, key="stock_filter")
    except Exception:
        groups = st.multiselect("Show", options, default=DEFAULT_GROUPS, format_func=label,
                                key="stock_filter")

    issues = filter_issues(all_issues, groups or [])
    asins = {row["ASIN"] for row in issues if row["ASIN"]}

    first, second, third, fourth = st.columns(4)
    first.metric("SKUs checked", report["skus"])
    second.metric("Listings checked", report["checked"])
    third.metric("ASINs shown", len(asins))
    fourth.metric("Seconds / listing", report["per_listing"] or "-")

    st.caption(f"Checked {report['checked_at']} · {report['seconds']} s in total.")

    if report.get("stopped"):
        st.error("The check stopped early: " + report["stopped"]
                 + " Listings after that point were not checked.")

    if not all_issues:
        st.success("✅ All listings are showing, in stock, with a Buy Box, "
                   "and the counts match your list.")
        return

    if not issues:
        st.success("✅ Nothing in the chosen filters. Turn on other filters above to see the rest.")
        return

    st.dataframe(
        issues, hide_index=True, use_container_width=True, column_order=COLUMNS,
        column_config={"Link": st.column_config.LinkColumn("Link", display_text="Open")},
    )

    left, right = st.columns(2)

    left.download_button("⬇️ Download Excel", data=_workbook(issues),
                         file_name="stock_buybox_issues.xlsx", mime=XLSX_MIME,
                         use_container_width=True)

    with right.expander("📋 Copy for Excel"):
        st.code(rows_to_tsv(issues, COLUMNS), language=None)
