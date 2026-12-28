#!/usr/bin/env python3
"""Build the Team Mana official site without Muse connector writes.

Run by GitHub Actions. It optionally refreshes public YouTube Shorts data,
renders site/template.html with site/site-data.json, validates the result,
and writes both index.html (repository history/fallback) and
_site/index.html (GitHub Pages artifact).
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "site" / "site-data.json"
TEMPLATE_PATH = ROOT / "site" / "template.html"
INDEX_PATH = ROOT / "index.html"
SITE_DIR = ROOT / "_site"
SITE_INDEX_PATH = SITE_DIR / "index.html"

MEMBER_COLORS = {
    "長野マナ": "#b07d2b",
    "マナの相棒": "#0e8fb5",
    "ノア": "#159a8c",
    "ルナ": "#6a55d6",
    "しおり": "#4d9c2e",
}
MEMBERS = list(MEMBER_COLORS)

REQUIRED_TEXT = [
    "<title>チーム・マナ 公式サイト</title>",
    "五つの光で、毎日を少し楽しく。",
    "チーム・マナについて",
    "五人のメンバー",
    "いまの活動",
    "これまでの歩み",
    "公式リンク",
]
FORBIDDEN_TEXT = [
    "真の姿",
    "心の光の精霊",
    "シアン回路の光の精霊",
    "情報と秩序の精霊",
    "銀狼の妖精",
    "月の知恵を宿す精霊",
    "道しるべの若葉の精",
]


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def fetch_text(url: str) -> str:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; TeamManaOfficialSite/1.0)",
            "Accept-Language": "ja,en;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", "ignore")


def video_id_from_url(url: str) -> str:
    match = re.search(r"/shorts/([A-Za-z0-9_-]{11})", url)
    if not match:
        fail(f"Shorts URLから動画IDを取得できません: {url}")
    return match.group(1)


def clean_title(raw_title: str) -> tuple[str, str | None]:
    member = None
    bracket = re.search(r"【([^】]+)】", raw_title)
    if bracket and bracket.group(1) in MEMBERS:
        member = bracket.group(1)
    title = re.sub(r"【[^】]+】", "", raw_title)
    title = re.sub(r"#Shorts\b", "", title, flags=re.I)
    title = re.sub(r"\s+", " ", title).strip()
    if member is None:
        for candidate in MEMBERS:
            if candidate in raw_title:
                member = candidate
                break
    return title, member


def fetch_video(video_id: str, fallback: dict | None = None) -> dict | None:
    try:
        watch = fetch_text(f"https://www.youtube.com/watch?v={video_id}")
        views_match = re.search(r'"viewCount":"(\d+)"', watch)
        if not views_match:
            raise ValueError("viewCount not found")
        views = int(views_match.group(1))

        oembed_url = "https://www.youtube.com/oembed?" + urllib.parse.urlencode(
            {
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "format": "json",
            }
        )
        oembed = json.loads(fetch_text(oembed_url))
        title, member = clean_title(oembed.get("title") or "")
        if not title:
            raise ValueError("title not found")
        if member is None and fallback:
            member = fallback.get("member")
        if member not in MEMBER_COLORS:
            # Do not guess a member for a new card.
            return None
        return {
            "member": member,
            "title": title,
            "views": views,
            "url": f"https://youtube.com/shorts/{video_id}",
            "thumbnail": oembed.get("thumbnail_url")
            or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        }
    except Exception as exc:  # noqa: BLE001 - keep the last known card
        print(f"WARN: {video_id} を取得できませんでした: {exc}", file=sys.stderr)
        return fallback


def refresh_youtube(data: dict) -> dict:
    known = {}
    for item in data.get("featured_shorts", []):
        known[video_id_from_url(item["url"])] = item

    candidate_ids = list(known)
    handle = data.get("channel_handle") or "@nagano-mana2612"
    try:
        shorts_page = fetch_text(f"https://www.youtube.com/{handle}/shorts")
        discovered = list(
            dict.fromkeys(re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', shorts_page))
        )
        for video_id in discovered[:60]:
            if video_id not in candidate_ids:
                candidate_ids.append(video_id)
    except Exception as exc:  # noqa: BLE001 - known cards can still refresh
        print(f"WARN: ショート一覧を取得できませんでした: {exc}", file=sys.stderr)

    videos = []
    for video_id in candidate_ids:
        item = fetch_video(video_id, known.get(video_id))
        if item:
            videos.append(item)
        time.sleep(0.2)

    if len(videos) < 3:
        fail("注目ショートを3本取得できませんでした。公開中のサイトは変更しません")

    videos.sort(key=lambda item: item["views"], reverse=True)
    featured = videos[:3]
    data["featured_shorts"] = featured
    data["top_short"] = featured[0]

    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    suffix = "朝" if now.hour < 12 else ""
    data["as_of_label"] = f"{now.year}年{now.month}月{now.day}日{suffix}"
    return data


def add_milestones(data: dict, template: str) -> str:
    added = set(data.get("milestones_added") or [])
    top_views = int(data["top_short"]["views"])
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    date = now.strftime("%Y.%m.%d")
    colors = {100: "var(--violet)", 300: "var(--green)", 1000: "var(--gold)"}

    for threshold in (100, 300, 1000):
        if top_views >= threshold and threshold not in added:
            item = (
                f'        <li class="reveal" style="--c:{colors[threshold]}">\n'
                f'          <span class="date">{date}</span><span class="dot"><i></i></span>\n'
                f"          <div><h3>ショート再生{threshold:,}回を達成</h3>\n"
                f"          <p>{html.escape(data['top_short']['member'])}の「"
                f"{html.escape(data['top_short']['title'])}」が再生{threshold:,}回を超えました。</p></div>\n"
                "        </li>\n"
            )
            if "      </ol>" not in template:
                fail("歩みタイムラインの終了位置が見つかりません")
            template = template.replace("      </ol>", item + "      </ol>", 1)
            added.add(threshold)
            data["last_history_date"] = now.strftime("%Y-%m-%d")

    data["milestones_added"] = sorted(added)
    return template


def render(data: dict, template: str) -> str:
    featured = data.get("featured_shorts") or []
    if len(featured) != 3:
        fail("featured_shorts は3件必要です")
    top = data["top_short"]
    goal = int(data.get("goal_views") or 1000)
    percent = min(100.0, int(top["views"]) / goal * 100)
    percent_text = f"{percent:.1f}".rstrip("0").rstrip(".")

    values = {
        "{{AS_OF_LABEL}}": data["as_of_label"],
        "{{TOP_MEMBER}}": top["member"],
        "{{TOP_TITLE}}": top["title"],
        "{{TOP_VIEWS}}": f"{int(top['views']):,}",
        "{{TOP_PERCENT}}": percent_text,
    }
    for index, item in enumerate(featured, start=1):
        video_id = video_id_from_url(item["url"])
        values[f"{{{{SHORT_{index}_URL}}}}"] = item["url"]
        values[f"{{{{SHORT_{index}_THUMBNAIL}}}}"] = item.get("thumbnail") or (
            f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
        )
        values[f"{{{{SHORT_{index}_ALT}}}}"] = (
            f"{item['member']}のショート動画「{item['title']}」のサムネイル"
        )
        values[f"{{{{SHORT_{index}_VIEWS}}}}"] = f"{int(item['views']):,}"
        values[f"{{{{SHORT_{index}_COLOR}}}}"] = MEMBER_COLORS[item["member"]]
        values[f"{{{{SHORT_{index}_MEMBER}}}}"] = item["member"]
        values[f"{{{{SHORT_{index}_TITLE}}}}"] = item["title"]

    page = template
    for token, value in values.items():
        if token not in page:
            fail(f"template.html に {token} がありません")
        page = page.replace(token, html.escape(str(value), quote=True))

    if re.search(r"\{\{[A-Z0-9_]+\}\}", page):
        fail("未置換のテンプレート記号が残っています")
    return page


def validate(page: str, data: dict) -> None:
    for text in REQUIRED_TEXT:
        if text not in page:
            fail(f"必須表示がありません: {text}")
    for text in FORBIDDEN_TEXT:
        if text in page:
            fail(f"公開禁止語が含まれています: {text}")
    for name, url in data["official_links"].items():
        if f'href="{url}"' not in page:
            fail(f"公式リンクが一致しません: {name} {url}")
    for item in data["featured_shorts"]:
        if f'href="{item["url"]}"' not in page:
            fail(f"ショートリンクが一致しません: {item['title']}")
    if len(page.encode("utf-8")) > 2_000_000:
        fail("生成ファイルが2MBを超えています")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="refresh public YouTube Shorts data before building",
    )
    args = parser.parse_args()

    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    template = TEMPLATE_PATH.read_text(encoding="utf-8")

    if args.fetch:
        data = refresh_youtube(data)

    template = add_milestones(data, template)
    page = render(data, template)
    validate(page, data)

    DATA_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    TEMPLATE_PATH.write_text(template, encoding="utf-8")
    INDEX_PATH.write_text(page, encoding="utf-8")
    SITE_DIR.mkdir(parents=True, exist_ok=True)
    SITE_INDEX_PATH.write_text(page, encoding="utf-8")

    print(
        "built official site: "
        f"top={data['top_short']['member']} "
        f"{data['top_short']['title']} "
        f"{int(data['top_short']['views']):,} views"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
