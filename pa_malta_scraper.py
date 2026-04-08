"""
PA Malta Universal Scraper
Scrapes planning applications for any Malta town, with optional residential filter,
then enriches results with applicant contact info via Startpage.

Usage:
    python3 pa_malta_scraper.py
    (interactive prompts will guide you)

Or with arguments:
    python3 pa_malta_scraper.py --town Sliema --years 2025,2026 --filter apartments
    python3 pa_malta_scraper.py --town Naxxar --years 2025 --filter all
"""

import asyncio
import csv
import re
import argparse
import sys
from pathlib import Path
from playwright.async_api import async_playwright

# ── Constants ────────────────────────────────────────────────────────────────

BASE_URL   = "https://www.pa.org.mt"
SEARCH_URL = BASE_URL + "/SearchCaseByLocation?CaseType=PA&StreetName=&Town={town}&LocalCouncil={council}"

RESIDENTIAL_KEYWORDS = [
    'apartment', 'flat', 'maisonette', 'penthouse', 'residential',
    'dwelling', 'block', 'floors', 'storey', 'units'
]

MALTA_PHONE_RE = re.compile(r'\b([279]\d{7})\b')
EMAIL_RE       = re.compile(r'[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}')
NOISE_DOMAINS  = {"startpage","example","schema","w3.org","sentry","google",
                  "facebook","instagram","twitter","linkedin","wikipedia","pa.org.mt","gov.mt","eapps"}

# Search engines to try in order (fallback chain)
SEARCH_ENGINES = [
    ("Startpage", "https://www.startpage.com/search?q={q}"),
    ("Yahoo",     "https://search.yahoo.com/search?p={q}"),
    ("Ecosia",    "https://www.ecosia.org/search?q={q}"),
]

# Known town → local council mappings (add more as needed)
TOWN_COUNCIL_MAP = {
    "attard":      "Attard",
    "balzan":      "Balzan",
    "birkirkara":  "Birkirkara",
    "birgu":       "Birgu",
    "bormla":      "Bormla",
    "dingli":      "Dingli",
    "fgura":       "Fgura",
    "floriana":    "Floriana",
    "gharghur":    "Gharghur",
    "ghaxaq":      "Ghaxaq",
    "gudja":       "Gudja",
    "gzira":       "Gzira",
    "hamrun":      "Hamrun",
    "iklin":       "Iklin",
    "isla":        "Isla",
    "kalkara":     "Kalkara",
    "kirkop":      "Kirkop",
    "lija":        "Lija",
    "luqa":        "Luqa",
    "marsa":       "Marsa",
    "marsaskala":  "Marsaskala",
    "marsaxlokk":  "Marsaxlokk",
    "mdina":       "Mdina",
    "mellieha":    "Mellieha",
    "mgarr":       "Mgarr",
    "mosta":       "Mosta",
    "mqabba":      "Mqabba",
    "msida":       "Msida",
    "mtarfa":      "Mtarfa",
    "naxxar":      "Naxxar",
    "paola":       "Paola",
    "pembroke":    "Pembroke",
    "pieta":       "Pieta",
    "qormi":       "Qormi",
    "qrendi":      "Qrendi",
    "rabat":       "Rabat",
    "safi":        "Safi",
    "san gwann":   "San Gwann",
    "san pawl il-bahar": "San Pawl il-Bahar",
    "sannat":      "Sannat",
    "santa lucija":"Santa Lucija",
    "santa venera":"Santa Venera",
    "siggiewi":    "Siggiewi",
    "sliema":      "Sliema",
    "st julian's": "St Julian's",
    "st julians":  "St Julian's",
    "st paul's bay":"St Paul's Bay",
    "swieqi":      "Swieqi",
    "ta' xbiex":   "Ta' Xbiex",
    "tarxien":     "Tarxien",
    "valletta":    "Valletta",
    "xaghra":      "Xaghra",
    "xewkija":     "Xewkija",
    "xghajra":     "Xghajra",
    "zabbar":      "Zabbar",
    "zebbug":      "Zebbug",
    "zejtun":      "Zejtun",
    "zurrieq":     "Zurrieq",
}


# ── Helpers ───────────────────────────────────────────────────────────────────

def extract_phones(text):
    found = MALTA_PHONE_RE.findall(text)
    seen, out = set(), []
    for p in found:
        if p not in seen:
            seen.add(p); out.append(p)
    return out

def extract_emails(text):
    found = EMAIL_RE.findall(text)
    out, seen = [], set()
    for e in found:
        low = e.lower()
        if any(n in low for n in NOISE_DOMAINS): continue
        if low not in seen:
            seen.add(low); out.append(e)
    return out

def extract_label_values(text):
    data = {}
    for line in text.splitlines():
        if ":\t" in line:
            parts = line.split(":\t", 1)
        elif "\t" in line:
            parts = line.split("\t", 1)
        else:
            continue
        key = parts[0].strip().rstrip(":")
        val = parts[1].strip() if len(parts) > 1 else ""
        if key:
            data[key] = val
    return data

def clean_name(name):
    name = re.sub(r'\s*[Aa]ttn\s*:.*$', '', name).strip()
    name = re.sub(r'\s*[Oo][Bb][Oo]\s.*$', '', name).strip()
    name = re.sub(r'^[Mm]r\.?\s+', '', name).strip()
    return name

def is_residential(proposal):
    p = proposal.lower()
    return any(k in p for k in RESIDENTIAL_KEYWORDS)

def prompt_yes_no(question):
    while True:
        ans = input(f"{question} [y/n]: ").strip().lower()
        if ans in ('y', 'yes'): return True
        if ans in ('n', 'no'):  return False

def get_inputs():
    """Interactive prompts to configure the scraper."""
    print("\n=== PA Malta Scraper ===\n")

    town = input("Which town? (e.g. Sliema, Naxxar, Mosta): ").strip()
    council = TOWN_COUNCIL_MAP.get(town.lower(), town)

    years_input = input("Which year(s)? (e.g. 2025  or  2025,2026): ").strip()
    years = {y.strip() for y in years_input.split(',')}
    year_suffixes = {y[-2:] for y in years}  # e.g. {'25', '26'}

    print("\nFilter type:")
    print("  1. All PA applications")
    print("  2. Residential / apartments only")
    filter_choice = input("Choose [1/2]: ").strip()
    residential_only = (filter_choice == '2')

    enrich = prompt_yes_no("\nAlso search for applicant contact numbers?")

    return town, council, year_suffixes, residential_only, enrich


# ── PA Scraping ───────────────────────────────────────────────────────────────

async def scrape_detail(page, system_key):
    url = f"{BASE_URL}/PAcasedetails?SystemKey={system_key}"
    try:
        await page.goto(url, timeout=20000, wait_until='networkidle')
        text = await page.inner_text('body')
        return extract_label_values(text)
    except Exception as e:
        return {"error": str(e)}

async def scrape_pa(page, town, council, year_suffixes):
    url = SEARCH_URL.format(town=town, council=council)
    print(f"\nLoading: {url}")
    await page.goto(url, timeout=30000, wait_until='networkidle')

    rows = await page.query_selector_all('table tbody tr')
    print(f"Total rows in table: {len(rows)}")

    listing_rows = []
    for row in rows:
        cells = await row.query_selector_all('td')
        if not cells: continue
        pa_num = (await cells[0].inner_text()).strip()
        suffix = pa_num[-2:] if len(pa_num) >= 2 else ""
        if suffix not in year_suffixes: continue

        link_el = await cells[0].query_selector('a')
        href = await link_el.get_attribute('href') if link_el else ""
        m = re.search(r'SystemKey=(\d+)', href or '')
        system_key = m.group(1) if m else ""

        listing_rows.append({
            'pa_number':  pa_num,
            'location':   (await cells[1].inner_text()).strip() if len(cells) > 1 else "",
            'proposal':   (await cells[2].inner_text()).strip() if len(cells) > 2 else "",
            'applicant':  (await cells[3].inner_text()).strip() if len(cells) > 3 else "",
            'system_key': system_key,
        })

    print(f"Found {len(listing_rows)} applications for year(s) {year_suffixes}")

    records = []
    for i, row in enumerate(listing_rows, 1):
        sk = row['system_key']
        print(f"  [{i:3d}/{len(listing_rows)}] {row['pa_number']}...", end='', flush=True)
        detail = await scrape_detail(page, sk) if sk else {}
        record = {
            'PA Number':         row['pa_number'],
            'Street / Location': row['location'],
            'Proposal':          row['proposal'],
            'Applicant':         row.get('applicant') or detail.get('Current Applicant', ''),
            'Architect (Perit)': detail.get('Current Architect', ''),
            'Case Status':       detail.get('Case Status', ''),
            'Application Type':  detail.get('Application Type', ''),
            'Reception Date':    detail.get('Reception date', ''),
            'Decision':          detail.get('Decision', ''),
            'Decision Date':     detail.get('Decision Date', ''),
            'Detail URL':        f"{BASE_URL}/PAcasedetails?SystemKey={sk}" if sk else "",
        }
        status = record['Case Status'][:35] if record['Case Status'] else '—'
        print(f" {status}")
        records.append(record)
        await asyncio.sleep(0.3)

    return records


# ── Contact Enrichment ────────────────────────────────────────────────────────

def is_company(name: str) -> bool:
    keywords = ["ltd","limited","investments","properties","real estate",
                "holdings","group","company","co.","inc","development",
                "ventures","enterprises","ent ","attn:","estate"]
    return any(k in name.lower() for k in keywords)

def confidence_score(applicant: str, found_via: str, address_used: bool) -> int:
    """
    3 = Company match (high certainty)
    2 = Name + address/location used in query (good match)
    1 = Name only (verify before calling)
    """
    if is_company(applicant):
        return 3
    if address_used:
        return 2
    return 1

async def search_engine(page, query, engine_url):
    """Search a single engine and return phones, emails, result URLs."""
    result = {"phones": [], "emails": [], "website": "", "result_urls": [], "engine": engine_url}
    try:
        q = query.replace(' ', '+').replace('&', '%26').replace('"', '%22')
        url = engine_url.format(q=q)
        await page.goto(url, timeout=20000, wait_until='domcontentloaded')
        await asyncio.sleep(1.5)
        text = await page.inner_text('body')

        # Skip if engine returned an error / empty page
        if len(text) < 200:
            return result

        result["phones"] = extract_phones(text)
        result["emails"] = extract_emails(text)

        links = await page.query_selector_all('a[href]')
        seen = set()
        for link in links:
            href = await link.get_attribute('href') or ''
            # Strip Yahoo redirect wrappers
            if 'yahoo.com/url' in href or 'r.search.yahoo' in href:
                m = re.search(r'RU=(https?[^&]+)', href)
                if m:
                    import urllib.parse
                    href = urllib.parse.unquote(m.group(1))
            skip = any(s in href for s in ['startpage','yahoo','ecosia','privacy','bing.com','google.com'])
            if href.startswith('http') and not skip and href not in seen:
                seen.add(href)
                result["result_urls"].append(href)
                if not result["website"]:
                    result["website"] = href
        result["result_urls"] = result["result_urls"][:5]
    except Exception as e:
        result["error"] = str(e)
    return result

async def search_with_fallback(page, query):
    """Try each search engine in order, return first that gives results."""
    for name, engine_url in SEARCH_ENGINES:
        r = await search_engine(page, query, engine_url)
        if r["phones"] or r["emails"] or r["website"]:
            r["engine_name"] = name
            return r
        await asyncio.sleep(1)
    return {"phones": [], "emails": [], "website": "", "result_urls": [], "engine_name": "none"}

async def scrape_contact_page(page, url):
    result = {"phones": [], "emails": [], "source_url": ""}
    for path in ['', '/contact', '/contact-us', '/about', '/about-us']:
        try:
            target = url.rstrip('/') + path
            await page.goto(target, timeout=12000, wait_until='domcontentloaded')
            await asyncio.sleep(0.8)
            text = await page.inner_text('body')
            phones = extract_phones(text)
            emails = extract_emails(text)
            if phones or emails:
                result["phones"]     = phones
                result["emails"]     = emails
                result["source_url"] = target
                return result
        except Exception:
            continue
    return result

async def find_contact(page, applicant, perit, location):
    best = {
        "phone": "", "email": "", "website": "",
        "source": "", "source_type": "", "confidence": 0
    }
    a = clean_name(applicant)
    p = clean_name(perit).replace('Perit ', '')

    # Extract street name and town from location for address-pinned queries
    town = ""
    street = ""
    for t in ["Attard","Naxxar","Zebbug","Zejtun","Qormi","Sliema","Mosta","Birkirkara",
              "Hamrun","Gzira","Msida","Valletta","Floriana","San Gwann","Swieqi","Balzan",
              "St Julian's","Paola","Fgura","Marsaskala","Mellieha","Rabat","Birkirkara"]:
        if t.lower() in location.lower():
            town = t; break
    # Extract street (Triq ...) from location
    m = re.search(r'(Triq [A-Za-z\'\- ]+)', location)
    if m:
        street = m.group(1).strip().rstrip(',')

    # Build queries — most specific first
    queries = []  # (query_string, address_used)

    # Most precise: name + street + town
    if street and town:
        queries.append((f'"{a}" "{street}" {town} Malta', True))
    elif town:
        queries.append((f'"{a}" {town} Malta contact phone', True))

    # Company name alone
    queries.append((f'"{a}" Malta phone contact', False))
    queries.append((f'{a} Malta developer property phone', False))

    # Perit fallback — clearly labelled
    if p:
        queries.append((f'"{p}" Malta perit phone contact', False))
        queries.append((f'{p} Malta architect phone', False))

    perit_fallback_used = False

    for query, address_used in queries:
        is_perit_query = p and (p.lower() in query.lower()) and (a.lower() not in query.lower())

        r = await search_with_fallback(page, query)
        await asyncio.sleep(1.5)

        if r["phones"] and not best["phone"]:
            best["phone"]       = r["phones"][0]
            ref_url             = r["result_urls"][0] if r["result_urls"] else r.get("engine_name","")
            best["source"]      = ref_url
            best["source_type"] = "Perit (fallback)" if is_perit_query else "Applicant"
            best["confidence"]  = confidence_score(applicant, ref_url, address_used)
            perit_fallback_used = is_perit_query

        if r["emails"] and not best["email"]:
            best["email"] = r["emails"][0]
        if r["website"] and not best["website"]:
            best["website"] = r["website"]

        # Visit contact page if we have a site but no phone
        if best["website"] and not best["phone"]:
            cp = await scrape_contact_page(page, best["website"])
            if cp["phones"]:
                best["phone"]       = cp["phones"][0]
                best["source"]      = cp.get("source_url", best["website"])
                best["source_type"] = "Perit (fallback)" if is_perit_query else "Applicant"
                best["confidence"]  = confidence_score(applicant, best["source"], address_used)
                perit_fallback_used = is_perit_query
            if cp["emails"] and not best["email"]:
                best["email"] = cp["emails"][0]

        if best["phone"]:
            break

    # If still nothing, set confidence to 0
    if not best["phone"]:
        best["confidence"] = 0

    return best


# ── Main ──────────────────────────────────────────────────────────────────────

async def main(args=None):
    if args and args.town:
        town             = args.town
        council          = TOWN_COUNCIL_MAP.get(town.lower(), town)
        year_suffixes    = {y.strip()[-2:] for y in args.years.split(',')}
        residential_only = (args.filter == 'apartments')
        enrich           = not args.no_enrich
    else:
        town, council, year_suffixes, residential_only, enrich = get_inputs()

    safe_town = re.sub(r'[^a-zA-Z0-9]', '_', town.lower())
    years_str = '_'.join(sorted(year_suffixes))
    suffix    = '_residential' if residential_only else '_all'
    base_name = f"pa_{safe_town}_{years_str}{suffix}"
    pa_csv    = base_name + ".csv"
    enriched_csv = base_name + "_with_contacts.csv"

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(user_agent=(
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
            'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36'
        ))
        page = await context.new_page()

        # Step 1: Scrape PA listings
        records = await scrape_pa(page, town, council, year_suffixes)

        if residential_only:
            before = len(records)
            records = [r for r in records if is_residential(r['Proposal'])]
            print(f"\nFiltered to residential: {len(records)}/{before} applications")

        # Save PA CSV
        if records:
            with open(pa_csv, 'w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=list(records[0].keys()))
                writer.writeheader()
                writer.writerows(records)
            print(f"Saved PA data → {pa_csv}")

        # Step 2: Enrich with contacts
        if enrich and records:
            print(f"\nEnriching {len(records)} applications with contact info...")
            for i, row in enumerate(records, 1):
                applicant = row.get('Applicant', '').strip()
                perit     = row.get('Architect (Perit)', '').strip()
                location  = row.get('Street / Location', '').strip()
                print(f"  [{i:3d}/{len(records)}] {row['PA Number']} | {applicant}", end='', flush=True)
                contact = await find_contact(page, applicant, perit, location)
                row['Phone']       = contact.get('phone', '')
                row['Email']       = contact.get('email', '')
                row['Website']     = contact.get('website', '')
                row['Source URL']  = contact.get('source', '')
                row['Source Type'] = contact.get('source_type', '')  # Applicant / Perit (fallback)
                row['Confidence']  = contact.get('confidence', 0)    # 3=company 2=name+address 1=name only 0=not found
                conf_label = {3:"★★★", 2:"★★☆", 1:"★☆☆", 0:"—"}.get(contact.get('confidence',0), "—")
                print(f"  →  {row['Phone'] or '—'}  [{conf_label} {row['Source Type']}]")

            fieldnames = list(records[0].keys())
            with open(enriched_csv, 'w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(records)

            found   = sum(1 for r in records if r.get('Phone'))
            conf3   = sum(1 for r in records if r.get('Confidence') == 3)
            conf2   = sum(1 for r in records if r.get('Confidence') == 2)
            conf1   = sum(1 for r in records if r.get('Confidence') == 1)
            fallbk  = sum(1 for r in records if r.get('Source Type') == 'Perit (fallback)')
            print(f"\nDone — {found}/{len(records)} phone numbers found")
            print(f"  ★★★ Company match (high certainty) : {conf3}")
            print(f"  ★★☆ Name + address match           : {conf2}")
            print(f"  ★☆☆ Name only (verify before call) : {conf1}")
            print(f"  ⚠️  Perit fallback (not applicant)  : {fallbk}")
            print(f"Saved → {enriched_csv}")

        await browser.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='PA Malta scraper')
    parser.add_argument('--town',      help='Town name (e.g. Sliema)')
    parser.add_argument('--years',     help='Comma-separated years (e.g. 2025,2026)', default='2025,2026')
    parser.add_argument('--filter',    help='"all" or "apartments"', default='all')
    parser.add_argument('--no-enrich', action='store_true', help='Skip contact enrichment')
    args = parser.parse_args()

    if not args.town:
        args = None  # fall back to interactive prompts

    asyncio.run(main(args))
