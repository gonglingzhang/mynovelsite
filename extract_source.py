# -*- coding: utf-8 -*-
"""
软著源代码提取脚本
收集项目中你自己编写的源代码（.py / .html / .js / .css），
自动排除第三方依赖、缓存、媒体、静态收集目录，输出到一个纯文本文件，
方便粘贴进 Word，再加页眉、分页转 PDF 提交软著。

用法：
    1. 把本脚本放到 Django 项目根目录（manage.py 所在那一层）
    2. 命令行执行：python extract_source.py
    3. 同目录生成 source_code.txt，即收集到的全部源代码
"""

from pathlib import Path

# ============ 配置区（按需修改）============

# 需要收集的源代码后缀
INCLUDE_SUFFIXES = {".py", ".html", ".js", ".css"}

# 需要排除的目录名（第三方依赖 / 缓存 / 媒体 / 静态收集产物）
EXCLUDE_DIRS = {
    "venv", ".venv", "env",          # 虚拟环境
    ".git", ".idea", ".vscode",      # 版本库 / IDE 配置
    "__pycache__", "node_modules",   # 缓存 / 前端依赖
    "media", "staticfiles",          # 上传图片 / collectstatic 收集后的静态文件
    "migrations",                    # Django 自动生成的迁移文件（如需要保留可删掉这一行）
    "bootstrap5", "jquery", "font-awesome", "wangeditor", "jquery-3.6.0.min.js", "all.min.css"
}
# 注意：开发目录 static/ 下你手写的 js、css 会保留；
# 若里面放了下载的第三方前端库（bootstrap、jquery 等），请把对应文件夹名加进上面集合。

# 需要排除的文件名
EXCLUDE_FILES = {
    "db.sqlite3", "db.sqlite3-journal",
    "manage.py",                     # Django 自带入口，若想计入可删掉这一行
    "extract_source.py",             # 本脚本自身，不计入源代码
}

# 输出文件名
OUTPUT_FILE = "source_code.txt"

# =======================================


def collect_files(root: Path):
    """遍历目录，返回符合条件的源代码文件列表（按路径排序，保证前后顺序稳定）"""
    files = []
    for path in root.rglob("*"):
        # 排除目录：路径中任意一段命中排除目录名就跳过
        if any(part in EXCLUDE_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        if path.suffix.lower() not in INCLUDE_SUFFIXES:
            continue
        if path.name in EXCLUDE_FILES:
            continue
        files.append(path)
    return sorted(files, key=lambda p: str(p.relative_to(root)))


def main():
    root = Path(__file__).resolve().parent
    files = collect_files(root)

    total_lines = 0
    lines = []

    for f in files:
        rel = f.relative_to(root)
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            lines.append(f"/* 读取失败：{rel}，原因：{e} */\n")
            continue

        code_lines = text.splitlines()
        total_lines += len(code_lines)

        # 文件分隔标题，方便核对来源
        lines.append("=" * 60)
        lines.append(f"# 文件：{rel}")
        lines.append("=" * 60)
        lines.extend(code_lines)
        lines.append("")  # 文件间空一行

    out = root / OUTPUT_FILE
    out.write_text("\n".join(lines), encoding="utf-8")

    # 按后缀统计
    stat = {s: 0 for s in INCLUDE_SUFFIXES}
    for f in files:
        stat[f.suffix.lower()] += 1

    print(f"共收集 {len(files)} 个源文件，合计 {total_lines} 行")
    for s, n in stat.items():
        print(f"  {s}: {n} 个文件")
    print(f"输出文件：{out}")


if __name__ == "__main__":
    main()
