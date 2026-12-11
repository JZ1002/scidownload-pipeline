#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""环境自检：Python 版本 / 浏览器 / EndNote / 仓库文件完整性（SHA256SUMS）。

只读检查，不做任何修改。退出码 0=就绪 / 1=有缺失项。
"""
from __future__ import annotations

import hashlib
import os
import platform
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

BROWSER_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Microsoft\Edge\Application\msedge.exe"),
]

ENDNOTE_CANDIDATES = [
    r"C:\Program Files (x86)\EndNote 21\EndNote.exe",
    r"C:\Program Files\EndNote 21\EndNote.exe",
    r"C:\Program Files (x86)\EndNote 20\EndNote.exe",
    r"C:\Program Files\EndNote 20\EndNote.exe",
    r"C:\Program Files (x86)\Clarivate\EndNote 21\EndNote.exe",
]


def first_existing(paths) -> str:
    for p in paths:
        if p and os.path.isfile(p):
            return p
    return ""


def verify_sums() -> bool:
    sums = os.path.join(HERE, "SHA256SUMS.txt")
    if not os.path.exists(sums):
        print("(i) 未找到 SHA256SUMS.txt —— 跳过完整性校验（建议从官方 Release/仓库下载）。")
        return True
    ok = True
    with open(sums, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or "  " not in line:
                continue
            digest, name = line.split("  ", 1)
            path = os.path.join(HERE, name)
            if not os.path.isfile(path):
                print(f"✗ 缺少文件：{name}")
                ok = False
                continue
            actual = hashlib.sha256(open(path, "rb").read()).hexdigest()
            if actual != digest:
                print(f"✗ 哈希不一致：{name}（可能被修改或下载损坏）")
                ok = False
    if ok:
        print("✓ 文件完整性校验通过（SHA256SUMS.txt）")
    return ok


def main() -> int:
    ok = True
    print(f"scidownload-pipeline 环境自检 | {platform.system()} | Python {platform.python_version()}")

    if sys.version_info >= (3, 10):
        print(f"✓ Python {platform.python_version()}（≥3.10）")
    else:
        print("✗ 需要 Python ≥ 3.10")
        ok = False

    browser = first_existing(BROWSER_CANDIDATES)
    if browser:
        print(f"✓ 浏览器：{browser}")
    else:
        print("✗ 未找到 Chrome/Edge；请安装其一，或由 SCIDownload --browser 参数指定路径")
        ok = False

    endnote = first_existing(ENDNOTE_CANDIDATES)
    if endnote:
        print(f"✓ EndNote：{endnote}")
    else:
        print("(i) 未找到 EndNote —— 仅影响自动归档；只下载不归档可忽略。")

    main_script = os.path.join(HERE, "scidownload", "3.SCIDownload.py")
    cdp = os.path.join(HERE, "scidownload", "SCIDownload_cdp.py")
    if os.path.isfile(main_script) and os.path.isfile(cdp):
        print("✓ SCIDownload 硬化版文件齐全")
    else:
        print("✗ scidownload/ 目录文件不齐（缺 3.SCIDownload.py 或 SCIDownload_cdp.py）")
        ok = False

    if os.path.isfile(os.path.join(HERE, "endnote_pipeline", "endnote_pipeline.py")):
        print("✓ endnote_pipeline 就绪")
    else:
        print("✗ 缺少 endnote_pipeline/endnote_pipeline.py")
        ok = False

    if not verify_sums():
        ok = False

    print()
    if ok:
        print("环境就绪。下一步：")
        print("  python endnote_pipeline\\endnote_pipeline.py setup")
        print("  python endnote_pipeline\\endnote_pipeline.py libraries")
        print("  python endnote_pipeline\\endnote_pipeline.py config --set endnote_library \"<目标库.enl>\"")
    else:
        print("存在缺失项，按上面 ✗ 处理后重试。")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())