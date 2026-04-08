import streamlit as st
import subprocess
import os
import csv
import io
import re
import tempfile
from pathlib import Path

# ── Page config ───────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="PA Malta Scraper",
    page_icon="🏠",
    layout="centered"
)

# ── Password gate ─────────────────────────────────────────────────────────────
PASSWORD = os.environ.get("APP_PASSWORD", "malta2025")

def check_password():
    if st.session_state.get("authenticated"):
        return True
    st.title("🏠 PA Malta Scraper")
    pwd = st.text_input("Password", type="password")
    if st.button("Login", type="primary"):
        if pwd == PASSWORD:
            st.session_state.authenticated = True
            st.rerun()
        else:
            st.error("Wrong password")
    return False

if not check_password():
    st.stop()

# ── Towns list ────────────────────────────────────────────────────────────────
TOWNS = sorted([
    "Attard","Balzan","Birkirkara","Birgu","Bormla","Dingli","Fgura","Floriana",
    "Gharghur","Ghaxaq","Gudja","Gzira","Hamrun","Iklin","Isla","Kalkara",
    "Kirkop","Lija","Luqa","Marsa","Marsaskala","Marsaxlokk","Mdina","Mellieha",
    "Mgarr","Mosta","Mqabba","Msida","Mtarfa","Naxxar","Paola","Pembroke",
    "Pieta","Qormi","Qrendi","Rabat","Safi","San Gwann","San Pawl il-Bahar",
    "Santa Lucija","Santa Venera","Siggiewi","Sliema","St Julian's","St Paul's Bay",
    "Swieqi","Ta' Xbiex","Tarxien","Valletta","Xaghra","Xewkija","Xghajra",
    "Zabbar","Zebbug","Zejtun","Zurrieq",
])

# ── Main UI ───────────────────────────────────────────────────────────────────
st.title("🏠 PA Malta Scraper")
st.caption("Scrape planning applications for any Malta town with applicant contact info.")
st.divider()

col1, col2 = st.columns(2)
with col1:
    town = st.selectbox("Town", TOWNS, index=TOWNS.index("Attard"))
with col2:
    years = st.multiselect("Year(s)", ["2024","2025","2026"], default=["2025","2026"])

filter_type = st.radio(
    "Application type",
    ["All applications", "Residential / Apartments only"],
    horizontal=True
)
enrich = st.toggle("Search for contact numbers", value=True)

st.divider()
run = st.button("🚀 Run Scraper", type="primary", use_container_width=True)

# ── Run ───────────────────────────────────────────────────────────────────────
if run:
    if not years:
        st.error("Please select at least one year.")
        st.stop()

    years_arg      = ",".join(years)
    filter_arg     = "apartments" if "Residential" in filter_type else "all"
    safe_town      = re.sub(r'[^a-zA-Z0-9]', '_', town.lower())
    years_str      = '_'.join(y[-2:] for y in sorted(years))
    suffix         = '_residential' if filter_arg == 'apartments' else '_all'
    expected_csv   = f"pa_{safe_town}_{years_str}{suffix}_with_contacts.csv"
    expected_plain = f"pa_{safe_town}_{years_str}{suffix}.csv"

    cmd = [
        "python3", "pa_malta_scraper.py",
        "--town", town,
        "--years", years_arg,
        "--filter", filter_arg,
    ]
    if not enrich:
        cmd.append("--no-enrich")

    st.info(f"Running scraper for **{town}** ({years_arg}) — this can take a while for large towns...")

    log_area    = st.empty()
    status_area = st.empty()
    lines       = []

    with st.spinner("Scraping PA Malta..."):
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            cwd=Path(__file__).parent
        )
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                lines.append(line)
                # Show last 20 lines in a scrollable log box
                log_area.code("\n".join(lines[-20:]), language=None)
        proc.wait()

    # ── Results ───────────────────────────────────────────────────────────────
    output_file = Path(__file__).parent / (expected_csv if enrich else expected_plain)

    if output_file.exists():
        status_area.success(f"Done! Results saved.")

        # Read CSV
        with open(output_file, encoding="utf-8") as f:
            content = f.read()
            rows = list(csv.DictReader(io.StringIO(content)))

        st.divider()
        st.subheader(f"Results — {len(rows)} applications")

        # Summary stats if contacts were fetched
        if enrich and rows and "Confidence" in rows[0]:
            found   = sum(1 for r in rows if r.get("Phone"))
            conf3   = sum(1 for r in rows if str(r.get("Confidence")) == "3")
            conf2   = sum(1 for r in rows if str(r.get("Confidence")) == "2")
            conf1   = sum(1 for r in rows if str(r.get("Confidence")) == "1")
            fallbk  = sum(1 for r in rows if r.get("Source Type") == "Perit (fallback)")
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("📞 Phones found", f"{found}/{len(rows)}")
            m2.metric("★★★ High certainty", conf3)
            m3.metric("★★☆ Good match", conf2)
            m4.metric("⚠️ Verify first", conf1 + fallbk)

        # Table
        st.dataframe(rows, use_container_width=True)

        # Download
        st.download_button(
            label="⬇️ Download CSV",
            data=content,
            file_name=output_file.name,
            mime="text/csv",
            use_container_width=True,
            type="primary"
        )
    else:
        status_area.error("Scraper finished but no output file was found. Check the log above for errors.")
