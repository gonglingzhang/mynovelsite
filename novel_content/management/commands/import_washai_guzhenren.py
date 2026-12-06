# -*- coding: utf-8 -*-
"""
书海阁(washai.net)小说爬虫 —— 一遍导航, 边抓边写 (断点续传安全)

一边倒序导航 (preBookIndexId), 一边立即写库.
任何时候 Ctrl+C / 网络故障, 已写入的章节都不会丢.
重跑时非 force 模式自动跳过已存在章节, 从断点继续.

防限流:
  - --sleep 控制主动间隔 (默认 10s)
  - 429 自动指数退避重试 (3→6→12→24→48s, 最多 5 次)
  - 403 自动刷新 token + 等 30s + 重建 session 重试

用法:
    python manage.py import_washai_guzhenren --novel-id 1262260513468560605
    python manage.py import_washai_guzhenren --novel-id 1262260513468560605 --force
    python manage.py import_washai_guzhenren --novel-id 1262260513468560605 --sleep 10
"""

import random
import re
import time

import requests
from bs4 import BeautifulSoup

from django.core.management.base import BaseCommand
from django.db import transaction

from novel_content.models import (
    NovelBasicInfoModel, NovelVolumeModel, NovelChapterModel, NovelContentModel,
)

# =================== 配置 ===================

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": "https://book.washai.net/",
}

API_HEADERS_BASE = {
    "Accept": "application/json, text/plain, */*",
    "X-Requested-With": "XMLHttpRequest",
}

REQUEST_TIMEOUT = 20
MAX_RETRY = 3
RATE_LIMIT_RETRY = 5
RATE_LIMIT_BASE_SLEEP = 3

ERROR_PLACEHOLDER = "\u3000\u3000该章节在爬虫抓取的过程中出现错误，请人工核对！"
BASE_URL = "https://book.washai.net"

# =================== WashaiSession ===================


class WashaiSession:
    """washai.net 会话 + API 调用封装, 支持重建"""

    def __init__(self):
        self._rebuild()

    def _rebuild(self):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self._browser_token = None

    def refresh_token(self):
        for _ in range(MAX_RETRY + 1):
            try:
                resp = self.session.get(BASE_URL + "/", timeout=REQUEST_TIMEOUT)
                resp.raise_for_status()
                self._browser_token = self.session.cookies.get("novel_browser_token", "")
                if self._browser_token:
                    return True
            except Exception:
                pass
            time.sleep(1)
        return False

    def call_read_page(self, book_id, chapter_id, retry=0, rate_limit_retry=0):
        """
        GET /book/queryReadPage — 返回 {book, bookIndex, contentHtml, needBuy, preBookIndexId}
        - 429 → 指数退避重试 (最多 RATE_LIMIT_RETRY 次)
        - 403 → 刷新 token + 重建 session + 重试 (最多 3 次)
        """
        if not self._browser_token and not self.refresh_token():
            raise RuntimeError("无法获取 novel_browser_token")

        api_headers = {
            **API_HEADERS_BASE,
            "X-Browser-Token": self._browser_token,
            "Referer": f"{BASE_URL}/book/{book_id}/{chapter_id}.html",
        }
        params = {"bookId": book_id, "bookIndexId": chapter_id, "contentFormat": "html"}

        try:
            resp = self.session.get(
                f"{BASE_URL}/book/queryReadPage",
                params=params, headers=api_headers, timeout=REQUEST_TIMEOUT,
            )

            # 429 限流 → 指数退避
            if resp.status_code == 429:
                if rate_limit_retry < RATE_LIMIT_RETRY:
                    sleep_time = RATE_LIMIT_BASE_SLEEP * (2 ** rate_limit_retry) + random.uniform(0, 2)
                    print(f"        [限流] 429, 等待 {sleep_time:.1f}s 后重试 ({rate_limit_retry+1}/{RATE_LIMIT_RETRY})")
                    time.sleep(sleep_time)
                    self.refresh_token()
                    return self.call_read_page(book_id, chapter_id, retry, rate_limit_retry + 1)
                raise RuntimeError(f"429 限流, 重试 {RATE_LIMIT_RETRY} 次仍失败")

            # 403 Forbidden → token 过期 / session 被拉黑
            if resp.status_code == 403:
                if retry < 3:
                    print(f"        [403] Forbidden, 重建 session + 等 30s 后重试 ({retry+1}/3)...")
                    time.sleep(30 + random.uniform(0, 10))
                    self._rebuild()
                    self.refresh_token()
                    return self.call_read_page(book_id, chapter_id, retry + 1, rate_limit_retry)
                raise RuntimeError(f"403 Forbidden, 重试 3 次仍失败")

            resp.raise_for_status()
            data = resp.json()

            if data.get("code") == 200:
                return data["data"]

            # API 层 403 token 过期
            if data.get("code") == 403 and retry < 3:
                print(f"        [403] API code=403, 刷新 token 后重试 ({retry+1}/3)...")
                self._rebuild()
                self.refresh_token()
                return self.call_read_page(book_id, chapter_id, retry + 1, rate_limit_retry)

            raise RuntimeError(f"API {data.get('code')}: {data.get('msg')}")
        except RuntimeError:
            raise
        except Exception as e:
            raise RuntimeError(f"API 失败: {e}")

    def query_index_list(self, book_id, page_num=1, page_size=20, retry=0):
        if not self._browser_token and not self.refresh_token():
            raise RuntimeError("无法获取 novel_browser_token")

        api_headers = {
            **API_HEADERS_BASE,
            "X-Browser-Token": self._browser_token,
            "Referer": f"{BASE_URL}/book/indexList-{book_id}.html",
        }
        params = {"bookId": book_id, "pageNum": page_num, "pageSize": page_size}

        try:
            resp = self.session.get(
                f"{BASE_URL}/book/queryIndexList",
                params=params, headers=api_headers, timeout=REQUEST_TIMEOUT,
            )
            if resp.status_code == 429:
                time.sleep(RATE_LIMIT_BASE_SLEEP * 2 + random.uniform(0, 2))
                self.refresh_token()
                return self.query_index_list(book_id, page_num, page_size, retry)
            if resp.status_code == 403 and retry < 3:
                print(f"        [403] 目录 API, 重建 session 后重试 ({retry+1}/3)...")
                time.sleep(30)
                self._rebuild()
                self.refresh_token()
                return self.query_index_list(book_id, page_num, page_size, retry + 1)
            resp.raise_for_status()
            data = resp.json()
            if data.get("code") == 200:
                return data["data"]
            if data.get("code") == 403 and retry < 3:
                self._rebuild()
                self.refresh_token()
                return self.query_index_list(book_id, page_num, page_size, retry + 1)
            raise RuntimeError(f"目录 API {data.get('code')}: {data.get('msg')}")
        except Exception as e:
            raise RuntimeError(f"目录 API 失败: {e}")

# =================== URL 解析 ===================


def extract_ids(url):
    m = re.search(r"/indexList-(\d+)", url)
    if m:
        return m.group(1)
    m = re.search(r"/book/(\d+)", url)
    if m:
        return m.group(1)
    raise ValueError(f"无法从 URL 提取 ID: {url}")


def build_index_url(book_id):
    return f"{BASE_URL}/book/indexList-{book_id}.html"

# =================== 中文数字 → int ===================


_CN_NUM = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}


def _cn_to_int(cn):
    if not cn:
        return 0
    if cn.isdigit():
        return int(cn)
    if cn == "十":
        return 10
    if cn.startswith("十") and len(cn) == 2:
        return 10 + _CN_NUM.get(cn[1], 0)
    result, current = 0, 0
    for ch in cn:
        if ch in _CN_NUM:
            current = _CN_NUM[ch] if ch != "十" else (10 if current == 0 else current * 10)
        elif ch in "百千":
            unit = 100 if ch == "百" else 1000
            current = current if current else unit
            current *= unit
            result += current
            current = 0
        elif ch == "万":
            result = (result + current) * 10000
            current = 0
    result += current
    return result if result > 0 else 0

# =================== 标题清洗 + chapter_no 提取 ===================


def _clean_title(index_name):
    t = re.sub(r"[［\[【].*?[］\]】]$", "", str(index_name)).strip()
    t = re.sub(r"^[:：\s]+", "", t).strip()
    return t


def _extract_chapter_info(title, fallback=0):
    """只提取 chapter_no 数字, chapter_name 固定拼 '第X章' (数据库排序统一)"""
    if not title:
        return fallback, f"第{fallback}章"

    # 阿拉伯数字
    m = re.match(r"第(\d+)(节|章|回|话|集|部|卷|篇)", title)
    if m:
        num = int(m.group(1))
        return num, f"第{num}章"          # ← 这里, 把 {m.group(2)} 改成 章

    # 中文数字
    m = re.match(r"第([零〇一二两三四五六七八九十百千万]+)(节|章|回|话|集|部|卷|篇)", title)
    if m:
        num = _cn_to_int(m.group(1))
        return num, f"第{num}章"          # ← 这里也一样

    return fallback, f"第{fallback}章"


def _is_preface_chapter(title):
    if not title:
        return False
    return title in ("序", "楔子", "引子") or title.startswith(("序", "楔子"))


def _build_novel_info(book):
    cover_url = book.get("picUrl", "")
    if cover_url.startswith("/"):
        cover_url = BASE_URL + cover_url
    return {
        "novel_name": book.get("bookName", ""),
        "novel_author": book.get("authorName", ""),
        "novel_intro": book.get("bookDesc", ""),
        "cover_url": cover_url,
        "novel_status": 1 if book.get("bookStatus") == 1 else 0,
        "novel_category": book.get("catName", "") or "玄幻奇幻",
    }

# =================== contentHtml → 纯文本 ===================


def content_html_to_text(content_html):
    soup = BeautifulSoup(content_html, "lxml")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for tag_name in ["p", "div", "li", "blockquote"]:
        for tag in soup.find_all(tag_name):
            tag.append("\n")
    text = soup.get_text("\n", strip=True)
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if not lines:
        return ""
    INDENT = "\u3000\u3000"
    return "\n" + "\n".join(INDENT + line for line in lines)

# =================== 单章写库 ===================


def _write_error_placeholder(novel, chapter):
    NovelContentModel.objects.update_or_create(
        novel_basicinfo=novel, chapter_basicinfo=chapter,
        defaults={"content": ERROR_PLACEHOLDER},
    )
    chapter.chapter_word_count = len(ERROR_PLACEHOLDER)
    chapter.save()


def save_one_chapter(novel, volume, chapter_no, chapter_name, chapter_title,
                     content_html, need_buy, force=False):
    """返回: 'written' / 'skipped' / 'failed'"""
    if not force:
        existing = NovelChapterModel.objects.filter(
            novel_basicinfo=novel, novel_volume=volume, chapter_name=chapter_name,
        ).first()
        if existing:
            content_obj = NovelContentModel.objects.filter(
                novel_basicinfo=novel, chapter_basicinfo=existing,
            ).first()
            if content_obj and content_obj.content.strip() and content_obj.content.strip() != ERROR_PLACEHOLDER:
                print(f"      ⏭  跳过(已存在): {chapter_name}  {chapter_title}")
                return "skipped"

    with transaction.atomic():
        chapter, created = NovelChapterModel.objects.get_or_create(
            novel_basicinfo=novel, novel_volume=volume, chapter_name=chapter_name,
            defaults={"chapter_no": chapter_no, "chapter_intro": chapter_title},
        )
        if force or created:
            chapter.chapter_no = chapter_no
            chapter.chapter_name = chapter_name
            chapter.chapter_intro = chapter_title

    if need_buy:
        print(f"      [!] VIP章节: {chapter_name}  {chapter_title}")
        _write_error_placeholder(novel, chapter)
        return "failed"

    if not content_html or not content_html.strip():
        print(f"      [!] 正文为空: {chapter_name}  {chapter_title}")
        _write_error_placeholder(novel, chapter)
        return "failed"

    content_text = content_html_to_text(content_html)
    if not content_text.strip():
        print(f"      [!] 解析后空: {chapter_name}  {chapter_title}")
        _write_error_placeholder(novel, chapter)
        return "failed"

    word_count = len(content_text)
    with transaction.atomic():
        chapter.chapter_no = chapter_no
        chapter.chapter_name = chapter_name
        chapter.chapter_intro = chapter_title
        chapter.chapter_word_count = word_count
        chapter.save()
        NovelContentModel.objects.update_or_create(
            novel_basicinfo=novel, chapter_basicinfo=chapter,
            defaults={"content": content_text},
        )

    print(f"      ✓ 写入: {chapter_name}  {chapter_title}  ({word_count}字)")
    return "written"

# =================== Django Command ===================


class Command(BaseCommand):
    help = "书海阁爬虫 —— 边导航边写库, 断点续传安全"

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--novel-id", help="小说数字 ID, 如 1262260513468560605")
        group.add_argument("--chapter-url", help="任一章节 URL")
        group.add_argument("--index-url", help="目录页 URL")

        parser.add_argument("--force", action="store_true",
                            help="强制覆盖已存在章节 (不加则已有内容直接跳过)")
        parser.add_argument("--max-chapters", type=int, default=0,
                            help="本次最多抓 N 章 (0=全部)")
        parser.add_argument("--offset", type=int, default=0,
                            help="跳过前 N 章 (正序) 或 跳过后 N 章 (倒序)")
        parser.add_argument("--sleep", type=float, default=10.0,
                            help="每章等待秒数, 防限流 (默认 10, 建议 8~15)")

    def handle(self, *args, **options):
        # ---- 1. 确定 book_id ----
        if options["novel_id"]:
            book_id = options["novel_id"]
        else:
            book_id = extract_ids(options.get("chapter_url") or options.get("index_url"))

        index_url = build_index_url(book_id)
        force = options["force"]
        sleep_sec = max(1.0, options['sleep'])

        print("=" * 60)
        print(f"小说 ID     : {book_id}")
        print(f"目录页      : {index_url}")
        print(f"force       : {force}   (True=覆盖; False=已有就跳过, 省请求)")
        print(f"offset      : {options['offset']}")
        print(f"max-chapters: {options['max_chapters'] or '全部'}")
        print(f"sleep       : {sleep_sec}s/章  (一遍请求 + 边写边存, Ctrl+C 安全!)")
        print("=" * 60)

        session = WashaiSession()

        # ---- 2. 取起点 ----
        print("\n[*] 初始化...")

        first_page = session.query_index_list(book_id, page_num=1, page_size=20)
        first_list = first_page.get("list") or []
        if not first_list:
            print("✗ 目录 API 没返回任何章节")
            return

        total = first_page.get("total") or 0
        current_id = str(first_list[0]["id"])
        print(f"    总章数: {total}  |  起点(最新): {first_list[0]['indexNum']} | {first_list[0]['indexName']}")
        print(f"    预计: {total*sleep_sec/60:.1f}min  |  Ctrl+C 不丢已写入章节!")

        # ---- 3. 预热拿 novel_info ----
        print("    预热 API token...")
        try:
            warmup = session.call_read_page(book_id, current_id)
            novel_info = _build_novel_info(warmup.get("book", {}))
            current_id = str(warmup.get("bookIndex", {}).get("id") or current_id)
            pre_id = warmup.get("preBookIndexId")
        except Exception as e:
            print(f"✗ API 预热失败: {e}")
            return

        book_name = novel_info.get("novel_name", "")
        novel = NovelBasicInfoModel.objects.filter(novel_name=book_name).first()
        if not novel:
            print(f"✗ 数据库中不存在小说《{book_name}》！请先在 Admin 后台手动创建。")
            return
        print(f"    已匹配: 《{novel.novel_name}》(DB id={novel.id})")

        # ---- 4. 创建 volume ----
        preface_volume, _ = NovelVolumeModel.objects.get_or_create(
            novel_basicinfo=novel, volume_no=1, defaults={"volume_name": "序章"},
        )
        main_volume, _ = NovelVolumeModel.objects.get_or_create(
            novel_basicinfo=novel, volume_no=2, defaults={"volume_name": "正文"},
        )

        # ---- 5. 边导航边写库 ----
        seen_ids = set()
        stats = {"written": 0, "skipped": 0, "failed": 0}
        step = 0
        max_ch = options["max_chapters"]
        offset = options["offset"]
        should_write = offset == 0   # offset>0 时先跳过前 offset 章

        # 先处理预热那次
        step = 1
        seen_ids.add(current_id)
        self._save_step(warmup, novel, preface_volume, main_volume, force, stats)

        try:
            while step <= total + 100:
                # 终止: 没上一章了
                if not pre_id or str(pre_id) == "0":
                    print(f"      ✓ 到达第一章, 停止导航")
                    break

                current_id = str(pre_id)
                time.sleep(sleep_sec + random.uniform(0, 1.5))

                data = None
                for attempt in range(1, 4):
                    try:
                        data = session.call_read_page(book_id, current_id)
                        break
                    except Exception as e:
                        if attempt == 3:
                            print(f"      ✗ call_read_page 连续3次失败: {e}")
                            print(f"      (已写入的章节不丢, 重跑 --novel-id {book_id} 会自动断点续传)")
                            return
                        print(f"      重试 {attempt}/3, 等 {sleep_sec*attempt*3:.0f}s...")
                        time.sleep(sleep_sec * attempt * 3)

                book_index = data.get("bookIndex") or {}
                ch_id = str(book_index.get("id") or current_id)
                pre_id = data.get("preBookIndexId")

                if not ch_id or ch_id in seen_ids:
                    print(f"      ✓ 遇到重复 ID, 停止导航")
                    break
                seen_ids.add(ch_id)

                step += 1

                # offset / max 控制
                if offset > 0 and step <= offset:
                    idx = book_index.get("indexNum", "?")
                    name = book_index.get("indexName", "")
                    print(f"      [跳过 offset {step}/{offset}] indexNum={idx} | {name[:20]}")
                    continue

                if max_ch > 0 and stats.get("written", 0) + stats.get("skipped", 0) >= max_ch:
                    print(f"      ✓ 已达 max-chapters={max_ch}, 停止")
                    break

                # 立即写库!
                self._save_step(data, novel, preface_volume, main_volume, force, stats)

        except KeyboardInterrupt:
            print(f"\n\n[!] 用户中断, 已写入的 {stats.get('written',0)} 章不会丢!")
            print(f"    重跑 --novel-id {book_id} 会自动跳过已存在章节续传")

        # ---- 6. 收尾 ----
        novel.novel_word_count = novel.novel_word_count or 0
        novel.save()

        print(f"\n{'='*60}")
        print(f"✓ 《{novel.novel_name}》本次结束!")
        print(f"    写入 {stats.get('written',0)} 章  |  跳过 {stats.get('skipped',0)} 章  |  失败 {stats.get('failed',0)} 章")
        print(f"{'='*60}")

    @staticmethod
    def _save_step(data, novel, preface_volume, main_volume, force, stats):
        """解析一章 API 数据 + 立即写库, 更新 stats"""
        book_index = data.get("bookIndex") or {}
        index_num = book_index.get("indexNum") or 0
        index_name = book_index.get("indexName") or ""
        content_html = data.get("contentHtml", "") or ""
        need_buy = data.get("needBuy", False)

        clean_title = _clean_title(index_name)
        chapter_no, chapter_name = _extract_chapter_info(clean_title, fallback=index_num)
        volume = preface_volume if _is_preface_chapter(clean_title) else main_volume

        result = save_one_chapter(
            novel, volume, chapter_no, chapter_name, clean_title,
            content_html, need_buy, force=force,
        )
        stats[result] = stats.get(result, 0) + 1
