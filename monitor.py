
import os
import json
import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

BASE_URL = "https://www.medipol.edu.tr"
ANNOUNCEMENTS_URL = BASE_URL + "/duyurular"

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

STATE_FILE = "data/seen.json"

TARGET_WORDS = [
    "biyomedikal", "biomedical engineering",
    "electrical engineering", "elektrik",
    "elektronik", "araştırma görevlisi",
    "araştırmacı", "researcher",
    "öğretim görevlisi", "öğretim elemanı",
    "myo", "meslek yüksekokulu",
    "bilgisayar programcılığı", "programlama",
    "yazılım geliştirme", "robotik",
    "mekatronik", "müdek"
]

HIRING_WORDS = [
    "personel alımı", "öğretim elemanı alımı",
    "araştırma görevlisi", "iş ilanı",
    "başvuru şartları", "kadro",
    "recruitment", "vacancy", "researcher"
]

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 MedipolJobMonitor/1.0"
})


def normalize(text):
    return re.sub(r"\s+", " ", text.lower()).strip()


def telegram(message):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    response = session.post(url, data={
        "chat_id": CHAT_ID,
        "text": message,
        "disable_web_page_preview": True
    }, timeout=20)
    response.raise_for_status()


def load_seen():
    if not os.path.exists(STATE_FILE):
        return None
    with open(STATE_FILE, encoding="utf-8") as f:
        return set(json.load(f))


def save_seen(seen):
    os.makedirs("data", exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, ensure_ascii=False, indent=2)


def scan():
    response = session.get(ANNOUNCEMENTS_URL, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    links = {}
    for a in soup.find_all("a", href=True):
        href = urljoin(BASE_URL, a["href"]).split("#")[0]
        title = a.get_text(" ", strip=True)

        if (
            href.startswith(BASE_URL)
            and href != ANNOUNCEMENTS_URL
            and title
            and len(title) > 5
        ):
            links[href] = title

    results = {}

    for url, title in list(links.items())[:80]:
        try:
            page = session.get(url, timeout=20)
            if page.status_code != 200:
                continue

            detail = BeautifulSoup(page.text, "html.parser")
            content = normalize(detail.get_text(" ", strip=True))
            title = detail.title.get_text(" ", strip=True) if detail.title else title

            target_match = any(
                word in content for word in TARGET_WORDS
            )
            hiring_match = any(
                word in content for word in HIRING_WORDS
            )

            if target_match and hiring_match:
                results[url] = title

        except requests.RequestException:
            continue

    return results


def main():
    current = scan()
    previous = load_seen()

    if previous is None:
        save_seen(set(current))
        telegram(
            "✅ Medipol Job Monitor is active!\n\n"
            f"Initial scan completed: {len(current)} relevant announcements "
            "recorded.\n\nNew matching announcements will be reported "
            "in future checks."
        )
        return

    new_items = {
        url: title for url, title in current.items()
        if url not in previous
    }

    save_seen(previous | set(current))

    if not new_items:
        telegram(
            "🔎 Medipol Job Monitor\n"
            "Daily check completed.\n"
            "No new matching vacancies found."
        )
        return

    for url, title in new_items.items():
        telegram(
            "🆕 NEW MEDIPOL JOB ANNOUNCEMENT\n\n"
            f"{title}\n\n"
            f"Application / announcement link:\n{url}"
        )


if __name__ == "__main__":
    main()
