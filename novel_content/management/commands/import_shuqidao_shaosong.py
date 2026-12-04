# -*- coding: utf-8 -*-
"""
书旗岛小说爬虫 —— 导入到 Django 数据库

用法:
    python manage.py import_shuqidao --chapter-url https://shuqidao.com/novel/7236/chapter/5660174
    python manage.py import_shuqidao --novel-id 7236
    python manage.py import_shuqidao --novel-id 7236 --author-username admin --author "榴弹怕水"
"""

import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from django.conf import settings as django_settings
from django.core.management.base import BaseCommand
from django.db import transaction

from novel_authentication.models import NovelUserModel
from novel_content.models import (
    NovelBasicInfoModel, NovelCategoryModel,
    NovelVolumeModel, NovelChapterModel, NovelContentModel,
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
    "Referer": "https://shuqidao.com/",
}

REQUEST_INTERVAL = 1.5
REQUEST_TIMEOUT = 15
MAX_RETRY = 3
BASE_URL = "https://shuqidao.com"

# =================== 网络 ===================


def fetch(url: str) -> str:
    """带重试的 HTTP GET"""
    for attempt in range(1, MAX_RETRY + 1):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            return resp.text
        except Exception as e:
            print(f"  [!] 第 {attempt}/{MAX_RETRY} 次请求失败 {url}: {e}")
            if attempt < MAX_RETRY:
                time.sleep(2 * attempt)
            else:
                raise

# =================== URL 解析 ===================


def extract_novel_id(url: str) -> str:
    """从各种 URL 中提取小说 ID"""
    # 格式: /novel/7236/chapter/xxx
    m = re.search(r'/novel/(\d+)', url)
    if m:
        return m.group(1)
    raise ValueError(f"无法从 URL 中提取小说 ID: {url}")


def build_index_url(novel_id: str) -> str:
    return f"{BASE_URL}/novel/{novel_id}/chapters"


def build_intro_url(novel_id: str) -> str:
    return f"{BASE_URL}/novel/{novel_id}/"

# =================== 页面解析 ===================


def parse_intro_page(html: str) -> dict:
    """
    解析小说简介页，返回书名、作者、简介、封面、完结状态等。
    注：简介页结构未知，返回的字段可能为空，由命令行参数兜底。
    """
    soup = BeautifulSoup(html, "lxml")
    result = {
        "novel_name": "",
        "novel_author": "",
        "novel_intro": "",
        "cover_url": "",
        "novel_status": 0,  # 0=连载, 1=完结
    }

    # 从 meta og:image 拿封面
    og_image = soup.find("meta", property="og:image")
    if og_image and og_image.get("content"):
        result["cover_url"] = og_image["content"]

    # 从 <title> 尝试拿书名
    title_tag = soup.find("title")
    if title_tag:
        title_text = title_tag.get_text(strip=True)
        # "绍宋目录-书旗岛" / "绍宋-书旗岛" / "绍宋 第一章 xxx-书旗岛"
        name = re.sub(r"[-—·].*$", "", title_text).strip()
        # 去掉尾部的"目录"/"第x章"
        name = re.sub(r"目录.*$", "", name).strip()
        name = re.sub(r"第.{1,3}章.*$", "", name).strip()
        result["novel_name"] = name

    # 尝试常见 CSS 选择器找作者和简介
    # 这里做兜底，因为简介页没爬过，尽量多试几种
    author_selectors = [
        "span.author", "a.author", ".novel-author", ".book-author",
        "span[itemprop='author']", ".author-name", "span.meta-author",
    ]
    for sel in author_selectors:
        tag = soup.select_one(sel)
        if tag:
            result["novel_author"] = tag.get_text(strip=True)
            break

    intro_selectors = [
        ".novel-intro", ".book-intro", ".intro", ".content",
        "div[itemprop='description']", "article.intro", "#intro",
    ]
    for sel in intro_selectors:
        tag = soup.select_one(sel)
        if tag:
            result["novel_intro"] = tag.get_text(strip=True)
            break

    # 从 meta description 兜底简介
    if not result["novel_intro"]:
        meta_desc = soup.find("meta", attrs={"name": "description"})
        if meta_desc and meta_desc.get("content"):
            result["novel_intro"] = meta_desc["content"]

    # 检测完结状态
    if title_tag and "完" in title_tag.get_text():
        result["novel_status"] = 1
    for sel in [".status", ".book-status", "span.status"]:
        tag = soup.select_one(sel)
        if tag and "完" in tag.get_text():
            result["novel_status"] = 1
            break

    return result


def parse_index_page(html: str) -> dict:
    """
    解析目录页，返回:
    {
        'novel_name': '绍宋',
        'cover_url': 'https://shuqidao.com/covers/7236.jpg',
        'chapters': [
            {'chapter_name': '第一章 明道宫', 'chapter_url': 'https://.../chapter/5660174'},
            ...
        ]
    }
    """
    soup = BeautifulSoup(html, "lxml")
    result = {"novel_name": "", "cover_url": "", "chapters": []}

    # 书名：从 <title> 或 <h1>
    title_tag = soup.find("title")
    if title_tag:
        title_text = title_tag.get_text(strip=True)
        name = re.sub(r"[-—·].*$", "", title_text).strip()
        name = re.sub(r"目录.*$", "", name).strip()
        result["novel_name"] = name

    h1 = soup.find("h1")
    if h1:
        h1_text = h1.get_text(strip=True)
        h1_name = re.sub(r"目录.*$", "", h1_text).strip()
        if h1_name:
            result["novel_name"] = h1_name

    # 封面：从 meta og:image
    og_image = soup.find("meta", property="og:image")
    if og_image and og_image.get("content"):
        result["cover_url"] = og_image["content"]

    # 章节链接：所有 <div class="grid gap-2..."> 下面的 <a> 标签
    # 这个网站目录页的章节是在一个 grid div 里，所有章节 a 标签格式统一
    chapter_links = soup.select("div.grid a[href*='/chapter/']")
    if not chapter_links:
        # 兜底：直接找所有包含 /chapter/ 的链接
        chapter_links = soup.find_all("a", href=re.compile(r"/chapter/\d+"))

    for a in chapter_links:
        href = a.get("href", "")
        if not href:
            continue
        full_url = urljoin(BASE_URL, href)

        # 章节名文本：去掉开头的数字序号（如 "1. 第一章 明道宫" → "第一章 明道宫"）
        raw_name = a.get_text(strip=True)
        clean_name = re.sub(r"^\d+\.\s*", "", raw_name)

        result["chapters"].append({
            "chapter_name": clean_name,
            "chapter_url": full_url,
        })

    return result


def split_into_volumes(chapters: list) -> list:
    """
    根据章节标题中的"第一章"自动切分卷。
    网站没有显式卷划分，但每一卷都以"第一章"重新开始编号。
    """
    volumes = []
    current_volume_chapters = []
    volume_counter = 1

    for ch in chapters:
        # 判断是否是新一卷的开始（标题以"第一章"开头，或包含"卷"字）
        is_new_volume = (
            ch["chapter_name"].startswith("第一章")
            and len(current_volume_chapters) > 0
        ) or (
            re.search(r"^第[一二三四五六七八九十百]+卷", ch["chapter_name"])
        )

        if is_new_volume and current_volume_chapters:
            volumes.append({
                "volume_no": volume_counter,
                "volume_name": f"第{_cn_num(volume_counter)}卷",
                "chapters": current_volume_chapters,
            })
            volume_counter += 1
            current_volume_chapters = []

        current_volume_chapters.append(ch)

    if current_volume_chapters:
        volumes.append({
            "volume_no": volume_counter,
            "volume_name": f"第{_cn_num(volume_counter)}卷",
            "chapters": current_volume_chapters,
        })

    # 如果没识别出多卷，就给个默认的"正文"卷
    if len(volumes) == 1:
        volumes[0]["volume_name"] = "正文"

    return volumes


# 阿拉伯数字 → 中文数字（支持 1-99）
_CN_NUMS = "零一二三四五六七八九"


def _cn_num(n: int) -> str:
    if n <= 10:
        return _CN_NUMS[n] if n > 0 else "零"
    if n < 20:
        return "十" + _CN_NUMS[n % 10]
    tens, units = divmod(n, 10)
    return _CN_NUMS[tens] + "十" + (_CN_NUMS[units] if units else "")


def parse_chapter_page(html: str, debug=False) -> str:
    """
    解析章节正文，返回带段落缩进的纯文本。
    网页里的 <p> 和 <br> 都会被正确识别为段落边界，
    每段开头加两个全角空格（中文小说标准缩进）。
    """
    soup = BeautifulSoup(html, "lxml")

    # 移除干扰标签
    for bad in soup.select(
        "script, style, iframe, .ad, .ads, .advertisement, noscript"
    ):
        bad.decompose()

    content_div = soup.select_one("#content")
    if not content_div:
        for sel in [".content", ".read-content", "article"]:
            content_div = soup.select_one(sel)
            if content_div:
                break

    if not content_div:
        print("    [!] 找不到正文容器")
        return ""

    # --- 关键 debug：看一眼 #content 里到底是什么标签结构 ---
    if debug:
        child_tags = [c.name for c in content_div.children if getattr(c, 'name', None)]
        print(f"    [debug] content 直接子标签: {child_tags[:20]}")
        p_count = len(content_div.find_all("p"))
        br_count = len(content_div.find_all("br"))
        div_count = len(content_div.find_all("div"))
        print(f"    [debug] p={p_count}, br={br_count}, div={div_count}")

    # 先把 <br> 替换成换行符
    for br in content_div.find_all("br"):
        br.replace_with("\n")

    # 再把块级元素之间插换行
    for tag_name in ["p", "div", "li", "blockquote"]:
        for tag in content_div.find_all(tag_name):
            tag.append("\n")

    text = content_div.get_text("\n", strip=True)

    # 按换行切分段落
    lines = []
    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if line:
            lines.append(line)

    if debug:
        print(f"    [debug] 识别到 {len(lines)} 个段落")
        for i, ln in enumerate(lines[:5]):
            print(f"    [debug] line[{i}]: {ln[:40]}...")

    if not lines:
        return ""

    # 每段加两个全角空格缩进
    INDENT = "\u3000\u3000"
    paragraphs = [INDENT + line for line in lines]

    # 开头空一行 + 每段缩进 + 段间单换行
    result = "\n" + "\n".join(paragraphs)

    if debug:
        print(f"    [debug] 前 200 字符 repr: {repr(result[:200])}")

    return result

# =================== 章节标题解析 ===================


# 中文数字字符 → 阿拉伯值
_CN_DIGITS = {
    "零": 0, "〇": 0,
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def cn_num_to_int(s: str) -> int:
    """中文数字转阿拉伯数字。支持 零~九千九百九十九。"""
    if not s:
        return 0
    total = 0
    current = 0
    for ch in s:
        if ch in _CN_DIGITS:
            current = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if current == 0:
                current = 1
            total += current * unit
            current = 0
        else:
            # 遇到非数字字符就停
            break
    return total + current


def parse_chapter_title(raw_title: str) -> tuple:
    """
    解析网站章节标题，返回 (chapter_no, chapter_name, chapter_intro)。

    输入:
        '第二十五章 一将之论'
        '第一章 明道宫'
        '第 三章  朕的心腹都在哪里？'
        '番外·除夕小记'        ← 没有编号，fallback
    输出:
        (25, '第25章', '一将之论')
        (1,  '第1章',  '明道宫')
        (3,  '第3章',  '朕的心腹都在哪里？')
        (0,  '',       '番外·除夕小记')
    """
    import re

    # 先尝试阿拉伯数字格式：第 123 章 xxx
    m = re.match(r'^\s*第\s*(\d+)\s*章\s*(.*)', raw_title)
    if m:
        no = int(m.group(1))
        intro = m.group(2).strip()
        return no, f"第{no}章", intro

    # 再尝试中文数字格式：第 二十五 章 xxx
    m = re.match(r'^\s*第\s*([零〇一二两三四五六七八九十百千万]+?)\s*章\s*(.*)', raw_title)
    if m:
        cn_part = m.group(1)
        intro = m.group(2).strip()
        no = cn_num_to_int(cn_part)
        return no, f"第{no}章", intro

    # fallback：没有识别到编号
    return 0, "", raw_title.strip()


# =================== 数据库 ===================


def get_or_create_user(username: str) -> NovelUserModel:
    try:
        return NovelUserModel.objects.get(username=username)
    except NovelUserModel.DoesNotExist:
        return NovelUserModel.objects.create_user(
            username=username,
            email=f"{username}@example.com",
            password="changeme123",
        )


def download_cover(cover_url: str, save_dir: Path) -> str:
    """下载封面图，返回文件名（相对 MEDIA_ROOT 的路径段）"""
    if not cover_url:
        return ""
    try:
        resp = requests.get(cover_url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        ext = Path(urlparse(cover_url).path).suffix or ".jpg"
        filename = f"cover_{int(time.time())}{ext}"
        save_dir.mkdir(parents=True, exist_ok=True)
        (save_dir / filename).write_bytes(resp.content)
        return filename
    except Exception as e:
        print(f"  [!] 封面下载失败: {e}")
        return ""


def save_to_db(novel_info: dict, volumes: list, author_user: NovelUserModel, force_overwrite=False):
    """写入数据库（每章单独事务，中途中断不丢失已写入数据）"""

    # 2. 查找已存在的小说（只查不创建，不存在则报错）
    novel_name = novel_info["novel_name"]
    novel = NovelBasicInfoModel.objects.filter(novel_name=novel_name).first()

    if not novel:
        self.stdout.write(self.style.ERROR(
            f"\n✗ 数据库中不存在小说《{novel_name}》！\n"
            f"  请先在 Django Admin 后台手动创建这本小说（书名必须完全一致），\n"
            f"  然后再重新运行爬虫命令。\n"
            f"  Admin 地址: http://127.0.0.1:8000/admin/novel_content/novelbasicinfomodel/add/"
        ))
        return

    print(f"  [i] 已匹配到小说《{novel.novel_name}》(id={novel.id})，开始抓取章节...")

    # 4. 卷 + 章节 + 正文 —— 每章一个独立事务
    total_word_count = novel.novel_word_count  # 从已有总字数开始累加
    for vol_data in volumes:
        with transaction.atomic():
            volume, _ = NovelVolumeModel.objects.get_or_create(
                novel_basicinfo=novel,
                volume_name=vol_data["volume_name"],
                defaults={"volume_no": vol_data["volume_no"]},
            )

        for ch_idx, ch_data in enumerate(vol_data["chapters"], start=1):
            # 每章都用 atomic(数据库默认 autocommit=False 时需要)
            chapter_word_count = _save_single_chapter(
                novel, volume, ch_idx, ch_data, force=force_overwrite
            )
            if chapter_word_count is None:
                # 抓取失败或跳过，不计入
                continue
            total_word_count += chapter_word_count
            time.sleep(REQUEST_INTERVAL)

    # 5. 更新总字数
    novel.novel_word_count = total_word_count
    novel.save()
    print(f"\n✓ 《{novel.novel_name}》导入完成！总字数: {total_word_count} 字")


def _save_single_chapter(novel, volume, ch_idx, ch_data, force=False):
    """抓取并保存单个章节，返回章节字数（None 表示失败）"""
    raw_title = ch_data["chapter_name"]

    # 从网站原始标题拆出三个字段
    parsed_no, parsed_name, parsed_intro = parse_chapter_title(raw_title)
    # 如果网站没编号，就用爬虫遍历的索引兜底
    final_no = parsed_no if parsed_no > 0 else ch_idx
    final_name = parsed_name or f"第{final_no}章"
    final_intro = parsed_intro or raw_title

    with transaction.atomic():
        # 查找：优先按 name 精确匹配，再按 volume + no 兜底
        chapter = NovelChapterModel.objects.filter(
            novel_basicinfo=novel,
            novel_volume=volume,
            chapter_name=final_name,
        ).first()

        if not chapter:
            chapter = NovelChapterModel.objects.filter(
                novel_basicinfo=novel,
                novel_volume=volume,
                chapter_no=final_no,
            ).first()

        if chapter:
            if force:
                chapter.chapter_no = final_no
                chapter.chapter_name = final_name
                chapter.chapter_intro = final_intro
                chapter.save()
        else:
            chapter = NovelChapterModel.objects.create(
                novel_basicinfo=novel,
                novel_volume=volume,
                chapter_no=final_no,
                chapter_name=final_name,
                chapter_intro=final_intro,
            )

    # 非 force 模式下，已有内容则跳过
    if not force:
        content_obj = NovelContentModel.objects.filter(
            novel_basicinfo=novel, chapter_basicinfo=chapter
        ).first()
        if content_obj and content_obj.content.strip():
            print(f"      跳过(已存在): {chapter.chapter_name}")
            return chapter.chapter_word_count

    # 抓取正文
    print(f"      抓取: {chapter.chapter_name}")
    try:
        html = fetch(ch_data["chapter_url"])
        # 第一章用 debug 模式看结构
        is_first = (novel.novel_chapter.count() <= 1) and (chapter.chapter_no <= 3)
        content_text = parse_chapter_page(html, debug=is_first)
    except Exception as e:
        print(f"        [!] 失败: {e}")
        return None

    if not content_text.strip():
        print(f"        [!] 内容为空，跳过")
        return None

    word_count = len(content_text)

    # 写入正文（独立小事务）
    with transaction.atomic():
        chapter.chapter_word_count = word_count
        chapter.save()
        NovelContentModel.objects.update_or_create(
            novel_basicinfo=novel,
            chapter_basicinfo=chapter,
            defaults={"content": content_text},
        )

    return word_count

# =================== Django Command 入口 ===================


class Command(BaseCommand):
    """Django management command 入口"""

    help = "从书旗岛爬取小说并导入到本站数据库"

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--novel-id", help="小说数字 ID，如 7236")
        group.add_argument("--chapter-url", help="任一章节 URL，自动提取小说 ID")
        group.add_argument("--index-url", help="目录页 URL")

        parser.add_argument("--author-username", default="admin",
                            help="Django 中作为小说作者的用户名（默认 admin）")
        parser.add_argument("--author", default="",
                            help="小说原作者名（用于兜底）")
        parser.add_argument("--category", default="历史",
                            help="小说分类（默认 历史）")
        parser.add_argument("--skip-intro", action="store_true",
                            help="跳过简介页抓取（简介/作者用 --author 参数兜底）")
        parser.add_argument("--force", action="store_true",
                            help="强制覆盖已存在的章节内容（重新抓取全部）")

    def handle(self, *args, **options):
        # 1. 确定目录页 URL
        if options["novel_id"]:
            novel_id = options["novel_id"]
        elif options["chapter_url"]:
            novel_id = extract_novel_id(options["chapter_url"])
        else:
            novel_id = extract_novel_id(options["index_url"])

        index_url = build_index_url(novel_id)
        intro_url = build_intro_url(novel_id)

        self.stdout.write("=" * 60)
        self.stdout.write(f"小说 ID : {novel_id}")
        self.stdout.write(f"目录页  : {index_url}")
        self.stdout.write(f"简介页  : {intro_url}")
        self.stdout.write(f"作者用户: {options['author_username']}")
        self.stdout.write("=" * 60)

        # 2. 抓目录页
        self.stdout.write("\n[1/4] 抓取目录页...")
        try:
            index_html = fetch(index_url)
        except Exception as e:
            self.stderr.write(f"✗ 目录页抓取失败: {e}")
            return

        # 3. 抓简介页（可选）
        intro_info = {}
        if not options["skip_intro"]:
            self.stdout.write("[2/4] 抓取简介页...")
            try:
                intro_html = fetch(intro_url)
                intro_info = parse_intro_page(intro_html)
                self.stdout.write(
                    f"      解析到: 书名={intro_info.get('novel_name')!r}, "
                    f"作者={intro_info.get('novel_author')!r}, "
                    f"封面={'是' if intro_info.get('cover_url') else '否'}"
                )
            except Exception as e:
                self.stdout.write(f"  [!] 简介页失败（可忽略）: {e}")

        force_overwrite = options["force"]

        # 4. 解析目录 + 合并信息
        self.stdout.write("[3/4] 解析目录结构...")
        index_info = parse_index_page(index_html)

        novel_name = intro_info.get("novel_name") or index_info["novel_name"]
        cover_url = intro_info.get("cover_url") or index_info.get("cover_url", "")
        novel_author = intro_info.get("novel_author") or options["author"]
        novel_intro = intro_info.get("novel_intro", "")
        novel_status = intro_info.get("novel_status", 0)

        self.stdout.write(f"      书名    : {novel_name}")
        self.stdout.write(f"      作者    : {novel_author or '(未知)'}")
        self.stdout.write(f"      简介    : {novel_intro[:50]}...")
        self.stdout.write(f"      章节总数: {len(index_info['chapters'])}")

        if not index_info["chapters"]:
            self.stderr.write("\n✗ 没解析到任何章节链接！可能是目录页 HTML 结构变了。")
            return

        # 自动划分卷
        volumes = split_into_volumes(index_info["chapters"])
        self.stdout.write(f"      自动识别 : {len(volumes)} 卷")
        for v in volumes:
            self.stdout.write(f"        {v['volume_name']}: {len(v['chapters'])} 章")

        novel_info = {
            "novel_name": novel_name,
            "novel_author": novel_author,
            "novel_intro": novel_intro,
            "cover_url": cover_url,
            "novel_status": novel_status,
            "novel_category": options["category"],
        }

        # 5. 写入数据库
        self.stdout.write(f"\n[4/4] 写入数据库（每章间隔 {REQUEST_INTERVAL}s）...")
        author_user = get_or_create_user(options["author_username"])
        self.stdout.write(f"      Django 用户: {author_user.username} (id={author_user.id})\n")

        save_to_db(novel_info, volumes, author_user, force_overwrite=options["force"])

        self.stdout.write(self.style.SUCCESS(f"\n✓ 《{novel_name}》导入完成！"))
