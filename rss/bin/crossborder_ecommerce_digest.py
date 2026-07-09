#!/usr/bin/env python3
import argparse
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from email.header import Header
from pathlib import Path


STATE_PATH = os.environ.get("CROSSBORDER_STATE_PATH", "/opt/apps/openclaw-rss-digest/state/crossborder-ecommerce-seen.json")
NTFY_URL = os.environ.get("CROSSBORDER_NTFY_URL", os.environ.get("NTFY_URL", "http://172.24.184.10/crossborder-digest"))
USER_AGENT = os.environ.get("CROSSBORDER_USER_AGENT", "OpenClaw Crossborder Digest/1.0 (+https://openclaw.chatapi.fun/openclaw-digest)")
DEEPSEEK_API_URL = os.environ.get("DEEPSEEK_API_URL", "https://opencode.ai/zen/go/v1/chat/completions")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-pro")
DEEPSEEK_API_KEY_PATH = os.environ.get(
    "DEEPSEEK_API_KEY_PATH",
    "/home/bulingbuling689/.openclaw/secrets/deepseek-api-key",
)
DEEPSEEK_TIMEOUT = int(os.environ.get("DEEPSEEK_TIMEOUT", "45"))
DEEPSEEK_USER_AGENT = os.environ.get("DEEPSEEK_USER_AGENT", "OpenClaw-Digest/1.0")

GOOGLE_NEWS_CN = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
    {
        "q": "跨境电商 亚马逊 OR TikTok Shop OR Temu OR Shopify",
        "hl": "zh-CN",
        "gl": "CN",
        "ceid": "CN:zh-Hans",
    }
)
GOOGLE_NEWS_EN = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
    {
        "q": '"cross-border ecommerce" OR "Amazon seller" OR "TikTok Shop" OR Temu OR Shopify',
        "hl": "en-US",
        "gl": "US",
        "ceid": "US:en",
    }
)

FEEDS = [
    {
        "name": "Shopify Changelog",
        "url": "https://shopify.dev/changelog/feed.xml",
        "type": "official",
    },
    {
        "name": "BigCommerce Changelog",
        "url": "https://docs.bigcommerce.com/developer/changelog.rss",
        "type": "official",
    },
    {
        "name": "Amazon Ads API Release Notes",
        "url": "https://d3a0d0y2hgofx6.cloudfront.net/rss/en-us/ad-api-rss.xml",
        "type": "official",
    },
    {
        "name": "Stripe Status",
        "url": "https://www.stripestatus.com/history.rss",
        "type": "status",
    },
    {
        "name": "知无不言",
        "url": "https://www.wearesellers.com/feed/",
        "type": "community",
    },
    {
        "name": "海跨境资讯",
        "url": "http://www.hakuajing.com/feed/rss.php?mid=21",
        "type": "news",
    },
    {
        "name": "Google News CN",
        "url": GOOGLE_NEWS_CN,
        "type": "news",
    },
    {
        "name": "Google News EN",
        "url": GOOGLE_NEWS_EN,
        "type": "news",
    },
]

KEYWORDS = [
    ("amazon", ["amazon", "亚马逊", "fba"]),
    ("tiktok-shop", ["tiktok shop", "tik tok shop", "tiktok商城"]),
    ("temu", ["temu"]),
    ("shein", ["shein"]),
    ("shopify", ["shopify", "独立站"]),
    ("crossborder", ["cross-border ecommerce", "cross border ecommerce", "跨境电商"]),
    ("seller", ["seller", "卖家"]),
    ("policy", ["policy", "政策", "compliance", "合规"]),
    ("logistics", ["fulfillment", "物流", "关税", "vat", "ioss"]),
    ("ads", ["advertising", "ads", "广告"]),
]
BLOCKED_TERMS = ["培训", "课程", "招商", "代运营", "直播", "下载", "白皮书"]


def strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def parse_date(value: str) -> str:
    if not value:
        return ""
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sanitize_xml(data: bytes) -> str:
    text = data.decode("utf-8", "replace")
    return re.sub(r"[^\x09\x0A\x0D\x20-\uD7FF\uE000-\uFFFD]", "", text)


def date_sort_key(item: dict) -> float:
    try:
        return datetime.fromisoformat(item.get("published", "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def is_recent(item: dict, days: int) -> bool:
    if not item.get("published"):
        return True
    try:
        dt = datetime.fromisoformat(item["published"].replace("Z", "+00:00"))
    except ValueError:
        return True
    return dt >= datetime.now(timezone.utc) - timedelta(days=days)


def child_text(element: ET.Element, names: list[str]) -> str:
    for name in names:
        found = element.find(name)
        if found is not None and found.text:
            return found.text.strip()
    return ""


def atom_link(element: ET.Element) -> str:
    for link in element.findall("{http://www.w3.org/2005/Atom}link"):
        href = link.attrib.get("href")
        if href:
            return href.strip()
    return ""


def parse_feed(data: bytes, source_name: str, source_type: str) -> list[dict]:
    root = ET.fromstring(sanitize_xml(data))
    items: list[dict] = []
    rss_items = root.findall("./channel/item")
    atom_items = root.findall("{http://www.w3.org/2005/Atom}entry")

    for item in rss_items:
        title = strip_html(child_text(item, ["title"]))
        link = child_text(item, ["link", "guid"])
        summary = strip_html(child_text(item, ["description", "{http://purl.org/rss/1.0/modules/content/}encoded"]))
        published = parse_date(child_text(item, ["pubDate", "published", "updated", "{http://purl.org/dc/elements/1.1/}date"]))
        if title and link:
            items.append(
                {
                    "id": f"{source_name}:{link}",
                    "title": title,
                    "link": link,
                    "summary": summary,
                    "published": published,
                    "source": source_name,
                    "source_type": source_type,
                }
            )

    for item in atom_items:
        title = strip_html(child_text(item, ["{http://www.w3.org/2005/Atom}title"]))
        link = atom_link(item)
        summary = strip_html(
            child_text(
                item,
                [
                    "{http://www.w3.org/2005/Atom}summary",
                    "{http://www.w3.org/2005/Atom}content",
                ],
            )
        )
        published = parse_date(
            child_text(
                item,
                [
                    "{http://www.w3.org/2005/Atom}published",
                    "{http://www.w3.org/2005/Atom}updated",
                ],
            )
        )
        if title and link:
            items.append(
                {
                    "id": f"{source_name}:{link}",
                    "title": title,
                    "link": link,
                    "summary": summary,
                    "published": published,
                    "source": source_name,
                    "source_type": source_type,
                }
            )
    return items


def select_candidates(
    items: list[dict],
    seen: set[str],
    recent_days: int,
    max_new: int,
    per_source_limit: int = 2,
) -> list[dict]:
    selected: list[dict] = []
    by_source: dict[str, int] = {}
    eligible = [item for item in items if item["id"] not in seen and is_recent(item, recent_days)]
    eligible.sort(key=date_sort_key, reverse=True)
    for item in eligible:
        source = item["source"]
        if by_source.get(source, 0) >= per_source_limit:
            continue
        selected.append(item)
        by_source[source] = by_source.get(source, 0) + 1
        if len(selected) >= max_new:
            break
    return selected


def load_seen(path: str) -> set[str]:
    try:
        return set(json.loads(Path(path).read_text()))
    except FileNotFoundError:
        return set()


def save_seen(path: str, seen: set[str]) -> None:
    state_path = Path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(sorted(seen), ensure_ascii=False, indent=2))


def should_push(item: dict) -> tuple[bool, str]:
    text = f"{item.get('title', '')} {item.get('summary', '')}".lower()
    for term in BLOCKED_TERMS:
        if term.lower() in text:
            return False, f"blocked:{term}"
    if item.get("source_type") in {"official", "status"}:
        return True, f"source:{item.get('source_type')}"
    for label, terms in KEYWORDS:
        if any(term.lower() in text for term in terms):
            return True, f"keyword:{label}"
    return False, "no_keyword"


def ntfy_display_message(message: str, max_bytes: int = 3800) -> str:
    suffix = "\n\n[内容过长，已截断。完整内容见原文链接。]"
    raw = message.encode("utf-8")
    if len(raw) <= max_bytes:
        return message
    budget = max_bytes - len(suffix.encode("utf-8"))
    return raw[:budget].decode("utf-8", "ignore").rstrip() + suffix


def fetch_url(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def collect_items() -> tuple[list[dict], list[str]]:
    items: list[dict] = []
    errors: list[str] = []
    for feed in FEEDS:
        try:
            data = fetch_url(feed["url"])
            parsed = parse_feed(data, feed["name"], feed["type"])
            items.extend(parsed)
            print(f"FETCH_OK source={feed['name']} count={len(parsed)}")
        except Exception as exc:
            errors.append(f"{feed['name']}: {type(exc).__name__}: {exc}")
            print(f"FETCH_FAILED source={feed['name']} error={type(exc).__name__}: {exc}")
    return items, errors


def compact_text(value: str, max_chars: int = 900) -> str:
    text = strip_html(value or "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rstrip() + "..."


def dedupe_text_key(value: str) -> str:
    text = compact_text(value or "", 1200).lower()
    return re.sub(r"[\W_]+", "", text, flags=re.UNICODE)


def original_text(item: dict) -> str:
    title = compact_text(item.get("title") or "", 220)
    summary = compact_text(item.get("summary") or "", 900)
    if title and summary:
        if dedupe_text_key(title) == dedupe_text_key(summary):
            return title
        return f"{title}\n\n{summary}"
    return title or summary or "原文未提供摘要，请打开来源链接查看。"


def read_deepseek_api_key() -> str:
    env_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if env_key:
        return env_key
    try:
        return Path(DEEPSEEK_API_KEY_PATH).read_text(encoding="utf-8").strip()
    except Exception as exc:
        print(f"CROSSBORDER_AI_KEY_READ_FAILED type={type(exc).__name__}")
        return ""


def fallback_ai_digest() -> dict:
    return {
        "chinese": "模型翻译暂不可用，请查看英文原文和来源链接。",
        "ai_comment": "模型点评暂不可用；这条信息仅按当前跨境电商规则推送。",
    }


def parse_ai_digest(content: str) -> dict | None:
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", content, re.S)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    chinese = compact_text(str(data.get("chinese") or data.get("translation") or ""), 900)
    ai_comment = compact_text(str(data.get("ai_comment") or data.get("comment") or ""), 360)
    if not chinese or not ai_comment:
        return None
    return {"chinese": chinese, "ai_comment": ai_comment}


def deepseek_crossborder_digest(item: dict, source_text: str) -> dict:
    api_key = read_deepseek_api_key()
    if not api_key:
        print("CROSSBORDER_AI_SKIPPED missing_api_key")
        return fallback_ai_digest()
    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是跨境电商情报编辑。把原文忠实翻译成中文，并给出面向跨境电商从业者的短评。"
                    "只输出 JSON：{\"chinese\":\"...\",\"ai_comment\":\"...\"}。"
                    "中文翻译保留事实，不要编造；AI点评用2到4句说明影响谁、为什么重要、是否需要行动。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"来源：{item.get('source') or 'unknown'}\n"
                    f"标题：{item.get('title') or ''}\n"
                    f"链接：{item.get('link') or ''}\n"
                    f"时间：{item.get('published') or 'unknown'}\n\n"
                    f"原文：\n{source_text}"
                ),
            },
        ],
        "response_format": {"type": "json_object"},
        "thinking": {"type": "disabled"},
        "temperature": 0.2,
        "max_tokens": 700,
    }
    req = urllib.request.Request(
        DEEPSEEK_API_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": DEEPSEEK_USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=DEEPSEEK_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"].get("content", "")
    except Exception as exc:
        print(f"CROSSBORDER_AI_FAILED type={type(exc).__name__}")
        return fallback_ai_digest()
    parsed = parse_ai_digest(content)
    if not parsed:
        print("CROSSBORDER_AI_PARSE_FAILED")
        return fallback_ai_digest()
    return parsed


def format_message(item: dict, reason: str) -> str:
    source_text = original_text(item)
    ai_digest = deepseek_crossborder_digest(item, source_text)
    source = item.get("source") or "unknown"
    link = item.get("link") or ""
    published = item.get("published") or "unknown"
    return "\n\n".join(
        [
            "跨境电商",
            f"原文：\n{ai_digest['chinese']}",
            f"来源：\n{source}：{link}",
            f"AI点评：\n{ai_digest['ai_comment']}",
            f"时间：\n{published}",
        ]
    )


def ntfy_header_value(value: str) -> str:
    try:
        value.encode("latin-1")
        return value
    except UnicodeEncodeError:
        return Header(value, "utf-8").encode()


def send_ntfy(message: str) -> None:
    req = urllib.request.Request(
        NTFY_URL,
        data=ntfy_display_message(message).encode("utf-8"),
        method="POST",
        headers={
            "Title": ntfy_header_value("跨境电商"),
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", default=STATE_PATH)
    parser.add_argument("--max-new", type=int, default=30)
    parser.add_argument("--max-push", type=int, default=6)
    parser.add_argument("--recent-days", type=int, default=14)
    parser.add_argument("--bootstrap", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    seen = load_seen(args.state)
    items, errors = collect_items()
    candidates = select_candidates(items, seen, args.recent_days, args.max_new)

    if args.bootstrap:
        seen.update(item["id"] for item in items)
        save_seen(args.state, seen)
        print(f"Bootstrapped {len(items)} crossborder items; fetch_errors={len(errors)}.")
        return 0

    pushed = 0
    for item in candidates:
        source = item["source"]
        push, reason = should_push(item)
        print(f"FILTER source={source} reason={reason} title={item['title']}")
        if args.dry_run:
            continue
        if not push:
            seen.add(item["id"])
            save_seen(args.state, seen)
            continue
        send_ntfy(format_message(item, reason))
        seen.add(item["id"])
        save_seen(args.state, seen)
        pushed += 1
        print(f"Sent: {item['title']}")
        if pushed >= args.max_push:
            break
    print(f"Pushed {pushed}/{len(candidates)} crossborder candidate items; fetch_errors={len(errors)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
