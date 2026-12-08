"""
Stock & Buy Box page (version 0.23).

1. Download the list template (CSV), fill in: Parent SKU, number of
   variations, number of colours, (total listings), one listing link.
2. Upload it once; it is saved and used next time.
3. Choose all SKUs or only some, click the button, and leave it.
4. Only problems are shown: page not showing, out of stock, stand-alone,
   Buy Box missing / with another seller, counts that don't match.
"""

import io

import streamlit as st
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from services.issue_report import rows_to_tsv
from services.stock_check_service import (
    template_csv, parse_list, save_list, load_saved_list, run_stock_check, TEMPLATE_COLUMNS,
)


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

    # ---- 1. The list ----

    st.subheader("1. Your SKU list")

    st.download_button(
        "⬇️ Download Template CSV",
        data=template_csv(),
        file_name="stock_check_template.csv",
        mime="text/csv",
        help="Columns: " + ", ".join(TEMPLATE_COLUMNS),
    )

    st.caption(
        "One row per parent SKU: the number of variations (e.g. 2 for Pack of 2 and Pack of 4, "
        "or 3 for 2/3/4 pieces), the number of colours, the total listings if you know it, and "
        "the link (or ASIN) of ANY one listing of that parent. The bot finds every other ASIN "
        "itself. Delete the example row."
    )

    upload = st.file_uploader("Upload your filled list (CSV or Excel)", type=["csv", "xlsx"],
                              key="stock_list_upload")

    if upload is not None:
        data = upload.getvalue()
        skus, problems = parse_list(upload.name, data)
        if skus:
            save_list(upload.name, data)
            st.success(f"Saved: {len(skus)} SKU(s). The list is kept for next time.")
        for problem in problems:
            st.warning(problem)
    else:
        skus, problems = load_saved_list()
        if skus:
            st.caption(f"Using your saved list ({len(skus)} SKUs). Upload a new file to replace it.")

    if not skus:
        st.info("Download the template, fill it in and upload it to start.")
        return

    with st.expander(f"See the list ({len(skus)} SKUs)"):
        st.dataframe(
            [{"Parent SKU": s["sku"], "Variations": s["variations"] or "",
              "Colours": s["colours"] or "", "Total Listings": s["total"] or "",
              "Link": s["url"]} for s in skus],
            hide_index=True, use_container_width=True,
        )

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
                   f"{max(1, round(expected * 1.5 / 60))} minute(s). You can leave it running.")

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

    issues = report["issues"]
    asins = {row["ASIN"] for row in issues if row["ASIN"]}

    first, second, third, fourth = st.columns(4)
    first.metric("SKUs checked", report["skus"])
    second.metric("Listings checked", report["checked"])
    third.metric("Listings with problems", len(asins))
    fourth.metric("Seconds / listing", report["per_listing"] or "-")

    st.caption(f"Checked {report['checked_at']} · {report['seconds']} s in total.")

    if report.get("stopped"):
        st.error("The check stopped early: " + report["stopped"]
                 + " Listings after that point were not checked.")

    if not issues:
        st.success("✅ All listings are showing, in stock, with a Buy Box, "
                   "and the counts match your list.")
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
