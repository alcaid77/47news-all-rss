
import json
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import feedparser
import requests
from bs4 import BeautifulSoup
from feedgen.feed import FeedGenerator


SOURCE_FEED = "https://assets.wor.jp/rss/rdf/ynnews/news.rdf"
OUTPUT_FILE = "feed.xml"
MAX_ITEMS = 100

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/132.0.0.0 Safari/537.36"
    )
}

session = requests.Session()
session.headers.update(HEADERS)


def clean_text(value):
    if not value:
        return ""
    soup = BeautifulSoup(str(value), "html.parser")
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()


def get_meta_description(soup):
    # 优先使用网页自身提供的摘要
    selectors = [
        ("name", "description"),
        ("property", "og:description"),
        ("name", "twitter:description"),
    ]

    for attr, value in selectors:
        tag = soup.find("meta", attrs={attr: value})
        if tag and tag.get("content"):
            text = clean_text(tag["content"])
            if len(text) >= 25:
                return text

    # 再检查 JSON-LD 中的 description
    def find_description(obj):
        if isinstance(obj, dict):
            desc = obj.get("description")
            if isinstance(desc, str) and len(clean_text(desc)) >= 25:
                return clean_text(desc)
            for value in obj.values():
                result = find_description(value)
                if result:
                    return result
        elif isinstance(obj, list):
            for value in obj:
                result = find_description(value)
                if result:
                    return result
        return ""

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text())
            result = find_description(data)
            if result:
                return result
        except Exception:
            continue

    return ""


def summarize_from_body(soup):
    # 没有原生摘要时，从正文多个段落提炼简短概述
    containers = [
        soup.find("article"),
        soup.find("main"),
        soup.select_one(".article-body"),
        soup.select_one(".article"),
        soup.select_one("#article"),
    ]

    paragraphs = []
    seen = set()

    for container in containers:
        if not container:
            continue

        for p in container.find_all("p"):
            text = clean_text(p.get_text(" ", strip=True))
            if len(text) < 35 or text in seen:
                continue
            if text.startswith(("関連記事", "こちらもおすすめ", "広告")):
                continue
            seen.add(text)
            paragraphs.append(text)

        if len(paragraphs) >= 3:
            break

    if not paragraphs:
        for p in soup.find_all("p"):
            text = clean_text(p.get_text(" ", strip=True))
            if len(text) >= 45 and text not in seen:
                seen.add(text)
                paragraphs.append(text)
            if len(paragraphs) >= 3:
                break

    if not paragraphs:
        return ""

    result = " ".join(paragraphs[:3])
    if len(result) > 500:
        result = result[:500].rsplit("。", 1)[0] + "。"
    return result


def get_article_description(url, rss_description):
    try:
        response = session.get(url, timeout=20)
        response.raise_for_status()
        response.encoding = response.apparent_encoding or "utf-8"
        soup = BeautifulSoup(response.text, "html.parser")

        # 1. 网页原生摘要
        description = get_meta_description(soup)
        if description:
            return description

        # 2. 上游 RSS 已提供的新闻摘要
        if rss_description:
            return rss_description

        # 3. 没有摘要时，从正文多个段落生成概述
        return summarize_from_body(soup)

    except Exception as e:
        print("文章页面读取失败：", url, str(e)[:200])
        return rss_description or ""


def parse_date(entry):
    for field in ("published", "updated", "created"):
        value = entry.get(field)
        if not value:
            continue
        try:
            return parsedate_to_datetime(value)
        except Exception:
            pass

    for field in ("published_parsed", "updated_parsed"):
        value = entry.get(field)
        if value:
            try:
                return datetime(*value[:6], tzinfo=timezone.utc)
            except Exception:
                pass

    return datetime.now(timezone.utc)


def main():
    print("读取 47NEWS 全国新闻源...")

    response = session.get(SOURCE_FEED, timeout=30)
    response.raise_for_status()

    parsed = feedparser.parse(response.content)

    if not parsed.entries:
        raise RuntimeError(
            "上游新闻源没有解析出文章，请检查 RDF 源是否发生变化。"
        )

    print("上游新闻条目：", len(parsed.entries))

    fg = FeedGenerator()
    fg.id("https://www.47news.jp/news")
    fg.title("47NEWS 全部新闻")
    fg.link(href="https://www.47news.jp/news", rel="alternate")
    fg.link(
        href="https://raw.githubusercontent.com/alcaid77/"
             "47news-all-rss/refs/heads/main/feed.xml",
        rel="self"
    )
    fg.description("47NEWS 全国新闻 RSS")
    fg.language("ja")
    fg.generator("47NEWS RSS Generator")

    count = 0
    seen_links = set()

    for item in parsed.entries:
        title = clean_text(item.get("title", ""))
        link = item.get("link", "").strip()

        if not title or not link or link in seen_links:
            continue

        seen_links.add(link)

        rss_description = clean_text(
            item.get("summary", "") or item.get("description", "")
        )

        print("处理：", title[:70])

        description = get_article_description(link, rss_description)

        entry = fg.add_entry()
        entry.id(item.get("id") or link)
        entry.title(title)
        entry.link(href=link)

        if description:
            entry.description(description)

        entry.pubDate(parse_date(item))

        count += 1
        if count >= MAX_ITEMS:
            break

        time.sleep(0.15)

    if count == 0:
        raise RuntimeError("没有生成任何 RSS 新闻条目。")

    fg.rss_file(OUTPUT_FILE, pretty=True)

    print("=" * 50)
    print("RSS 生成成功")
    print("新闻数量：", count)
    print("文件：", OUTPUT_FILE)
    print("=" * 50)


if __name__ == "__main__":
    main()
