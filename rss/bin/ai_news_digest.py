#!/usr/bin/env python3
import argparse
import email.utils
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path


TOPIC_TITLE = "AI资讯"
STATE_PATH = Path(os.environ.get("AI_NEWS_STATE_PATH", "/opt/apps/openclaw-rss-digest/state/ai-news-seen.json"))
NTFY_URL = os.environ.get("NTFY_URL", "http://172.24.184.10/ai-news-digest")
DEEPSEEK_API_URL = os.environ.get("DEEPSEEK_API_URL", "https://opencode.ai/zen/go/v1/chat/completions")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-pro")
DEEPSEEK_API_KEY_PATH = os.environ.get(
    "DEEPSEEK_API_KEY_PATH",
    "/home/bulingbuling689/.openclaw/secrets/deepseek-api-key",
)
DEEPSEEK_TIMEOUT = int(os.environ.get("DEEPSEEK_TIMEOUT", "45"))
USER_AGENT = os.environ.get("AI_NEWS_USER_AGENT", "OpenClaw-AI-News-Digest/1.0")
MAX_NTFY_BYTES = 3800


FEEDS = [
    ("TLDR AI", "https://bullrich.dev/tldr-rss/ai.rss"),
    ("The Rundown AI", "https://rss.beehiiv.com/feeds/2R3C6Bt5wj.xml"),
    ("Ben's Bites", "https://www.bensbites.com/feed"),
    ("There's An AI For That", "https://rss.beehiiv.com/feeds/22I6c0vJXV.xml"),
]


SOURCE_WEIGHT = {
    "TLDR AI": 9,
    "The Rundown AI": 8,
    "Ben's Bites": 7,
    "There's An AI For That": 7,
}


KEYWORD_WEIGHT = [
    (8, re.compile(r"\b(gpt|openai|claude|gemini|deepmind|llama|mistral|qwen)\b", re.I)),
    (7, re.compile(r"\b(agent|agents|tool use|computer use|workflow|mcp)\b", re.I)),
    (6, re.compile(r"\b(api|sdk|developer|model|reasoning|multimodal|inference)\b", re.I)),
    (5, re.compile(r"\b(launch|release|announc|preview|benchmark|state of the art|sota)\b", re.I)),
    (4, re.compile(r"\b(funding|acquisition|regulation|policy|enterprise|startup)\b", re.I)),
]


def strip_html(value: str) -> str:
    value = re.sub(r"(?is)<(script|style).*?</\1>", " ", value or "")
    value = re.sub(r"(?s)<[^>]+>", " ", value)
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def child_text(element: ET.Element, names: tuple[str, ...]) -> str:
    for child in list(element):
        local = child.tag.rsplit("}", 1)[-1].lower()
        if local in names:
            return strip_html("".join(child.itertext()))
    return ""


def child_link(element: ET.Element) -> str:
    for child in list(element):
        local = child.tag.rsplit("}", 1)[-1].lower()
        if local == "link":
            href = child.attrib.get("href", "").strip()
            if href:
                return href
            text = (child.text or "").strip()
            if text:
                return text
    for child in list(element):
        local = child.tag.rsplit("}", 1)[-1].lower()
        if local == "guid":
            text = (child.text or "").strip()
            if text.startswith(("http://", "https://")):
                return html.unescape(text)
    return ""


def parse_feed_xml(source: str, feed_url: str, data: bytes) -> list[dict]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return parse_feed_regex(source, feed_url, data)

    items = []
    for element in root.iter():
        local = element.tag.rsplit("}", 1)[-1].lower()
        if local not in {"item", "entry"}:
            continue
        title = child_text(element, ("title",))
        link = child_link(element)
        summary = child_text(element, ("description", "summary", "content", "encoded"))
        published = child_text(element, ("pubdate", "published", "updated", "date"))
        if not title or not link:
            continue
        items.append(normalize_item(source, feed_url, title, link, summary, published))
    return items


def parse_feed_regex(source: str, feed_url: str, data: bytes) -> list[dict]:
    text = data.decode("utf-8", "ignore")
    blocks = re.findall(r"(?is)<item\b.*?</item>|<entry\b.*?</entry>", text)
    items = []
    for block in blocks:
        title = first_tag(block, "title")
        link = first_tag(block, "link") or first_href(block) or first_tag(block, "guid")
        summary = first_tag(block, "description") or first_tag(block, "summary") or first_tag(block, "content")
        published = first_tag(block, "pubDate") or first_tag(block, "published") or first_tag(block, "updated")
        if title and link:
            items.append(normalize_item(source, feed_url, title, link, summary, published))
    return items


def first_tag(block: str, tag: str) -> str:
    match = re.search(rf"(?is)<(?:[a-z0-9_:-]+:)?{re.escape(tag)}\b[^>]*>(.*?)</(?:[a-z0-9_:-]+:)?{re.escape(tag)}>", block)
    return strip_html(match.group(1)) if match else ""


def first_href(block: str) -> str:
    match = re.search(r'(?is)<link\b[^>]*\bhref=["\']([^"\']+)["\']', block)
    return html.unescape(match.group(1)).strip() if match else ""


def normalize_item(source: str, feed_url: str, title: str, link: str, summary: str, published: str) -> dict:
    title = strip_html(title)
    link = html.unescape(link).strip()
    summary = strip_html(summary)
    published = strip_html(published)
    identity = link or f"{source}:{title}"
    item_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return {
        "id": item_id,
        "source": source,
        "feed_url": feed_url,
        "title": title,
        "link": link,
        "summary": summary,
        "published": published,
    }


def load_seen(path: Path = STATE_PATH) -> set[str]:
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return set()
    except json.JSONDecodeError:
        return set()
    if isinstance(data, list):
        return set(str(x) for x in data)
    return set(str(x) for x in data.get("seen", []))


def save_seen(path: Path, seen: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "updated_at": int(time.time()), "seen": sorted(seen)[-1000:]}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def fetch_feed(source: str, url: str, timeout: int = 20) -> list[dict]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(4 * 1024 * 1024)
    return parse_feed_xml(source, url, data)


def fetch_all(feeds: list[tuple[str, str]] = FEEDS, timeout: int = 8) -> list[dict]:
    items = []
    for source, url in feeds:
        try:
            items.extend(fetch_feed(source, url, timeout=timeout))
        except Exception as exc:
            print(f"[warn] feed failed: {source} {url}: {exc}", file=sys.stderr)
    return items


def parsed_timestamp(value: str) -> float:
    if not value:
        return 0
    try:
        return email.utils.parsedate_to_datetime(value).timestamp()
    except Exception:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
        try:
            return time.mktime(time.strptime(value.replace("+00:00", "Z"), fmt))
        except Exception:
            continue
    return 0


def score_item(item: dict) -> int:
    text = f"{item.get('title', '')} {item.get('summary', '')}"
    score = SOURCE_WEIGHT.get(item.get("source", ""), 3)
    for weight, pattern in KEYWORD_WEIGHT:
        if pattern.search(text):
            score += weight
    score += freshness_score(item.get("published", ""))
    return score


def has_original_text(item: dict) -> bool:
    return bool(strip_html(item.get("summary", "")))


def freshness_score(published: str) -> int:
    timestamp = parsed_timestamp(published)
    if not timestamp:
        return 0
    age_days = max(0, (time.time() - timestamp) / 86400)
    if age_days <= 7:
        return 18
    if age_days <= 14:
        return 12
    if age_days <= 30:
        return 5
    if age_days <= 60:
        return 0
    return -18


def select_items(items: list[dict], seen: set[str], max_new: int, max_items: int) -> list[dict]:
    unique = {}
    for item in items:
        if item["id"] in seen:
            continue
        if not has_original_text(item):
            continue
        unique.setdefault(item["id"], item)
    candidates = list(unique.values())
    candidates.sort(key=lambda item: (score_item(item), parsed_timestamp(item.get("published", ""))), reverse=True)
    selected = []
    skipped = []
    source_counts = {}
    per_source_limit = 2
    for item in candidates:
        source = item.get("source", "")
        if source_counts.get(source, 0) >= per_source_limit:
            skipped.append(item)
            continue
        selected.append(item)
        source_counts[source] = source_counts.get(source, 0) + 1
        if len(selected) >= max_items:
            return selected
    for item in skipped:
        selected.append(item)
        if len(selected) >= max_items:
            break
    return selected


def truncate(value: str, limit: int) -> str:
    value = strip_html(value)
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def fallback_comment(item: dict) -> str:
    source = item.get("source", "")
    title = item.get("title", "")
    if source in {"OpenAI News", "Google AI Blog", "Hugging Face Blog"}:
        return "官方或平台侧更新，适合关注模型能力、API 变化和可展示的 AI 应用机会。"
    if source.startswith("arXiv"):
        return "研究进展信号，适合观察未来模型能力和工程实现方向，但需要二次筛选可落地价值。"
    if source in {"TechCrunch AI", "VentureBeat AI", "The Decoder"}:
        return "产业侧动态，适合判断产品化趋势、竞争格局和面试时可聊的 AI 应用方向。"
    if "agent" in title.lower():
        return "Agent 相关信息，和自动化工作流、工具调用、作品集展示关联度较高。"
    return "值得作为 AI 资讯线索跟踪，后续可结合产品和工程场景判断价值。"


def build_fallback_digest(items: list[dict]) -> str:
    item = items[0]
    title = strip_html(item.get("title", ""))
    summary = strip_html(item.get("summary", ""))
    topic_hint = title or summary or "AI 行业新动态"
    brief = (
        f"{item['source']} 出现一条 AI 新动态，核心主题是“{truncate(topic_hint, 70)}”。"
        "这类信息适合用来观察模型能力、Agent 工程和 AI 产品方向的变化，建议打开来源快速判断是否值得深入跟进。"
    )
    brief = truncate(brief, 160)
    return "\n".join(
        [
            TOPIC_TITLE,
            "",
            f"快讯：{brief}",
            f"来源：{item['source']}",
            f"链接：{item['link']}",
            f"时间：{item.get('published') or '未知'}",
        ]
    )


def build_direct_message(item: dict, chinese: str, ai_comment: str) -> str:
    source = strip_html(item.get("source", "")) or "未知"
    link = item.get("link", "") or ""
    published = strip_html(item.get("published", "")) or "未知"
    translated = strip_html(chinese)
    comment = strip_html(ai_comment)
    return "\n".join(
        [
            TOPIC_TITLE,
            "",
            "原文：",
            translated,
            "",
            "来源：",
            f"{source}：{link}",
            "",
            "AI点评：",
            comment,
            "",
            "时间：",
            published,
        ]
    )


def read_deepseek_api_key() -> str:
    env_key = os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENCODE_API_KEY")
    if env_key:
        return env_key.strip()
    try:
        return Path(DEEPSEEK_API_KEY_PATH).read_text().strip()
    except FileNotFoundError:
        return ""


def model_field_messages(item: dict) -> list[dict]:
    compact = {
        "source": item["source"],
        "title": item["title"],
        "short_news": truncate(item.get("summary", ""), 1200),
        "link": item["link"],
        "published": item.get("published", ""),
    }
    prompt = (
        "你是 AI 行业短讯编辑。请基于下面的标题和 RSS 短讯，输出中文短讯和 AI点评。\n"
        "要求：\n"
        "- 只输出 JSON，不要输出 Markdown，不要输出 JSON 之外的文字\n"
        "- JSON 格式必须是 {\"chinese\":\"...\",\"ai_comment\":\"...\"}\n"
        "- chinese 字段：把 title 和 short_news 合并翻译为一段中文短讯，保留事实，不要扩写，不要省略关键实体\n"
        "- ai_comment 字段：1到2句话，40到90个中文字符\n"
        "- ai_comment 不要摘要原文，不要复述标题\n"
        "- ai_comment 重点判断它为什么值得看，或对开发者、Agent、AI产品有什么影响\n"
        "- 不要编造标题和 RSS 短讯没有的信息\n\n"
        "资讯 JSON：\n"
        + json.dumps(compact, ensure_ascii=False)
    )
    return [
        {"role": "system", "content": "你只输出 JSON，不解释过程。"},
        {"role": "user", "content": prompt},
    ]


def ai_comment_messages(item: dict) -> list[dict]:
    return model_field_messages(item)


def deepseek_messages(items: list[dict]) -> list[dict]:
    item = items[0]
    compact = {
        "source": item["source"],
        "title": item["title"],
        "summary": truncate(item.get("summary", ""), 900),
        "link": item["link"],
        "published": item.get("published", ""),
    }
    prompt = (
        "你是 AI 行业快讯编辑。请基于下面的英文/中文资讯，生成一条中文短资讯。\n"
        "要求：\n"
        "- 严格使用这个格式：AI资讯、空行、快讯、来源、链接、时间\n"
        "- 快讯正文只写一段中文，80到160字\n"
        "- 写清楚发生了什么，以及对开发者/AI产品/行业的意义\n"
        "- 不要写‘本文’‘文章’‘作者认为’\n"
        "- 不要编号，不要列表，不要 Markdown\n"
        "- 不要出现‘原文：’‘中文：’‘AI点评：’\n"
        "- 不要编造原文没有的信息\n\n"
        "输出格式：\n"
        "AI资讯\n\n"
        "快讯：<80到160字中文短资讯>\n"
        "来源：<source>\n"
        "链接：<link>\n"
        "时间：<published>\n\n"
        "资讯 JSON：\n"
        + json.dumps(compact, ensure_ascii=False)
    )
    return [
        {"role": "system", "content": "你只输出最终推送正文，不解释过程。"},
        {"role": "user", "content": prompt},
    ]

def build_ai_comment_payload(item: dict) -> dict:
    return {
        "model": DEEPSEEK_MODEL,
        "messages": model_field_messages(item),
        "response_format": {"type": "json_object"},
        "thinking": {"type": "disabled"},
        "temperature": 0.2,
        "max_tokens": 900,
    }


def parse_model_fields(content: str) -> dict | None:
    match = re.search(r"\{.*\}", content or "", flags=re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    chinese = strip_html(str(data.get("chinese") or ""))
    comment = strip_html(str(data.get("ai_comment") or ""))
    if not chinese or not comment:
        return None
    forbidden = ("原文：", "中文：", "AI点评：", "1. ", "2. ", "- ")
    if any(token in comment for token in forbidden):
        return None
    return {"chinese": chinese, "ai_comment": truncate(comment, 120)}


def parse_ai_comment(content: str) -> str | None:
    fields = parse_model_fields(content)
    if not fields:
        return None
    return fields["ai_comment"]


def build_model_fields(item: dict) -> dict | None:
    api_key = read_deepseek_api_key()
    if not api_key:
        print("[warn] AI fields skipped: missing_api_key", file=sys.stderr)
        return None
    payload = build_ai_comment_payload(item)
    req = urllib.request.Request(
        DEEPSEEK_API_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=DEEPSEEK_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"[warn] AI fields failed: {exc}", file=sys.stderr)
        return None
    content = data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
    fields = parse_model_fields(content)
    if not fields:
        print("[warn] AI fields parse failed", file=sys.stderr)
        return None
    return fields


def build_ai_comment(item: dict) -> str | None:
    fields = build_model_fields(item)
    if not fields:
        return None
    return fields["ai_comment"]


def build_model_digest(items: list[dict]) -> str | None:
    api_key = read_deepseek_api_key()
    if not api_key:
        return None
    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": deepseek_messages(items),
        "temperature": 0.2,
        "max_tokens": 500,
    }
    req = urllib.request.Request(
        DEEPSEEK_API_URL,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=DEEPSEEK_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"[warn] model digest failed: {exc}", file=sys.stderr)
        return None
    content = data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
    forbidden = ("原文：", "中文：", "AI点评：", "1. ", "2. ")
    if not content or "AI资讯" not in content or "快讯：" not in content or any(token in content for token in forbidden):
        return None
    return content

def ntfy_display_message(message: str, max_bytes: int = MAX_NTFY_BYTES) -> str:
    raw = message.encode("utf-8")
    if len(raw) <= max_bytes:
        return message
    suffix = "\n\n…"
    budget = max_bytes - len(suffix.encode("utf-8"))
    return raw[:budget].decode("utf-8", "ignore").rstrip() + suffix


def send_ntfy(message: str) -> None:
    req = urllib.request.Request(
        NTFY_URL,
        data=ntfy_display_message(message).encode("utf-8"),
        method="POST",
        headers={"Title": "AI News"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-new", type=int, default=20)
    parser.add_argument("--max-items", type=int, default=1)
    parser.add_argument("--state-path", default=str(STATE_PATH))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-model", action="store_true")
    parser.add_argument("--feed-timeout", type=int, default=8)
    args = parser.parse_args(argv)

    state_path = Path(args.state_path)
    seen = load_seen(state_path)
    all_items = fetch_all(timeout=args.feed_timeout)
    selected = select_items(all_items, seen, args.max_new, args.max_items)
    if not selected:
        print("[info] no new AI news")
        return 0

    pushed = 0
    for item in selected:
        model_fields = None if args.no_model else build_model_fields(item)
        if not model_fields:
            print("[error] AI translation/comment unavailable; notification not sent", file=sys.stderr)
            return 1
        message = build_direct_message(item, model_fields["chinese"], model_fields["ai_comment"])
        if args.dry_run:
            if pushed:
                print("\n---\n")
            print(message)
        else:
            send_ntfy(message)
            seen.add(item["id"])
            save_seen(state_path, seen)
        pushed += 1
    if not args.dry_run:
        print(f"[info] pushed {pushed} AI news items")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
