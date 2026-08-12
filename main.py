import os
import re
import json
import time
import hashlib
import html
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime

# =========================================================
# GOLD HUNTER FX NEWS BOT
# Arabic financial + geopolitical breaking news bot
# NO trading signals / NO BUY-SELL recommendations
# =========================================================

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHANNEL_ID = os.getenv("TELEGRAM_CHANNEL_ID", "").strip()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()

OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5.6")
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "60"))

SEEN_FILE = os.getenv("SEEN_FILE", "/tmp/goldhunter_seen.json")
MAX_SEEN = 1500
MAX_POSTS_PER_CYCLE = 8

USER_AGENT = (
    "Mozilla/5.0 (compatible; GoldHunterFXNewsBot/1.0; "
    "+https://t.me/GoldHunterFXNews)"
)


# =========================================================
# NEWS SOURCES
# =========================================================

FED_FEEDS = [
    {
        "name": "Federal Reserve - Press Releases",
        "url": "https://www.federalreserve.gov/feeds/press_all.xml",
    },
    {
        "name": "Federal Reserve - Monetary Policy",
        "url": "https://www.federalreserve.gov/feeds/press_monetary.xml",
    },
    {
        "name": "Federal Reserve - Speeches",
        "url": "https://www.federalreserve.gov/feeds/speeches.xml",
    },
    {
        "name": "Federal Reserve - Speeches & Testimony",
        "url": "https://www.federalreserve.gov/feeds/speeches_and_testimony.xml",
    },
]

GOOGLE_NEWS_QUERIES = [
    # Gold + major US data
    (
        "الذهب والبيانات الاقتصادية",
        'gold OR XAUUSD OR "Federal Reserve" OR FOMC OR CPI OR inflation '
        'OR NFP OR payrolls OR PCE OR GDP OR unemployment'
    ),

    # Wall Street
    (
        "وول ستريت والأسواق",
        '"Wall Street" OR "S&P 500" OR Nasdaq OR "Dow Jones" '
        'OR stocks OR equities OR "technology stocks"'
    ),

    # Dollar + yields + oil
    (
        "الدولار والعوائد والنفط",
        '"US dollar" OR DXY OR "Treasury yields" OR oil OR crude OR OPEC'
    ),

    # Important US officials
    (
        "التصريحات الأميركية",
        '"White House" OR "US President" OR "U.S. President" '
        'OR "Treasury Secretary" OR "Federal Reserve Chair"'
    ),

    # Middle East / Iran
    (
        "الشرق الأوسط وإيران",
        'Iran OR Israel OR Gaza OR Lebanon OR Syria OR '
        '"Middle East" OR ceasefire OR sanctions OR nuclear'
    ),

    # Russia Ukraine
    (
        "روسيا وأوكرانيا",
        'Russia OR Ukraine OR Putin OR Zelensky OR sanctions OR war'
    ),

    # China / Taiwan / trade
    (
        "الصين والتجارة",
        'China OR Taiwan OR tariffs OR "trade war" OR sanctions '
        'OR "US China"'
    ),

    # Global geopolitical breaking news
    (
        "أخبار جيوسياسية عالمية",
        'war OR attack OR missile OR military OR ceasefire OR '
        'sanctions OR tariffs OR geopolitical OR conflict'
    ),
]


def google_news_url(query):
    encoded = urllib.parse.quote(query)
    return (
        f"https://news.google.com/rss/search?q={encoded}"
        "&hl=ar&gl=AE&ceid=AE:ar"
    )


NEWS_FEEDS = FED_FEEDS.copy()

for name, query in GOOGLE_NEWS_QUERIES:
    NEWS_FEEDS.append(
        {
            "name": f"Google News - {name}",
            "url": google_news_url(query),
        }
    )


# =========================================================
# IMPORTANT KEYWORDS
# =========================================================

KEYWORDS = [
    # Gold / markets
    "gold", "xauusd", "ذهب",
    "wall street", "s&p 500", "nasdaq", "dow jones",
    "وول ستريت", "ناسداك",
    "stocks", "equities", "technology stocks",

    # Fed
    "federal reserve", "fomc", "fed",
    "powell", "warsh",
    "interest rate", "rate cut", "rate hike",
    "الفيدرالي", "الفائدة",

    # Data
    "cpi", "inflation", "pce", "nfp", "payroll",
    "unemployment", "gdp", "ppi", "retail sales",
    "التضخم", "البطالة",

    # Dollar / bonds / oil
    "dollar", "dxy", "treasury", "yield",
    "oil", "crude", "opec",
    "الدولار", "النفط", "العوائد",

    # Politics / geopolitical
    "white house", "president",
    "iran", "israel", "gaza", "lebanon",
    "russia", "ukraine",
    "china", "taiwan",
    "war", "attack", "missile",
    "military", "ceasefire",
    "sanction", "tariff",
    "geopolitical", "conflict",

    "إيران", "إسرائيل", "غزة",
    "لبنان", "روسيا", "أوكرانيا",
    "الصين", "تايوان",
    "حرب", "هجوم", "صاروخ",
    "وقف إطلاق النار", "عقوبات", "رسوم جمركية",
]


# =========================================================
# UTILITIES
# =========================================================

def log(message):
    print(
        f"[{datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC] "
        f"{message}",
        flush=True
    )


def http_get(url, timeout=20):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT}
    )

    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()


def strip_html(text):
    if not text:
        return ""

    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)

    return text.strip()


def contains_arabic(text):
    return bool(re.search(r"[\u0600-\u06FF]", text or ""))


def normalize_title(text):
    text = (text or "").lower()

    text = re.sub(
        r"\s*[-|–—]\s*(reuters|bloomberg|cnbc|cnn|bbc|ap|"
        r"associated press|fox news|sky news|العربية|الجزيرة).*$",
        "",
        text
    )

    text = re.sub(r"[^\w\u0600-\u06FF\s]", " ", text)
    text = re.sub(r"\s+", " ", text)

    return text.strip()


def make_id(title, link):
    raw = f"{normalize_title(title)}|{link}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# =========================================================
# DEDUPLICATION
# =========================================================

def load_seen():
    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)

        return data if isinstance(data, list) else []

    except Exception:
        return []


def save_seen(seen):
    try:
        seen = seen[-MAX_SEEN:]

        with open(SEEN_FILE, "w", encoding="utf-8") as f:
            json.dump(seen, f, ensure_ascii=False)

    except Exception as exc:
        log(f"Could not save seen file: {exc}")


def title_similarity(title1, title2):
    words1 = set(normalize_title(title1).split())
    words2 = set(normalize_title(title2).split())

    if not words1 or not words2:
        return 0

    intersection = len(words1 & words2)
    union = len(words1 | words2)

    return intersection / union if union else 0


def duplicate_title(title, recent_titles):
    for old_title in recent_titles[-100:]:
        if title_similarity(title, old_title) >= 0.78:
            return True

    return False


# =========================================================
# RSS / ATOM PARSER
# =========================================================

def element_text(node, names):
    for name in names:
        found = node.find(name)

        if found is not None and found.text:
            return found.text.strip()

    return ""


def parse_feed(source):
    items = []

    try:
        raw = http_get(source["url"])
        root = ET.fromstring(raw)

        rss_items = root.findall(".//item")

        if rss_items:
            for item in rss_items:

                title = element_text(
                    item,
                    ["title", "{*}title"]
                )

                link = element_text(
                    item,
                    ["link", "{*}link"]
                )

                description = element_text(
                    item,
                    [
                        "description",
                        "{*}description",
                        "summary",
                        "{*}summary",
                    ]
                )

                if title and link:
                    items.append(
                        {
                            "title": strip_html(title),
                            "summary": strip_html(description),
                            "link": link.strip(),
                            "source": source["name"],
                        }
                    )

        else:
            entries = root.findall(".//{*}entry")

            for entry in entries:

                title = element_text(
                    entry,
                    ["{*}title", "title"]
                )

                summary = element_text(
                    entry,
                    [
                        "{*}summary",
                        "{*}content",
                        "summary",
                    ]
                )

                link = ""

                for link_node in entry.findall("{*}link"):
                    href = link_node.attrib.get("href")

                    if href:
                        link = href
                        break

                if title and link:
                    items.append(
                        {
                            "title": strip_html(title),
                            "summary": strip_html(summary),
                            "link": link.strip(),
                            "source": source["name"],
                        }
                    )

    except Exception as exc:
        log(f"Feed error [{source['name']}]: {exc}")

    return items


# =========================================================
# BASIC FILTER
# =========================================================

def is_potentially_relevant(item):
    combined = (
        f"{item.get('title', '')} "
        f"{item.get('summary', '')}"
    ).lower()

    return any(keyword.lower() in combined for keyword in KEYWORDS)


# =========================================================
# OPENAI ARABIC EDITOR
# =========================================================

def extract_openai_text(data):
    output = data.get("output", [])

    for item in output:
        for content in item.get("content", []):
            if content.get("type") == "output_text":
                text = content.get("text", "")

                if text:
                    return text.strip()

    return ""


def create_arabic_post(item):
    if not OPENAI_API_KEY:
        log("OPENAI_API_KEY is missing.")
        return None

    prompt = f"""
أنت محرر أخبار مالية محترف لقناة GOLD HUNTER FX NEWS.

مهمتك تقييم الخبر التالي.

العنوان:
{item['title']}

الملخص المتوفر:
{item['summary'][:2500]}

المصدر:
{item['source']}

قواعد صارمة:

1. إذا لم يكن الخبر مهماً للأسواق أو الذهب أو الدولار أو النفط أو السندات
   أو وول ستريت أو السياسة النقدية أو المخاطر الجيوسياسية:
   أرجع فقط كلمة:
   SKIP

2. إذا كان مهماً، اكتب منشوراً عربياً مختصراً واحترافياً.

3. الخبر يجب أن يكون بالعربية.

4. إذا كان عاجلاً وشديد التأثير ابدأ:
🔴 عاجل

5. إذا كان تحديثاً مهماً للأسواق وليس خبراً عاجلاً ابدأ:
🟨 تحديث الأسواق

6. أسلوب الخبر يجب أن يشبه نشرات الأخبار المالية الاحترافية.

مثال أسلوب:
🟥 مؤشرات وول ستريت تغلق على تراجع جماعي، وسط ضغوط على أسهم التكنولوجيا وارتفاع النفط.

7. وضّح سبب الحركة فقط إذا كان السبب موجوداً أو مدعوماً بالنص.
لا تخترع أسباباً.

8. إذا كان الخبر تصريحاً، اذكر بوضوح من هو صاحب التصريح.

9. في الأخبار الجيوسياسية:
- لا تحول الإشاعة إلى حقيقة.
- إذا كانت المعلومة أولية أو غير مؤكدة، اذكر ذلك بوضوح.

10. بعد الخبر أضف:

التأثير المحتمل على الذهب:
ثم اختر فقط واحداً:
إيجابي للذهب
سلبي للذهب
محايد
غير واضح

11. هذا تحليل خبري عام فقط.

12. ممنوع منعاً باتاً:
BUY
SELL
توصية شراء
توصية بيع
سعر دخول
وقف خسارة
جني أرباح
Take Profit
Stop Loss
أهداف تداول

13. لا تضع وقت نشر الخبر.

14. لا تكتب اسم المصدر لأن البرنامج سيضيفه تلقائياً.

15. لا تكتب الرابط لأن البرنامج سيضيفه تلقائياً.

16. اختم النص بدون أي توصية تداول.

أرجع المنشور فقط أو SKIP.
"""

    payload = {
        "model": OPENAI_MODEL,
        "input": prompt,
        "max_output_tokens": 500,
    }

    body = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {OPENAI_API_KEY}",
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(
            request,
            timeout=45
        ) as response:

            data = json.loads(
                response.read().decode("utf-8")
            )

        text = extract_openai_text(data)

        if not text:
            return None

        if text.strip().upper() == "SKIP":
            return None

        banned = [
            "توصية شراء",
            "توصية بيع",
            "سعر الدخول",
            "وقف الخسارة",
            "جني الأرباح",
            "take profit",
            "stop loss",
            " buy ",
            " sell ",
        ]

        check_text = f" {text.lower()} "

        if any(term in check_text for term in banned):
            log("AI output rejected because it looked like a trading recommendation.")
            return None

        return text.strip()

    except Exception as exc:
        log(f"OpenAI error: {exc}")
        return None


# =========================================================
# TELEGRAM
# =========================================================

def send_telegram(text, source, link):
    if not TELEGRAM_BOT_TOKEN:
        log("TELEGRAM_BOT_TOKEN missing.")
        return False

    if not TELEGRAM_CHANNEL_ID:
        log("TELEGRAM_CHANNEL_ID missing.")
        return False

    final_message = (
        f"{text}\n\n"
        f"المصدر: {source}\n"
        f"{link}\n\n"
        f"GOLD HUNTER FX NEWS"
    )

    # Telegram sendMessage limit is 4096 characters.
    if len(final_message) > 4000:
        final_message = final_message[:3950] + "\n\nGOLD HUNTER FX NEWS"

    url = (
        f"https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    )

    payload = urllib.parse.urlencode(
        {
            "chat_id": TELEGRAM_CHANNEL_ID,
            "text": final_message,
            "disable_web_page_preview": "true",
        }
    ).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "User-Agent": USER_AGENT,
        },
    )

    try:
        with urllib.request.urlopen(
            request,
            timeout=20
        ) as response:

            result = json.loads(
                response.read().decode("utf-8")
            )

        return bool(result.get("ok"))

    except Exception as exc:
        log(f"Telegram error: {exc}")
        return False


# =========================================================
# BOT CYCLE
# =========================================================

def fetch_all_news():
    all_items = []

    for source in NEWS_FEEDS:
        items = parse_feed(source)

        log(
            f"{source['name']}: "
            f"{len(items)} items"
        )

        all_items.extend(items)

    return all_items


def first_run_baseline():
    """
    On first startup, mark existing stories as already seen.
    This prevents the bot from flooding the channel with old news.
    """

    seen = load_seen()

    if seen:
        return seen

    log("First run detected. Creating news baseline...")

    items = fetch_all_news()

    baseline = []

    for item in items:
        item_id = make_id(
            item["title"],
            item["link"]
        )

        baseline.append(
            {
                "id": item_id,
                "title": item["title"],
            }
        )

    baseline = baseline[-MAX_SEEN:]

    save_seen(baseline)

    log(
        f"Baseline created with "
        f"{len(baseline)} existing stories."
    )

    return baseline


def run_cycle():
    seen = load_seen()

    seen_ids = {
        item["id"]
        for item in seen
        if "id" in item
    }

    recent_titles = [
        item.get("title", "")
        for item in seen
    ]

    items = fetch_all_news()

    new_candidates = []

    for item in items:

        item_id = make_id(
            item["title"],
            item["link"]
        )

        if item_id in seen_ids:
            continue

        if duplicate_title(
            item["title"],
            recent_titles
        ):
            seen.append(
                {
                    "id": item_id,
                    "title": item["title"],
                }
            )

            seen_ids.add(item_id)
            continue

        if not is_potentially_relevant(item):
            seen.append(
                {
                    "id": item_id,
                    "title": item["title"],
                }
            )

            seen_ids.add(item_id)
            continue

        new_candidates.append(
            (item_id, item)
        )

    if not new_candidates:
        save_seen(seen)
        log("No new relevant news.")
        return

    log(
        f"{len(new_candidates)} "
        f"new candidate stories."
    )

    posts_sent = 0

    for item_id, item in new_candidates:

        # Mark before AI processing to avoid loops
        seen.append(
            {
                "id": item_id,
                "title": item["title"],
            }
        )

        seen_ids.add(item_id)
        recent_titles.append(item["title"])

        arabic_post = create_arabic_post(item)

        if not arabic_post:
            continue

        success = send_telegram(
            arabic_post,
            item["source"],
            item["link"],
        )

        if success:
            posts_sent += 1

            log(
                f"Published: "
                f"{item['title'][:100]}"
            )

        if posts_sent >= MAX_POSTS_PER_CYCLE:
            log(
                "Maximum posts for this cycle reached."
            )
            break

        # Small delay between Telegram posts
        time.sleep(2)

    save_seen(seen)

    log(
        f"Cycle completed. "
        f"Posts sent: {posts_sent}"
    )


# =========================================================
# MAIN
# =========================================================

def validate_config():
    missing = []

    if not TELEGRAM_BOT_TOKEN:
        missing.append("TELEGRAM_BOT_TOKEN")

    if not TELEGRAM_CHANNEL_ID:
        missing.append("TELEGRAM_CHANNEL_ID")

    if not OPENAI_API_KEY:
        missing.append("OPENAI_API_KEY")

    if missing:
        log(
            "Missing environment variables: "
            + ", ".join(missing)
        )

        return False

    return True


def main():
    log("=" * 60)
    log("GOLD HUNTER FX NEWS BOT STARTING")
    log(f"Polling interval: {POLL_SECONDS} seconds")
    log(f"OpenAI model: {OPENAI_MODEL}")
    log("=" * 60)

    if not validate_config():
        log("Bot cannot start until variables are configured.")

        while True:
            time.sleep(60)

    first_run_baseline()


    log("Bot is LIVE.")

    while True:
        try:
            run_cycle()

        except Exception as exc:
            log(f"Unexpected cycle error: {exc}")

        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
