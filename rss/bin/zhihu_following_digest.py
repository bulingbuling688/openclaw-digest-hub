#!/usr/bin/env python3
import argparse
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.request


COOKIE_PATH = os.environ.get("ZHIHU_COOKIE_PATH", "/home/bulingbuling689/.openclaw/secrets/zhihu-cookie")
FOLLOWING_URL = "https://www.zhihu.com/api/v3/moments?limit=10&desktop=true"
STATE_PATH = os.environ.get("ZHIHU_FOLLOWING_STATE_PATH", "/opt/apps/openclaw-rss-digest/state/zhihu-following-seen.json")
NTFY_URL = os.environ.get("ZHIHU_NTFY_URL", os.environ.get("NTFY_URL", "http://172.24.184.10/openclaw-digest"))
DEEPSEEK_API_URL = os.environ.get("DEEPSEEK_API_URL", "https://opencode.ai/zen/go/v1/chat/completions")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-pro")
DEEPSEEK_API_KEY_PATH = os.environ.get(
    "DEEPSEEK_API_KEY_PATH",
    "/home/bulingbuling689/.openclaw/secrets/deepseek-api-key",
)
DEEPSEEK_TIMEOUT = int(os.environ.get("DEEPSEEK_TIMEOUT", "45"))
DEEPSEEK_USER_AGENT = os.environ.get("DEEPSEEK_USER_AGENT", "OpenClaw-Digest/1.0")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
TELEGRAM_LIMIT = 3600
FILTER_THRESHOLD = 6
FILTER_CONTEXT_CHARS = 3000
MIN_TEXT_CHARS = 80
SHORT_TEXT_MAX_CHARS = 280
MIN_ANSWER_VOTEUPS = 20
EXTERNAL_LINK_RE = re.compile(r"https?://(?!www\.zhihu\.com|zhuanlan\.zhihu\.com|api\.zhihu\.com)", re.I)
MARKETING_RE = re.compile(
    r"(限时.{0,8}优惠|领取.{0,8}优惠|客服|私信|加微信|公众号|扫码|"
    r"训练营|赞助|推广|软文|种草|带货|点击.{0,12}(购买|领取|咨询|下载)|"
    r"(购买|咨询).{0,8}(链接|客服|入口|二维码)|"
    r"(点击|戳|后台|评论区|文末|最后).{0,16}(购买|领取|咨询|下载|链接|优惠|下单|客服)|"
    r"(全球|行业|年度).{0,16}(调查|报告|数据).{0,24}(睡眠|健康|消费|品牌|产品)|"
    r"(全球|行业|年度).{0,16}(睡眠|健康|消费|品牌|产品).{0,24}(调查|报告|数据)|"
    r"(瑞思迈|ResMed).{0,32}(睡眠|报告|调查|数据|疲惫|打鼾))",
    re.I,
)
AI_AD_SIGNAL_RE = re.compile(r"软广告|广告|推广|带货|种草|赞助|推销|诱导消费|商业导流|商品导流|品牌植入|营销", re.I)
AI_AD_NEGATION_RE = re.compile(r"(不是|并非|没有|无|非).{0,4}(软广告|广告|推广|带货|营销|推销)", re.I)


def strip_html(value: str) -> str:
    value = re.sub(r"<br\s*/?>", "\n", value or "", flags=re.I)
    value = re.sub(r"</p\s*>", "\n", value, flags=re.I)
    value = re.sub(r"<[^>]+>", "", value)
    value = html.unescape(value)
    return re.sub(r"\n{3,}", "\n\n", value).strip()


def clean_title(value: str, fallback: str = "知乎动态") -> str:
    title = strip_html(value or "")
    title = re.sub(r"\s+", " ", title).strip()
    return title or fallback


def fetch_following(url: str = FOLLOWING_URL) -> list[dict]:
    cookie = open(COOKIE_PATH, encoding="utf-8").read().strip()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
            "Referer": "https://www.zhihu.com/follow",
            "x-api-version": "3.0.53",
            "x-requested-with": "fetch",
            "Cookie": cookie,
        },
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [item for item in (extract_item(feed_item) for feed_item in data.get("data", [])) if item]


def extract_item(feed_item: dict) -> dict | None:
    if feed_item.get("type") != "feed":
        return None

    target = feed_item.get("target") or {}
    item_type = target.get("type") or target.get("answer_type") or "unknown"

    if item_type == "answer":
        question = target.get("question") or {}
        answer_id = target.get("id")
        question_id = question.get("id")
        title = clean_title(question.get("title") or target.get("title") or "", "<no title>")
        link = (
            f"https://www.zhihu.com/question/{question_id}/answer/{answer_id}"
            if question_id and answer_id
            else target.get("url") or ""
        )
        item_id = f"answer:{answer_id or link or title}"
        text = strip_html(target.get("content") or target.get("excerpt") or target.get("excerpt_new") or "")
        voteup_count = int(target.get("voteup_count") or 0)
    elif item_type == "article":
        article_id = target.get("id") or target.get("url_token") or ""
        title = clean_title(target.get("title") or "", "<no title>")
        link = f"https://zhuanlan.zhihu.com/p/{article_id}" if article_id else target.get("url") or ""
        item_id = f"article:{article_id or link or title}"
        text = strip_html(target.get("content") or target.get("excerpt") or "")
        voteup_count = int(target.get("voteup_count") or target.get("likes_count") or 0)
    elif item_type == "pin":
        pin_id = target.get("id") or target.get("url_token") or ""
        title = clean_title(target.get("excerpt_title") or target.get("title") or "", "知乎想法")
        link = target.get("url") or (f"https://www.zhihu.com/pin/{pin_id}" if pin_id else "")
        item_id = f"pin:{pin_id or link or title}"
        text = strip_html(target.get("content_html") or target.get("content") or target.get("excerpt") or "")
        voteup_count = int(target.get("like_count") or target.get("voteup_count") or 0)
    else:
        return None

    author = (target.get("author") or {}).get("name") or ""
    return {
        "id": item_id,
        "type": item_type,
        "source_verb": feed_item.get("verb") or "",
        "title": title,
        "author": author,
        "text": text,
        "link": link,
        "voteup_count": voteup_count,
        "comment_count": int(target.get("comment_count") or 0),
        "favorite_count": int(target.get("favorite_count") or target.get("favlists_count") or 0),
    }


def load_seen(path: str) -> set[str]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return set(json.load(f).get("seen", []))
    except FileNotFoundError:
        return set()


def save_seen(path: str, seen: set[str]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"updated_at": int(time.time()), "seen": sorted(seen)}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def run(cmd: list[str], timeout: int = 240) -> str:
    proc = subprocess.run(
        cmd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stdout}")
    return proc.stdout.strip()


def filter_prompt(item: dict) -> str:
    return f"""你是我的个人信息过滤器。你的目标不是评价内容写得好不好，而是判断：这条知乎关注动态对我有没有实际用途，值不值得打断我并推送全文到 Telegram。

来源是我关注页，不是推荐页。关注页内容可以来自关注的人回答、赞同、发布想法或文章。你仍然只看当前这一条。

我们只有两个选择：
- full：有实际用途，值得推送全文
- skip：实际用途不足，不推

最重要的主问题：
只看当前这一条，读完之后，我的判断、行动、策略、风险意识、现实理解，会不会发生一点有用的变化？

必须遵守：
1. 单条独立判断。只基于当前内容本身判断，不要因为来自关注的人就自动加分。
2. 不要因为“同类观点以前见过”“边际效用低”而扣分。
3. 不要假设我已经知道这些观点；只判断这条内容本身是否有现实用途。
4. 不要因为文字长、观点激烈、情绪强就给高分。
5. 关注页里的“某人赞同/发布”只是来源信息，不是价值判断。
6. 如果正文任意部分包含广告、软广、带货、品牌植入、商品或服务导流，即使前半段有用，也必须 skip。不要以“有用信息在广告之外”作为 full 理由。

有用的定义：
1. 改变判断：让我重新理解一个人、事、行业、阶层、关系、钱、职场、社会机制。
2. 改变行动：让我知道以后该怎么做、避开什么、选择什么、放弃什么。
3. 降低错误期待：让我减少幼稚幻想、错误希望、无效社交、无效努力。
4. 提供可复用框架：能迁移到其他现实场景，而不只是单点情绪。
5. 提醒风险：让我看到以前没意识到的坑、代价、权力结构、利益关系。

无用的定义：
1. 看完只是“嗯，有道理”，但不会改变任何判断。
2. 只是情绪共鸣或姿态表达。
3. 只是反常识，但不能指导现实。
4. 只是作者口吻强、情绪强、文字狠。
5. 只有立场，没有机制、边界、行动启发或现实校准。
6. 正文混入广告、软广、带货、品牌植入、商品或服务导流。

请给出 usefulness_score，0-10 分。
决策规则：
- usefulness_score >= {FILTER_THRESHOLD}：decision=full
- usefulness_score < {FILTER_THRESHOLD}：decision=skip

只输出 JSON，不要 Markdown，不要解释 JSON 之外的内容。格式：
{{"usefulness_score":8,"decision":"full","why_useful":"一句话说明它实际有用在哪里","changes":["改变的判断或行动1","改变的判断或行动2"],"risk":"可能误判或无用的地方","tags":["标签1","标签2"]}}

动态类型：{item.get("source_verb", "")}
内容类型：{item.get("type", "")}
标题：{item["title"]}
作者：{item["author"]}
链接：{item["link"]}

正文前 {FILTER_CONTEXT_CHARS} 字：
{item["text"][:FILTER_CONTEXT_CHARS]}
"""


def parse_filter_json(output: str) -> dict | None:
    match = re.search(r"\{.*\}", output, flags=re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    score = data.get("usefulness_score")
    decision = data.get("decision")
    if not isinstance(score, (int, float)) or decision not in {"full", "skip"}:
        return None
    return data


def ai_ad_signal(result: dict) -> str:
    parts = []
    for key in ("why_useful", "reason", "risk"):
        value = result.get(key)
        if isinstance(value, str):
            parts.append(value)
    tags = result.get("tags")
    if isinstance(tags, list):
        parts.extend(str(tag) for tag in tags)
    text = "\n".join(parts)
    if AI_AD_NEGATION_RE.search(text):
        return ""
    match = AI_AD_SIGNAL_RE.search(text)
    return match.group(0) if match else ""


def evaluate_usefulness(item: dict, retries: int = 1) -> tuple[dict | None, str]:
    prompt = filter_prompt(item)
    last_output = ""
    for attempt in range(retries + 1):
        try:
            output = run(
                [
                    "openclaw",
                    "agent",
                    "--agent",
                    "main",
                    "--session-key",
                    "agent:main:zhihu-following-filter",
                    "--message",
                    prompt,
                    "--timeout",
                    "180",
                ],
                timeout=240,
            )
        except Exception as exc:
            last_output = f"{type(exc).__name__}: {exc}"
            continue
        last_output = output
        parsed = parse_filter_json(output)
        if parsed is not None:
            return parsed, output
        prompt = (
            "把下面内容修复成合法 JSON。只输出 JSON，不要解释。"
            "必须包含 usefulness_score(number), decision(full或skip), why_useful, changes, risk, tags。\n\n"
            + output
        )
        if attempt < retries:
            print(f"Filter JSON parse failed for {item['title']}; retrying.")
    return None, last_output


def sentence_count(text: str) -> int:
    parts = [part for part in re.split(r"[。！？!?；;]\s*", text.strip()) if part.strip()]
    return len(parts)


def is_too_short_text(text: str) -> bool:
    stripped = text.strip()
    text_len = len(stripped)
    if text_len < MIN_TEXT_CHARS:
        return True
    paragraphs = [part for part in re.split(r"\n+", stripped) if part.strip()]
    return text_len < SHORT_TEXT_MAX_CHARS and len(paragraphs) <= 2 and sentence_count(stripped) <= 2


def should_skip_by_rules(item: dict) -> tuple[bool, str]:
    text = item.get("text") or ""
    title = item.get("title") or ""
    combined = f"{title}\n{text}"
    text_len = len(text.strip())
    voteups = int(item.get("voteup_count") or 0)

    if is_too_short_text(text):
        return True, f"short_text chars={text_len} sentences={sentence_count(text)} min_chars={MIN_TEXT_CHARS}"
    if item.get("type") == "answer" and voteups < MIN_ANSWER_VOTEUPS:
        return True, f"low_vote voteups={voteups} min={MIN_ANSWER_VOTEUPS}"
    if EXTERNAL_LINK_RE.search(combined):
        return True, "external_link"
    if MARKETING_RE.search(combined):
        return True, "marketing"
    return False, ""


def should_push(item: dict, dry_run: bool = False) -> tuple[bool, str, dict | None]:
    skipped, rule_reason = should_skip_by_rules(item)
    if skipped:
        return False, (
            f"RULE_SKIP title={item['title']} reason={rule_reason} "
            f"type={item.get('type')} verb={item.get('source_verb')} "
            f"voteups={item.get('voteup_count', 0)} comments={item.get('comment_count', 0)} "
            f"chars={len(item.get('text') or '')}"
        ), None
    if dry_run:
        return False, (
            f"DRY_CANDIDATE title={item['title']} type={item.get('type')} "
            f"verb={item.get('source_verb')} author={item.get('author')} "
            f"voteups={item.get('voteup_count', 0)} chars={len(item.get('text') or '')}"
        ), None
    result, raw = evaluate_usefulness(item, retries=1)
    if result is None:
        return False, f"FILTER_FAILED title={item['title']} raw={raw[:1000]!r}", None
    score = float(result["usefulness_score"])
    decision = "full" if score >= FILTER_THRESHOLD else "skip"
    reason = result.get("why_useful") or result.get("reason") or ""
    ad_signal = ai_ad_signal(result)
    if decision == "full" and ad_signal:
        return False, (
            f"RULE_SKIP title={item['title']} reason=ai_ad_signal signal={ad_signal} "
            f"score={score:g} author={item['author']} ai_reason={reason}"
        ), result
    return decision == "full", (
        f"FILTER title={item['title']} score={score:g} decision={decision} "
        f"author={item['author']} reason={reason}"
    ), result


def chunks(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    text = text.strip()
    if len(text) <= limit:
        return [text]
    parts = []
    while text:
        if len(text) <= limit:
            parts.append(text)
            break
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = text.rfind("。", 0, limit)
        if cut < limit // 2:
            cut = limit
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    return parts


def fallback_ai_evaluation(filter_result: dict | None = None) -> str:
    if filter_result:
        reason = filter_result.get("why_useful") or filter_result.get("reason") or ""
        if reason:
            return reason.strip()
    return "这条内容被筛选为有现实判断价值，建议结合原文判断其对职业、风险或生活选择的启发。"


def read_deepseek_api_key() -> str:
    env_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if env_key:
        return env_key
    try:
        with open(DEEPSEEK_API_KEY_PATH, "r", encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""
    except OSError as exc:
        print(f"DEEPSEEK_KEY_READ_FAILED type={type(exc).__name__}")
        return ""


def deepseek_prompt(item: dict, filter_result: dict | None = None) -> list[dict]:
    why_useful = fallback_ai_evaluation(filter_result)
    text = (item.get("text") or "")[:3000]
    return [
        {
            "role": "system",
            "content": (
                "你是 OpenClaw 的信息价值评价器。你的任务不是复述文章，而是判断这条知乎内容为什么值得被推送给用户。\n\n"
                "请只输出 JSON，不要输出 Markdown，不要输出 JSON 之外的文字。\n\n"
                "评价标准：\n"
                "1. 关注现实决策价值：是否能改变用户对职业、金钱、行业、关系、社会机制或风险的判断。\n"
                "2. 关注行动启发：是否能提醒用户避开什么、选择什么、放弃什么、重新评估什么。\n"
                "3. 关注信息密度：不要夸泛泛而谈、情绪表达、鸡汤、纯立场输出。\n"
                "4. 评价要短，像一个真实的信息筛选系统，而不是公众号腔。\n"
                "5. 不要说“本文”“文章”太多，直接评价这条内容的价值。\n\n"
                "输出 JSON 格式："
                "{\"ai_evaluation\":\"2到3句话，说明为什么值得看，重点讲现实价值和判断价值\","
                "\"value_tags\":[\"最多3个短标签\"],\"push_reason\":\"一句话说明为什么推送\"}"
            ),
        },
        {
            "role": "user",
            "content": (
                "请评价下面这条知乎内容的推送价值，并输出 json。\n\n"
                f"标题：{item.get('title', '')}\n"
                f"作者：{item.get('author', '')}\n"
                f"链接：{item.get('link', '')}\n\n"
                f"已有筛选理由：\n{why_useful}\n\n"
                f"正文节选：\n{text}"
            ),
        },
    ]


def parse_deepseek_content(content: str) -> dict | None:
    match = re.search(r"\{.*\}", content or "", flags=re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    return data


def deepseek_evaluate(item: dict, filter_result: dict | None = None) -> str:
    fallback = fallback_ai_evaluation(filter_result)
    api_key = read_deepseek_api_key()
    if not api_key:
        print("DEEPSEEK_EVAL_SKIPPED missing_api_key")
        return fallback

    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": deepseek_prompt(item, filter_result),
        "response_format": {"type": "json_object"},
        "thinking": {"type": "disabled"},
        "temperature": 0.2,
        "max_tokens": 260,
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
    except Exception as exc:
        print(f"DEEPSEEK_EVAL_FAILED type={type(exc).__name__}")
        return fallback

    content = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
    parsed = parse_deepseek_content(content)
    if not parsed:
        print("DEEPSEEK_EVAL_PARSE_FAILED")
        return fallback
    evaluation = str(parsed.get("ai_evaluation") or parsed.get("push_reason") or fallback).strip()
    return re.sub(r"\s+", " ", evaluation)[:320]


def format_recommendation_meta(item: dict, filter_result: dict | None = None) -> str:
    return f"字数：{len(item.get('text') or '')}\n\n"


def format_full_text(item: dict, filter_result: dict | None = None) -> list[str]:
    body = item["text"] or "关注流未提供正文内容，请点击原文查看。"
    ai_evaluation = deepseek_evaluate(item, filter_result)
    full = (
        f"标题：{item['title']}\n"
        f"作者：{item['author']}\n"
        f"链接：{item['link']}\n"
        f"{format_recommendation_meta(item, filter_result)}"
        f"{body}\n\n"
        f"AI评价：\n{ai_evaluation}"
    )
    parts = chunks(full)
    if len(parts) == 1:
        return parts
    return [f"({idx}/{len(parts)})\n{part}" for idx, part in enumerate(parts, start=1)]


def ntfy_display_message(message: str) -> str:
    suffix = "\n\n[内容过长，已截断。完整内容见 Telegram 推送。]"
    max_bytes = 3800
    raw = message.encode("utf-8")
    if len(raw) <= max_bytes:
        return message
    budget = max_bytes - len(suffix.encode("utf-8"))
    return raw[:budget].decode("utf-8", "ignore").rstrip() + suffix


def send_ntfy(message: str) -> None:
    req = urllib.request.Request(
        NTFY_URL,
        data=ntfy_display_message(message).encode("utf-8"),
        method="POST",
        headers={
            "Title": "知乎关注",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def send_telegram(message: str) -> None:
    if not CHAT_ID:
        return
    run(
        [
            "openclaw",
            "message",
            "send",
            "--channel",
            "telegram",
            "--target",
            CHAT_ID,
            "--message",
            message,
        ],
        timeout=120,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", default=STATE_PATH)
    parser.add_argument("--max-new", type=int, default=10)
    parser.add_argument("--max-push", type=int, default=3)
    parser.add_argument("--bootstrap", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    items = [item for item in fetch_following() if item["id"] and item["title"] != "<no title>"]
    seen = load_seen(args.state)
    if args.bootstrap:
        seen.update(item["id"] for item in items)
        if not args.dry_run:
            save_seen(args.state, seen)
        print(f"Bootstrapped {len(items)} following items.")
        return 0

    candidates = [item for item in items if item["id"] not in seen][: args.max_new]
    if not candidates:
        print("No new following items.")
        return 0

    pushed = 0
    for item in candidates:
        push, log, filter_result = should_push(item, dry_run=args.dry_run)
        print(log)
        if not args.dry_run:
            seen.add(item["id"])
            save_seen(args.state, seen)
        if not push:
            print(f"Skipped: {item['title']}")
            continue
        for message in format_full_text(item, filter_result):
            send_telegram(message)
            send_ntfy(message)
        pushed += 1
        print(f"Sent: {item['title']}")
        if pushed >= args.max_push:
            break
    print(f"Pushed {pushed}/{len(candidates)} candidate items.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
