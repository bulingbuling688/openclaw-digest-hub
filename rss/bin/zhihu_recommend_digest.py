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
RECOMMEND_URL = (
    "https://www.zhihu.com/api/v3/feed/topstory/recommend"
    "?session_token=&desktop=true&page_number=1&limit=10&action=down&after_id=0"
)
STATE_PATH = os.environ.get("ZHIHU_RECOMMEND_STATE_PATH", "/opt/apps/openclaw-rss-digest/state/zhihu-recommend-seen.json")
NTFY_URL = os.environ.get("ZHIHU_NTFY_URL", os.environ.get("NTFY_URL", "http://172.24.184.10/openclaw-digest"))
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
TELEGRAM_LIMIT = 3600
NO_VALUE_NOTICE = "知乎推荐页本轮没有有效信息"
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


def fetch_recommend() -> list[dict]:
    cookie = open(COOKIE_PATH, encoding="utf-8").read().strip()
    req = urllib.request.Request(
        RECOMMEND_URL,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
            "Referer": "https://www.zhihu.com/",
            "x-api-version": "3.0.91",
            "x-requested-with": "fetch",
            "Cookie": cookie,
        },
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [extract_item(item) for item in data.get("data", [])]


def extract_item(feed_item: dict) -> dict:
    target = feed_item.get("target") or {}
    item_type = target.get("type") or target.get("answer_type") or feed_item.get("verb") or "unknown"
    if target.get("type") == "article":
        title = target.get("title") or "<no title>"
        text = strip_html(target.get("content") or target.get("excerpt") or "")
        author = (target.get("author") or {}).get("name") or ""
        article_id = target.get("id") or target.get("url_token") or ""
        link = f"https://zhuanlan.zhihu.com/p/{article_id}" if article_id else target.get("url") or ""
        item_id = f"article:{article_id or link or title}"
    else:
        question = target.get("question") or {}
        title = question.get("title") or target.get("title") or "<no title>"
        text = strip_html(target.get("content") or target.get("excerpt") or "")
        author = (target.get("author") or {}).get("name") or ""
        answer_id = target.get("id")
        question_id = question.get("id")
        if question_id and answer_id:
            link = f"https://www.zhihu.com/question/{question_id}/answer/{answer_id}"
        else:
            link = target.get("url") or ""
        item_id = f"answer:{answer_id or link or title}"
    return {
        "id": item_id,
        "type": item_type,
        "title": title,
        "author": author,
        "text": text,
        "link": link,
        "voteup_count": int(target.get("voteup_count") or 0),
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
    return f"""你是我的个人信息过滤器。你的目标不是评价文章写得好不好，而是判断：这篇内容对我有没有实际用途，值不值得打断我并推送全文到 Telegram。

我们只有两个选择：
- full：有实际用途，值得推送全文
- skip：实际用途不足，不推

最重要的主问题：
只看当前这一篇，读完它之后，我的判断、行动、策略、风险意识、现实理解，会不会发生一点有用的变化？

必须遵守：
1. 单篇独立判断。只基于当前内容本身判断，不要和作者其他内容比较。
2. 不要因为“同类观点以前见过”“边际效用低”而扣分。
3. 不要假设我已经知道这些观点；只判断这篇内容本身是否有现实用途。
4. 不要因为文字长、观点激烈、情绪强就给高分。
5. 如果正文任意部分包含广告、软广、带货、品牌植入、商品或服务导流，即使前半段有用，也必须 skip。不要以“有用信息在广告之外”作为 full 理由。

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
                    "agent:main:zhihu-recommend-filter",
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


def should_push(item: dict) -> tuple[bool, str, dict | None]:
    skipped, rule_reason = should_skip_by_rules(item)
    if skipped:
        return False, (
            f"RULE_SKIP title={item['title']} reason={rule_reason} "
            f"type={item.get('type')} voteups={item.get('voteup_count', 0)} "
            f"comments={item.get('comment_count', 0)} chars={len(item.get('text') or '')}"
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


def format_recommendation_meta(item: dict, filter_result: dict | None = None) -> str:
    reason = ""
    if filter_result:
        reason = filter_result.get("why_useful") or filter_result.get("reason") or ""
    return (
        f"推荐理由：{reason}\n"
        f"字数：{len(item.get('text') or '')}\n"
        f"赞/评：{item.get('voteup_count', 0)} 赞 / {item.get('comment_count', 0)} 评\n\n"
    )


def format_full_text(item: dict, filter_result: dict | None = None) -> list[str]:
    body = item["text"] or "推荐流未提供正文内容，请点击原文查看。"
    full = (
        f"标题：{item['title']}\n"
        f"作者：{item['author']}\n"
        f"链接：{item['link']}\n"
        f"{format_recommendation_meta(item, filter_result)}"
        f"{body}"
    )
    parts = chunks(full)
    if len(parts) == 1:
        return parts
    return [f"({idx}/{len(parts)})\n{part}" for idx, part in enumerate(parts, start=1)]


def ntfy_display_message(message: str) -> str:
    suffix = "\n\n[内容过长，已截断。完整内容见 Telegram/OpenClaw 推送。]"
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
            "Title": "OpenClaw Zhihu Recommend",
            "Tags": "openclaw,zhihu,recommend",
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


def send_no_value_notice() -> None:
    send_telegram(NO_VALUE_NOTICE)
    send_ntfy(NO_VALUE_NOTICE)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", default=STATE_PATH)
    parser.add_argument("--max-new", type=int, default=10)
    parser.add_argument("--max-push", type=int, default=3)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--bootstrap", action="store_true")
    args = parser.parse_args()

    seen = load_seen(args.state)
    if args.rounds < 1:
        raise ValueError("--rounds must be at least 1")

    items = [item for item in fetch_recommend() if item["id"] and item["title"] != "<no title>"]
    if args.bootstrap:
        seen.update(item["id"] for item in items)
        save_seen(args.state, seen)
        print(f"Bootstrapped {len(items)} recommend items.")
        return 0

    pushed = 0
    total_candidates = 0
    for round_index in range(1, args.rounds + 1):
        if round_index > 1:
            items = [item for item in fetch_recommend() if item["id"] and item["title"] != "<no title>"]

        candidates = [item for item in items if item["id"] not in seen][: args.max_new]
        total_candidates += len(candidates)
        if not candidates:
            print(f"No new recommend items in round {round_index}/{args.rounds}.")
            continue

        for item in candidates:
            push, log, filter_result = should_push(item)
            print(log)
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
        if pushed >= args.max_push:
            break

    print(f"Pushed {pushed}/{total_candidates} candidate items across {args.rounds} round(s).")
    if pushed == 0:
        send_no_value_notice()
    return 0


if __name__ == "__main__":
    sys.exit(main())
