"""
Saved Listings (version 0.25): ONE list of your parent listings, used by
the Stock & Buy Box page and the Variation Matrix.

Columns: Parent SKU (the name you choose), Number of Variations, Number
of Colours, Total Listings (optional), Listing Link. Only the name and
the link are needed for the Variation Matrix; the numbers are used by
the Stock & Buy Box check.

Kept on this computer only (data/stock_check_list.csv, never uploaded).
"""

import streamlit as st

from services.stock_check_service import (
    template_csv, parse_list, save_list, load_saved_list, save_listings, add_listing,
    TEMPLATE_COLUMNS,
)


NEW_OPTION = "➕ New listing (not in the list)"

_EDITOR_COLUMNS = {
    "sku": "Name / Parent SKU",
    "variations": "Variations",
    "colours": "Colours",
    "total": "Total Listings",
    "url": "Listing Link",
}


def render_saved_listings_manager(key):
    """Download the template, upload a sheet, or edit the saved list in the app."""

    listings, _ = load_saved_list()

    left, right = st.columns(2)

    left.download_button(
        "⬇️ Download template CSV", data=template_csv(), file_name="saved_listings_template.csv",
        mime="text/csv", use_container_width=True, key=f"{key}_template",
        help="Columns: " + ", ".join(TEMPLATE_COLUMNS),
    )

    if listings:
        right.download_button(
            "⬇️ Download my saved list", data=_as_csv(listings), file_name="saved_listings.csv",
            mime="text/csv", use_container_width=True, key=f"{key}_download",
        )

    upload = st.file_uploader(
        "Upload a list (CSV or Excel). It REPLACES the saved list.",
        type=["csv", "xlsx"], key=f"{key}_upload",
    )

    if upload is not None and st.session_state.get(f"{key}_uploaded") != upload.file_id:
        skus, problems = parse_list(upload.name, upload.getvalue())
        for problem in problems:
            st.warning(problem)
        if skus:
            save_list(upload.name, upload.getvalue())
            st.session_state[f"{key}_uploaded"] = upload.file_id
            st.success(f"Saved {len(skus)} listing(s).")
            listings = skus

    with st.expander(f"✏️ View or edit saved listings ({len(listings)})", expanded=not listings):

        st.caption("Click a cell to change it. Use the + row at the bottom to add a listing, "
                   "or select rows and press Delete to remove them. Then click Save.")

        edited = st.data_editor(
            [{label: item.get(field) for field, label in _EDITOR_COLUMNS.items()}
             for item in listings] or [{label: None for label in _EDITOR_COLUMNS.values()}],
            num_rows="dynamic", use_container_width=True, hide_index=True, key=f"{key}_editor",
            column_config={
                "Variations": st.column_config.NumberColumn(min_value=0, step=1),
                "Colours": st.column_config.NumberColumn(min_value=0, step=1),
                "Total Listings": st.column_config.NumberColumn(min_value=0, step=1),
                "Listing Link": st.column_config.TextColumn(width="large"),
            },
        )

        if st.button("💾 Save changes", key=f"{key}_save", type="primary"):
            rows = [{field: row.get(label) for field, label in _EDITOR_COLUMNS.items()}
                    for row in edited]
            saved, problems = save_listings(rows)
            for problem in problems:
                st.warning(problem)
            st.success(f"Saved {len(saved)} listing(s).")
            st.rerun()

    return load_saved_list()[0]


def choose_listing(key, label="Listing"):
    """
    Pick a saved listing by name, or enter a new one (saved to the list).
    Returns (name, url) or ("", "") when nothing is chosen yet.
    """

    listings, _ = load_saved_list()
    names = [item["sku"] for item in listings]

    choice = st.selectbox(
        label, names + [NEW_OPTION], key=f"{key}_choice",
        index=None if names else len(names),
        placeholder="Choose a saved listing…",
    )

    if choice is None:
        return "", ""

    if choice != NEW_OPTION:
        item = next(item for item in listings if item["sku"] == choice)
        st.caption(f"🔗 {item['url']}")
        return item["sku"], item["url"]

    name = st.text_input("Name for this listing", key=f"{key}_new_name",
                         placeholder="e.g. Satin Stripe Duvet Set")
    link = st.text_input("Listing link (any ASIN of the family)", key=f"{key}_new_link",
                         placeholder="https://www.amazon.co.uk/dp/B0AAAAAA01")
    keep = st.checkbox("Save it to my Saved Listings", value=True, key=f"{key}_new_keep")

    if not link:
        return "", ""

    if keep and name:
        try:
            url = add_listing(name, link)
            st.caption(f"Saved as '{name}'. Next time choose it from the list.")
            return name, url
        except ValueError as error:
            st.error(str(error))
            return "", ""

    from services.stock_check_service import listing_url
    url = listing_url(link)
    if not url:
        st.error("That is not an Amazon UK link or ASIN.")
    return name, url


def _as_csv(listings):
    import csv
    import io
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(TEMPLATE_COLUMNS)
    for item in listings:
        writer.writerow([item["sku"], item["variations"] or "", item["colours"] or "",
                         item["total"] or "", item["url"]])
    return ("﻿" + buffer.getvalue()).encode("utf-8")
