import os
import re
import json
import hashlib
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse, urldefrag

import requests
from bs4 import BeautifulSoup

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None

BASE_URL = "https://www.medipol.edu.tr"
SOURCES = [
    BASE_URL + "/duyurular",
    BASE_URL + "/ogrenci/akademik-personel-duyurulari",
    BASE_URL + "/universite/idari-duyurular",
]

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = str(os.environ["TELEGRAM_CHAT_ID"])
STATE_FILE = os.getenv("STATE_FILE", "data/seen.json")
MAX_LINKS_PER_SOURCE = int(os.getenv("MAX_LINKS_PER_SOURCE", "100"))
MAX_DETAIL_PAGES = int(os.getenv("MAX_DETAIL_PAGES", "200"))
MAX_PDFS_PER_ANNOUNCEMENT = 8

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 MedipolJobMonitor/3.0"})

TARGET_GROUPS = {
    "Biomedical Engineering": [
        "biyomedikal muhendisligi", "biomedical engineering",
        "biyomedikal", "biomedical", "biyomedikal muhendisi"
    ],
    "Electrical Engineering": [
        "elektrik muhendisligi", "elektrik elektronik muhendisligi",
        "electrical engineering", "electronics engineering",
        "elektrik muhendisi"
    ],
    "Research Assistant": [
        "arastirma gorevlisi", "aras gor", "research assistant"
    ],
    "MYO Teaching": [
        "ogretim gorevlisi", "meslek yuksekokulu",
        "meslek yuksek okulu", "bilgisayar programciligi",
        "bilgisayar teknolojileri", "programlama", "programming",
        "yazilim", "software development", "mekatronik", "robotik",
        "muhendislik temel", "temel bilimler"
    ],
    "General Researcher": [
        "arastirmaci", "researcher", "research associate",
        "uzman arastirmaci", "proje arastirmacisi"
    ],
}

HIRING_WORDS = [
    "personel alimi", "akademik ilan", "akademik personel ilani",
    "ogretim elemani alimi", "ogretim gorevlisi", "arastirma gorevlisi",
    "arastirmaci alinacaktir", "personel alinacaktir",
    "basvuru sartlari", "basvuru tarihleri", "kadro sayisi",
    "basvurular baslamistir", "basvuru yapabilir", "vacancy",
    "recruitment", "job opening", "research position", "ilan olunur",
]

EXCLUDED_TITLE_WORDS = [
    "on degerlendirme sonuclari", "nihai degerlendirme sonuclari",
    "giris sinavi sonuclari", "yerlestirme sonuclari",
    "sinav sonuclari", "degerlendirme sonucu",
    "basvuru sonucu", "kadro iptali",
]

TR_MONTHS = {
    "ocak": "01", "subat": "02", "mart": "03", "nisan": "04",
    "mayis": "05", "haziran": "06", "temmuz": "07",
    "agustos": "08", "eylul": "09", "ekim": "10",
    "kasim": "11", "aralik": "12",
}
EN_MONTHS = {
    "january": "01", "february": "02", "march": "03",
    "april": "04", "may": "05", "june": "06",
    "july": "07", "august": "08", "september": "09",
    "october": "10", "november": "11", "december": "12",
}

def normalize(value):
    value = (value or "").lower()
    value = value.translate(str.maketrans({
        "ı": "i", "ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c"
    }))
    value = unicodedata.normalize("NFKD", value)
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", value).strip()

def canonical_url(url):
    url = urldefrag(url)[0]
    parsed = urlparse(url)
    # Keep query strings on application portals; remove them only for Medipol
    # content URLs where tracking parameters commonly create duplicates.
    if parsed.hostname == "www.medipol.edu.tr":
        return parsed._replace(query="").geturl().rstrip("/")
    return url

def is_allowed_url(url):
    p = urlparse(url)
    return p.scheme in ("http", "https") and bool(p.netloc)

def is_medipol_page(url):
    return urlparse(url).hostname == "www.medipol.edu.tr"

def get_response(url):
    response = session.get(url, timeout=35, allow_redirects=True)
    response.raise_for_status()
    return response

def get_soup(url):
    response = get_response(url)
    return BeautifulSoup(response.text, "html.parser"), response.url

def is_excluded(title):
    t = normalize(title)
    return any(term in t for term in EXCLUDED_TITLE_WORDS)

def classify_announcement(title, content):
    nt, nc = normalize(title), normalize(content)
    if is_excluded(title):
        return []
    full = nt + " " + nc
    categories = [
        category for category, keywords in TARGET_GROUPS.items()
        if any(normalize(k) in full for k in keywords)
    ]
    if not categories:
        return []
    hiring = any(normalize(w) in full for w in HIRING_WORDS)
    strong_title = any(normalize(w) in nt for w in [
        "arastirma gorevlisi", "ogretim gorevlisi", "akademik ilan",
        "personel alimi", "research assistant", "researcher",
        "personel alinacaktir", "ogretim elemani"
    ])
    return categories if hiring or strong_title else []

def extract_dates(text):
    normalized = normalize(text)
    found = set()
    numeric = r"\b([0-3]?\d)[./-]([01]?\d)[./-](20\d{2})\b"
    for d, m, y in re.findall(numeric, normalized):
        try:
            found.add(datetime(int(y), int(m), int(d)).strftime("%d.%m.%Y"))
        except ValueError:
            pass
    months = {**TR_MONTHS, **EN_MONTHS}
    pattern = r"\b([0-3]?\d)\s+(" + "|".join(months) + r")\s+(20\d{2})\b"
    for d, month, y in re.findall(pattern, normalized):
        try:
            found.add(datetime(int(y), int(months[month]), int(d)).strftime("%d.%m.%Y"))
        except ValueError:
            pass
    return sorted(found, key=lambda x: datetime.strptime(x, "%d.%m.%Y"))

def find_deadline(text):
    normalized = normalize(text)
    contexts = [
        "son basvuru", "basvuru tarihi", "basvurularin son",
        "basvuru icin son", "deadline", "application deadline",
        "basvurular ... tarihleri arasinda", "basvurular ... kadar"
    ]
    sentences = re.split(r"[.!?\n;]", normalized)
    for sentence in sentences:
        if any(c in sentence for c in contexts):
            dates = extract_dates(sentence)
            if dates:
                return ", ".join(dates)
    dates = extract_dates(normalized)
    return "Dates found (verify context): " + ", ".join(dates) if dates else "Not specified"

def link_priority(anchor_text, href):
    value = normalize(anchor_text + " " + href)
    score = 0
    if ".pdf" in value: score += 10
    if any(x in value for x in ["basvuru", "application", "basvur", "aday"]): score += 8
    if any(x in value for x in ["akademik ilan", "personel alimi", "ogretim", "arastirma"]): score += 6
    if any(x in value for x in ["form", "basvuru formu"]): score += 5
    return score

def extract_important_links(soup, page_url):
    candidates = []
    seen = set()
    for a in soup.find_all("a", href=True):
        href = urljoin(page_url, a["href"].strip())
        if not is_allowed_url(href):
            continue
        text = a.get_text(" ", strip=True) or "Open link"
        low = normalize(href)
        is_pdf = ".pdf" in urlparse(href).path.lower() or "application/pdf" in normalize(a.get("type", ""))
        score = link_priority(text, href)
        if is_pdf:
            label = "PDF: " + text[:100]
            score += 10
        elif score >= 5:
            label = text[:110]
        else:
            continue
        href = canonical_url(href) if is_medipol_page(href) else href
        if href not in seen:
            seen.add(href)
            candidates.append({"label": label, "url": href, "score": score, "is_pdf": is_pdf})
    candidates.sort(key=lambda x: x["score"], reverse=True)
    return candidates[:MAX_PDFS_PER_ANNOUNCEMENT]

def read_pdf_text(url):
    if fitz is None:
        return ""
    try:
        response = get_response(url)
        if "pdf" not in response.headers.get("Content-Type", "").lower() and not url.lower().endswith(".pdf"):
            return ""
        doc = fitz.open(stream=response.content, filetype="pdf")
        return "\n".join(page.get_text() for page in doc)[:100000]
    except Exception as exc:
        print(f"PDF read error {url}: {exc}")
        return ""

def page_fingerprint(title, content, links):
    raw = normalize(title) + "|" + normalize(content[:12000])
    raw += "|" + "|".join(x["url"] for x in links)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

def scan():
    results = {}
    successful_sources = 0
    pages_checked = 0

    for source in SOURCES:
        try:
            soup, final_source = get_soup(source)
            successful_sources += 1
            discovered = {}
            for a in soup.find_all("a", href=True):
                url = canonical_url(urljoin(final_source, a["href"]))
                title = a.get_text(" ", strip=True)
                if (
                    is_allowed_url(url) and is_medipol_page(url)
                    and title and len(title) > 5
                    and url not in [canonical_url(x) for x in SOURCES]
                ):
                    discovered[url] = title

            print(f"Source checked: {source} ({len(discovered)} links found)")
            for url, listing_title in list(discovered.items())[:MAX_LINKS_PER_SOURCE]:
                if pages_checked >= MAX_DETAIL_PAGES:
                    break
                pages_checked += 1
                try:
                    detail, final_url = get_soup(url)
                    h1 = detail.find("h1")
                    title = h1.get_text(" ", strip=True) if h1 else listing_title
                    main = detail.find("main") or detail.find("article") or detail.body or detail
                    content = main.get_text(" ", strip=True)
                    links = extract_important_links(detail, final_url)

                    # Include PDF text in classification and deadline extraction.
                    pdf_texts = []
                    for item in links:
                        if item["is_pdf"]:
                            pdf_text = read_pdf_text(item["url"])
                            if pdf_text:
                                pdf_texts.append(pdf_text)
                    combined = content + "\n" + "\n".join(pdf_texts)
                    categories = classify_announcement(title, combined)
                    if not categories:
                        continue

                    results[canonical_url(final_url)] = {
                        "title": title,
                        "categories": categories,
                        "deadline": find_deadline(combined),
                        "announcement_url": canonical_url(final_url),
                        "direct_links": links,
                        "fingerprint": page_fingerprint(title, combined, links),
                        "checked_at": datetime.now(timezone.utc).isoformat(),
                    }
                except requests.RequestException as exc:
                    print(f"Page error: {url}: {exc}")
                except Exception as exc:
                    print(f"Unexpected page error: {url}: {exc}")

        except requests.RequestException as exc:
            print(f"Source error: {source}: {exc}")

    if successful_sources == 0:
        raise RuntimeError("All Medipol source pages failed. History was not updated.")
    return results

def telegram(message):
    api = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    # Telegram message limit is 4096 characters.
    for start in range(0, len(message), 3900):
        chunk = message[start:start + 3900]
        response = session.post(api, data={
            "chat_id": CHAT_ID,
            "text": chunk,
            "disable_web_page_preview": True,
        }, timeout=25)
        response.raise_for_status()
        data = response.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram API error: {data}")

def load_seen():
    if not os.path.exists(STATE_FILE):
        return {}
    with open(STATE_FILE, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return {url: {"title": "Previously recorded"} for url in data}
    return data if isinstance(data, dict) else {}

def save_seen(seen):
    os.makedirs(os.path.dirname(STATE_FILE) or ".", exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(seen, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_FILE)

def format_announcement(item, updated=False):
    lines = [
        "🆕 UPDATED MEDIPOL JOB ANNOUNCEMENT" if updated else "🆕 NEW MEDIPOL JOB ANNOUNCEMENT",
        "",
        "Category: " + ", ".join(item["categories"]),
        "",
        "Title: " + item["title"],
        "",
        "Application deadline: " + item["deadline"],
        "",
        "OFFICIAL ANNOUNCEMENT PAGE:",
        item["announcement_url"],
    ]
    links = item.get("direct_links", [])
    if links:
        lines += ["", "DIRECT DOCUMENT / APPLICATION LINKS:"]
        for link in links:
            lines += [f"• {link['label']}", link["url"]]
    else:
        lines += [
            "",
            "Direct PDF/application link: Not found on the announcement page.",
            "Use the official announcement page above and check its attachments."
        ]
    return "\n".join(lines)

def run_check(source="scheduled"):
    print(f"Starting Medipol Job Monitor ({source})...")
    current = scan()
    previous = load_seen()

    new_items = {}
    updated_items = {}
    for url, item in current.items():
        old = previous.get(url)
        if old is None:
            new_items[url] = item
        elif old.get("fingerprint") and old.get("fingerprint") != item.get("fingerprint"):
            updated_items[url] = item

    # Deliver first. Save state only after successful Telegram delivery,
    # so a temporary Telegram failure does not silently lose an alert.
    if not previous:
        telegram(
            "✅ Medipol Job Monitor is active!\n\n"
            f"{len(current)} relevant announcements recorded in the initial scan.\n"
            "New and materially updated matching announcements will be reported."
        )
    else:
        for item in new_items.values():
            telegram(format_announcement(item))
        for item in updated_items.values():
            telegram(format_announcement(item, updated=True))
        if not new_items and not updated_items:
            telegram(
                "🔎 Medipol Job Monitor\n\n"
                "Check completed successfully.\n"
                f"Relevant announcements checked: {len(current)}\n"
                "No new or updated matching announcements found."
            )

    updated_history = dict(previous)
    for url, item in current.items():
        updated_history[url] = item
    save_seen(updated_history)

    print(f"Relevant: {len(current)} | New: {len(new_items)} | Updated: {len(updated_items)}")

if __name__ == "__main__":
    source = os.getenv("CHECK_SOURCE", "scheduled")
    run_check(source)
