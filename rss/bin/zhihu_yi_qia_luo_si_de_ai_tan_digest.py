#!/usr/bin/env python3
import argparse
import html
import json
import os
import re
import subprocess
import sys
import textwrap
import time
import urllib.request
import xml.etree.ElementTree as ET


DEFAULT_FEED = os.environ.get("YI_QIA_LUO_SI_DE_AI_TAN_FEED", "http://127.0.0.1:1200/zhihu/people/answers/yi-qia-luo-si-de-ai-tan")
STATE_PATH = os.environ.get("YI_QIA_LUO_SI_DE_AI_TAN_STATE_PATH", "/opt/apps/openclaw-rss-digest/state/yi-qia-luo-si-de-ai-tan-seen.json")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
AUTHOR_NAME = "剪哥"
AUTHOR_ID = "yi-qia-luo-si-de-ai-tan"
TELEGRAM_LIMIT = 3600
FILTER_THRESHOLD = 6
FILTER_CONTEXT_CHARS = 3000


def fetch(url: str, timeout: int = 40) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "openclaw-rss-digest/0.1",
            "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def strip_html(value: str) -> str:
    value = re.sub(r"<br\s*/?>", "\n", value or "", flags=re.I)
    value = re.sub(r"</p\s*>", "\n", value, flags=re.I)
    value = re.sub(r"<[^>]+>", "", value)
    value = html.unescape(value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def parse_items(xml_bytes: bytes, limit: int) -> list[dict]:
    root = ET.fromstring(xml_bytes)
    items = []
    for item in root.findall("./channel/item")[:limit]:
        title = item.findtext("title") or ""
        link = item.findtext("link") or item.findtext("guid") or ""
        pub_date = item.findtext("pubDate") or ""
        desc = item.findtext("description") or ""
        items.append(
            {
                "id": link or title,
                "title": title.strip(),
                "link": link.strip(),
                "published": pub_date.strip(),
                "text": strip_html(desc)[:3500],
            }
        )
    return items


def load_seen(path: str) -> set[str]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return set(data.get("seen", []))
    except FileNotFoundError:
        return set()


def save_seen(path: str, seen: set[str]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = {"updated_at": int(time.time()), "seen": sorted(seen)}
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def run(cmd: list[str], input_text: str | None = None, timeout: int = 240) -> str:
    proc = subprocess.run(
        cmd,
        input=input_text,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stdout}")
    return proc.stdout.strip()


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


def filter_prompt(item: dict) -> str:
    return f"""你是我的个人信息过滤器。你的目标不是评价文章写得好不好，而是判断：这篇内容对我有没有实际用途，值不值得打断我并推送全文到 Telegram。

我们只有两个选择：
- full：有实际用途，值得推送全文
- skip：实际用途不足，不推

最重要的主问题：
只看当前这一篇，读完它之后，我的判断、行动、策略、风险意识、现实理解，会不会发生一点有用的变化？

必须遵守：
1. 单篇独立判断。只基于当前回答本身判断，不要和这个作者的其他回答比较。
2. 不要因为“同类观点以前见过”“这个作者前面写过类似内容”“边际效用低”而扣分。
3. 不要假设我已经知道这些观点；只判断这篇内容本身是否有现实用途。
4. 不要因为作者是我关注的人就放宽标准。
5. 不要因为文字长、观点激烈、情绪强就给高分。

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

特别注意：
- 如果篇幅短但能明显降低错误期待、校准现实判断，也可以 full。
- 如果篇幅长但只是情绪/鸡汤/自我叙事，也必须 skip。
- 不要为了显得严格而错杀真正有用的现实提醒。

请给出 usefulness_score，0-10 分。
决策规则：
- usefulness_score >= {FILTER_THRESHOLD}：decision=full
- usefulness_score < {FILTER_THRESHOLD}：decision=skip

只输出 JSON，不要 Markdown，不要解释 JSON 之外的内容。格式：
{{"usefulness_score":8,"decision":"full","why_useful":"一句话说明它实际有用在哪里","changes":["改变的判断或行动1","改变的判断或行动2"],"risk":"可能误判或无用的地方","tags":["标签1","标签2"]}}

标题：{item["title"]}
发布时间：{item["published"]}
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
                    f"agent:main:rss-filter-{AUTHOR_ID}",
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


def should_push(item: dict) -> tuple[bool, str]:
    result, raw = evaluate_usefulness(item, retries=1)
    if result is None:
        return False, f"FILTER_FAILED title={item['title']} raw={raw[:1000]!r}"
    score = float(result["usefulness_score"])
    decision = "full" if score >= FILTER_THRESHOLD else "skip"
    reason = result.get("why_useful") or result.get("reason") or ""
    return decision == "full", (
        f"FILTER title={item['title']} score={score:g} decision={decision} "
        f"reason={reason}"
    )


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


def format_full_text(item: dict) -> list[str]:
    body = item["text"] or "RSS 未提供正文内容，请点击原文查看。"
    full = (
        f"知乎答主 {AUTHOR_NAME} 新回答\n\n"
        f"标题：{item['title']}\n"
        f"时间：{item['published']}\n"
        f"链接：{item['link']}\n\n"
        f"{body}"
    )
    parts = chunks(full)
    if len(parts) == 1:
        return parts
    return [f"({idx}/{len(parts)})\n{part}" for idx, part in enumerate(parts, start=1)]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--feed", default=DEFAULT_FEED)
    parser.add_argument("--state", default=STATE_PATH)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--max-new", type=int, default=3)
    parser.add_argument("--bootstrap", action="store_true", help="record current items without sending")
    parser.add_argument("--send-latest", action="store_true", help="send latest item even if seen")
    args = parser.parse_args()

    items = parse_items(fetch(args.feed), args.limit)
    if not items:
        print("No RSS items found.")
        return 1

    seen = load_seen(args.state)
    if args.bootstrap:
        seen.update(i["id"] for i in items)
        save_seen(args.state, seen)
        print(f"Bootstrapped {len(items)} items into {args.state}.")
        return 0

    if args.send_latest:
        new_items = items[:1]
    else:
        new_items = [i for i in items if i["id"] not in seen][: args.max_new]

    if not new_items:
        print("No new items.")
        return 0

    for item in reversed(new_items):
        push, filter_log = should_push(item)
        print(filter_log)
        if not push:
            seen.add(item["id"])
            save_seen(args.state, seen)
            print(f"Skipped: {item['title']}")
            continue
        for message in format_full_text(item):
            send_telegram(message)
        seen.add(item["id"])
        save_seen(args.state, seen)
        print(f"Sent: {item['title']}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
