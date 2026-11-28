
import os
import re
import json
import unicodedata
import requests

from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
from datetime import datetime

BASE_URL = "https://www.medipol.edu.tr"

# Official Medipol pages
SOURCES = [
    BASE_URL + "/duyurular",
    BASE_URL + "/ogrenci/akademik-personel-duyurulari",
    BASE_URL + "/universite/idari-duyurular",
]

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

STATE_FILE = "data/seen.json"

MAX_LINKS_PER_SOURCE = 100

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 MedipolJobMonitor/2.0"
})

TARGET_GROUPS = {
    "Biomedical Engineering": [
        "biyomedikal muhendisligi",
        "biomedical engineering",
        "biyomedikal",
        "biomedical",
        "biyomedikal muhendisi"
    ],

    "Electrical Engineering": [
        "elektrik muhendisligi",
        "elektrik elektronik muhendisligi",
        "electrical engineering",
        "electronics engineering",
        "elektrik muhendisi"
    ],

    "Research Assistant": [
        "arastirma gorevlisi",
        "aras gor",
        "research assistant"
    ],

    "MYO Teaching": [
        "ogretim gorevlisi",
        "meslek yuksekokulu",
        "meslek yuksek okulu",
        "bilgisayar programciligi",
        "bilgisayar teknolojileri",
        "programlama",
        "programming",
        "yazilim",
        "software development",
        "mekatronik",
        "robotik",
        "muhendislik temel",
        "temel bilimler"
    ],

    "General Researcher": [
        "arastirmaci",
        "researcher",
        "research associate",
        "uzman arastirmaci",
        "proje arastirmacisi"
    ]
}

HIRING_WORDS = [
    "personel alimi",
    "akademik ilan",
    "akademik personel ilani",
    "ogretim elemani alimi",
    "ogretim gorevlisi",
    "arastirma gorevlisi",
    "arastirmaci alinacaktir",
    "personel alinacaktir",
    "basvuru sartlari",
    "basvuru tarihleri",
    "kadro sayisi",
    "basvurular baslamistir",
    "basvuru yapabilir",
    "vacancy",
    "recruitment",
    "job opening",
    "research position"
]

EXCLUDED_TITLE_WORDS = [
    "on degerlendirme sonuclari",
    "nihai degerlendirme sonuclari",
    "giris sinavi sonuclari",
    "yerlestirme sonuclari",
    "sinav sonuclari",
    "degerlendirme sonucu",
    "basvuru sonucu",
    "kadro iptali"
]

TURKISH_MONTHS = {
    "ocak": "01",
    "subat": "02",
    "mart": "03",
    "nisan": "04",
    "mayis": "05",
    "haziran": "06",
    "temmuz": "07",
    "agustos": "08",
    "eylul": "09",
    "ekim": "10",
    "kasim": "11",
    "aralik": "12"
}

ENGLISH_MONTHS = {
    "january": "01",
    "february": "02",
    "march": "03",
    "april": "04",
    "may": "05",
    "june": "06",
    "july": "07",
    "august": "08",
    "september": "09",
    "october": "10",
    "november": "11",
    "december": "12"
}


def normalize(text):
    text = text.lower()

    replacements = {
        "ı": "i",
        "ş": "s",
        "ğ": "g",
        "ü": "u",
        "ö": "o",
        "ç": "c"
    }

    for old, new in replacements.items():
        text = text.replace(old, new)

    text = unicodedata.normalize("NFKD", text)
    text = "".join(
        char for char in text
        if not unicodedata.combining(char)
    )

    text = re.sub(r"\s+", " ", text)
    return text.strip()


def is_valid_medipol_url(url):
    parsed = urlparse(url)

    return (
        parsed.scheme in ("http", "https")
        and parsed.hostname == "www.medipol.edu.tr"
    )


def is_excluded(title):
    normalized_title = normalize(title)

    return any(
        word in normalized_title
        for word in EXCLUDED_TITLE_WORDS
    )


def classify_announcement(title, content):
    normalized_title = normalize(title)
    normalized_content = normalize(content)

    if is_excluded(title):
        return []

    full_text = normalized_title + " " + normalized_content

    categories = []

    for category, keywords in TARGET_GROUPS.items():
        if any(
            normalize(keyword) in full_text
            for keyword in keywords
        ):
            categories.append(category)

    if not categories:
        return []

    hiring_detected = any(
        normalize(word) in full_text
        for word in HIRING_WORDS
    )

    # Strong job-title matches can qualify even if
    # the announcement uses unusual recruitment wording.
    strong_job_title = any(
        normalize(word) in normalized_title
        for word in [
            "arastirma gorevlisi",
            "ogretim gorevlisi",
            "akademik ilan",
            "personel alimi",
            "research assistant",
            "researcher"
        ]
    )

    if not hiring_detected and not strong_job_title:
        return []

    return categories


def extract_deadlines(text):
    normalized = normalize(text)
    deadlines = set()

    # Numeric dates: 15.12.2026, 15/12/2026, 15-12-2026
    numeric_pattern = (
        r"\b([0-3]?\d)[./-]([01]?\d)[./-](20\d{2})\b"
    )

    for match in re.finditer(numeric_pattern, normalized):
        day, month, year = match.groups()

        try:
            date = datetime(
                int(year), int(month), int(day)
            )
            deadlines.add(date.strftime("%d.%m.%Y"))
        except ValueError:
            continue

    # Turkish and English written dates
    month_names = {
        **TURKISH_MONTHS,
        **ENGLISH_MONTHS
    }

    month_pattern = "|".join(month_names.keys())

    written_pattern = (
        rf"\b([0-3]?\d)\s+({month_pattern})\s+(20\d{{2}})\b"
    )

    for match in re.finditer(written_pattern, normalized):
        day, month_name, year = match.groups()

        try:
            month = month_names[month_name]
            date = datetime(
                int(year), int(month), int(day)
            )
            deadlines.add(date.strftime("%d.%m.%Y"))
        except ValueError:
            continue

    return sorted(deadlines)


def find_deadline(text):
    normalized = normalize(text)

    deadline_context = [
        "son basvuru",
        "basvuru tarihi",
        "basvurularin son",
        "basvuru icin son",
        "deadline",
        "application deadline"
    ]

    sentences = re.split(r"[.!?\n]", normalized)

    for sentence in sentences:
        if any(
            phrase in sentence
            for phrase in deadline_context
        ):
            dates = extract_deadlines(sentence)

            if dates:
                return ", ".join(dates)

    # If no deadline-specific sentence is found,
    # keep dates available for manual checking.
    dates = extract_deadlines(normalized)

    if dates:
        return "Dates found: " + ", ".join(dates)

    return "Not specified"


def telegram(message):
    url = (
        f"https://api.telegram.org/bot"
        f"{BOT_TOKEN}/sendMessage"
    )

    response = session.post(
        url,
        data={
            "chat_id": CHAT_ID,
            "text": message,
            "disable_web_page_preview": True
        },
        timeout=25
    )

    if not response.ok:
        raise RuntimeError(
            f"Telegram error {response.status_code}: "
            f"{response.text}"
        )

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram API error: {result}"
        )


def load_seen():
    if not os.path.exists(STATE_FILE):
        return {}

    with open(STATE_FILE, encoding="utf-8") as file:
        data = json.load(file)

    # Support the previous version, which stored a list
    # of URLs instead of a dictionary.
    if isinstance(data, list):
        return {
            url: {"title": "Previously recorded"}
            for url in data
        }

    if isinstance(data, dict):
        return data

    return {}


def save_seen(seen):
    os.makedirs("data", exist_ok=True)

    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(
            seen,
            file,
            ensure_ascii=False,
            indent=2
        )


def get_page(url):
    response = session.get(url, timeout=30)
    response.raise_for_status()

    return BeautifulSoup(
        response.text,
        "html.parser"
    )


def scan():
    results = {}
    successful_sources = 0

    for source in SOURCES:
        try:
            soup = get_page(source)
            successful_sources += 1

            links = {}

            for anchor in soup.find_all("a", href=True):
                url = urljoin(source, anchor["href"])
                url = url.split("#")[0].split("?")[0]

                title = anchor.get_text(" ", strip=True)

                if (
                    is_valid_medipol_url(url)
                    and title
                    and len(title) > 5
                    and url not in SOURCES
                ):
                    links[url] = title

            print(
                f"Source checked: {source} "
                f"({len(links)} links found)"
            )

            for url, link_title in list(links.items())[
                :MAX_LINKS_PER_SOURCE
            ]:
                if url in results:
                    continue

                try:
                    detail = get_page(url)

                    title_tag = detail.find("h1")

                    title = (
                        title_tag.get_text(" ", strip=True)
                        if title_tag
                        else link_title
                    )

                    # Focus on the main page content where possible.
                    main_content = (
                        detail.find("main")
                        or detail.find("article")
                        or detail.body
                        or detail
                    )

                    content = main_content.get_text(
                        " ", strip=True
                    )

                    categories = classify_announcement(
                        title, content
                    )

                    if categories:
                        results[url] = {
                            "title": title,
                            "categories": categories,
                            "deadlines": find_deadline(content),
                            "checked_at": datetime.utcnow().isoformat()
                        }

                except requests.RequestException as error:
                    print(f"Page error: {url}: {error}")
                    continue

        except requests.RequestException as error:
            print(f"Source error: {source}: {error}")

    if successful_sources == 0:
        raise RuntimeError(
            "All Medipol source pages failed. "
            "History was not updated."
        )

    return results


def send_announcement(url, item):
    categories = ", ".join(item["categories"])

    message = (
        "🆕 NEW MEDIPOL JOB ANNOUNCEMENT\n\n"
        f"Category: {categories}\n\n"
        f"Title: {item['title']}\n\n"
        f"Application deadline: {item['deadlines']}\n\n"
        f"Official link:\n{url}"
    )

    telegram(message)


def main():
    print("Starting Medipol Job Monitor...")

    current = scan()
    previous = load_seen()

    new_items = {
        url: item
        for url, item in current.items()
        if url not in previous
    }

    # Update history only after a successful scan.
    updated_history = dict(previous)

    for url, item in current.items():
        updated_history[url] = item

    save_seen(updated_history)

    print(f"Relevant announcements: {len(current)}")
    print(f"New announcements: {len(new_items)}")

    if not previous:
        telegram(
            "✅ Medipol Job Monitor is active!\n\n"
            f"{len(current)} relevant announcements "
            "recorded in the initial scan.\n\n"
            "New matching announcements will be "
            "reported in future checks."
        )
        return

    if not new_items:
        telegram(
            "🔎 Medipol Job Monitor\n\n"
            "Daily check completed successfully.\n"
            f"Relevant announcements checked: {len(current)}\n"
            "No new matching announcements found."
        )
        return

    for url, item in new_items.items():
        send_announcement(url, item)


if __name__ == "__main__":
    main()
