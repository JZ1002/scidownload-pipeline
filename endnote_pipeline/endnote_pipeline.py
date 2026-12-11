#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EndNote PDF Pipeline —— 一键查找/下载文献 PDF 并归档到 EndNote 的【指定库】。

纯 Python 标准库；底层调用硬化版 SCIDownload（真浏览器 + 机构权限）。

多库机制（重要）：
  EndNote 的 PDF 自动导入是应用级全局设置，PDF 会进入“当前活动/打开的库”，
  没有按库导入的 API。本插件的做法：
    1. 你指定目标库（config.endnote_library 或 --library）；
    2. 归档前解析 EndNote 窗口标题，校验目标库是否已打开；
    3. 未打开则用 EndNote.exe "<目标库.enl>" 启动/激活它；
    4. 仍不匹配则拒绝导入（除非 --force），避免 PDF 进错库。
  多个库同时打开时，自动导入进入活动库；插件会告警，建议导入时只开目标库。

可被任意 agent（Qoder / Claude / 其他）通过 shell 调用：
  稳定子命令与参数；--json 机器可读输出；退出码 0=全成 / 1=部分 / 2=错误。

子命令：
  run        下载 + 归档到指定库
  download   只下载
  archive    只归档（从已有 SCIDownload 输出目录）
  libraries  发现所有 .enl 库 + 显示当前打开的库
  config     查看/修改配置（含 endnote_library）
  setup      建目录 + 检查 EndNote + 一次性配置指引

示例：
  python endnote_pipeline.py libraries
  python endnote_pipeline.py config --set endnote_library "E:\\文献库\\MyLibrary.enl"
  python endnote_pipeline.py run --dois dois.txt --json
  python endnote_pipeline.py run --dois dois.txt --library "E:\\文献库\\Other.enl"
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")

DEFAULT_CONFIG = {
    # 仓库内相对布局：<repo>/endnote_pipeline/../scidownload；也可用 config 覆盖为绝对路径
    "scidownload_dir": os.path.abspath(os.path.join(HERE, "..", "scidownload")),
    "work_dir": os.path.join(HERE, "runs"),
    "endnote_import_dir": os.path.join(HERE, "endnote-import"),
    "si_archive_dir": os.path.join(HERE, "si-archive"),
    "endnote_exe": "",          # 留空 = 自动探测常见安装路径；也可指定绝对路径
    "endnote_library": "",      # 目标库 .enl 完整路径（必设）
    "library_search_roots": [],  # 库发现扫描根目录；config --set 时用分号/逗号分隔
    "si": True,
    "ephemeral_profile": True,
    "login_wait": 0,
    "retry_failed": 2,
}

ENDNOTE_EXE_CANDIDATES = [
    r"C:\Program Files (x86)\EndNote 21\EndNote.exe",
    r"C:\Program Files\EndNote 21\EndNote.exe",
    r"C:\Program Files (x86)\EndNote 20\EndNote.exe",
    r"C:\Program Files\EndNote 20\EndNote.exe",
    r"C:\Program Files (x86)\Clarivate\EndNote 21\EndNote.exe",
]

LIST_KEYS = {"library_search_roots"}


def resolve_endnote_exe(cfg: dict) -> str:
    """配置指定且存在则用之；否则扫描常见安装路径。"""
    exe = cfg.get("endnote_exe") or ""
    if exe and os.path.isfile(exe):
        return exe
    for cand in ENDNOTE_EXE_CANDIDATES:
        if os.path.isfile(cand):
            return cand
    return ""


# ----------------------------------------------------------------- config
def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                cfg.update(json.load(f))
        except (OSError, ValueError):
            pass
    return cfg


def save_config(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def log(msg: str) -> None:
    print(msg, flush=True)


# ----------------------------------------------------------------- EndNote multi-library
def open_endnote_windows() -> list:
    """返回 EndNote 窗口标题列表（GBK 解码，兼容中文库名）。"""
    if os.name != "nt":
        return []
    try:
        proc = subprocess.run(
            ["tasklist", "/V", "/FI", "IMAGENAME eq EndNote.exe", "/FO", "CSV", "/NH"],
            capture_output=True, timeout=15)
        out = proc.stdout.decode("gbk", errors="replace")
    except Exception:
        return []
    titles = []
    for row in csv.reader(out.splitlines()):
        if row and row[0].strip().lower() == "endnote.exe" and len(row) >= 9:
            titles.append(row[-1].strip())
    return titles


def library_name_from_title(title: str) -> str:
    if " - " in title:
        return title.split(" - ", 1)[1].strip()
    return title.strip()


def open_library_names() -> list:
    return [library_name_from_title(t) for t in open_endnote_windows()]


def endnote_running() -> bool:
    return bool(open_endnote_windows())


def discover_libraries(cfg: dict) -> list:
    found = []
    for root in cfg.get("library_search_roots", []):
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            depth = dirpath[len(root):].count(os.sep)
            if depth >= 5:
                dirnames[:] = []
                continue
            for fn in filenames:
                if fn.lower().endswith(".enl"):
                    found.append(os.path.join(dirpath, fn))
    return sorted(set(found))


def launch_endnote(cfg: dict, library: str) -> None:
    exe = resolve_endnote_exe(cfg)
    if not exe:
        raise SystemExit("未找到 EndNote 可执行文件；用 config --set endnote_exe <路径> 指定。")
    subprocess.Popen([exe, library], close_fds=True)


def ensure_target_library(cfg: dict, target: str, no_launch: bool,
                          force: bool) -> tuple:
    """校验/激活目标库。返回 (ok, info)。ok=False 时调用方应拒绝导入（除非 force）。"""
    info = {"target": target, "target_name": os.path.basename(target) if target else "",
            "open_libraries": open_library_names(), "launched": False,
            "multiple_open": False, "warnings": []}
    if not target:
        info["warnings"].append("未指定目标库：用 config --set endnote_library <路径> 或 --library。")
        return False, info
    if not os.path.isfile(target):
        info["warnings"].append(f"目标库文件不存在：{target}")
        return False, info
    name = info["target_name"]
    same_name = [p for p in discover_libraries(cfg)
                 if os.path.basename(p).lower() == name.lower()]
    if len(same_name) > 1:
        info["warnings"].append(
            f"发现 {len(same_name)} 个同名库 '{name}'，窗口标题无法区分路径；"
            f"请确认 EndNote 打开的正是目标路径，或导入时只开目标库。")
    if name in info["open_libraries"]:
        if len(info["open_libraries"]) > 1:
            info["multiple_open"] = True
            info["warnings"].append(
                "多个库同时打开，自动导入进入活动库；请确认目标库处于活动状态，"
                "或导入时只保留目标库打开。")
        return True, info
    if no_launch:
        info["warnings"].append("目标库未打开，且指定了 --no-launch；拒绝导入以防进错库。")
        return False, info
    log(f"目标库未打开，启动/激活：{target}")
    launch_endnote(cfg, target)
    info["launched"] = True
    deadline = time.time() + 25
    while time.time() < deadline:
        time.sleep(2)
        names = open_library_names()
        info["open_libraries"] = names
        if name in names:
            if len(names) > 1:
                info["multiple_open"] = True
                info["warnings"].append("多个库同时打开，请确认目标库为活动库。")
            return True, info
    info["warnings"].append("启动后 25 秒内未检测到目标库打开；拒绝导入（可 --force 覆盖）。")
    return False, info


# ----------------------------------------------------------------- helpers
def parse_manifest(out_dir: str) -> list:
    path = os.path.join(out_dir, "manifest.jsonl")
    latest = {}
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("doi"):
                latest[rec["doi"]] = rec
    return list(latest.values())


def run_scidownload(cfg: dict, input_path: str, out_dir: str, *,
                    limit: int = 0, only: str = "", si: bool = True,
                    ephemeral: bool = True, login_wait: float = 0,
                    retry_failed: int = 2) -> tuple:
    script = os.path.join(cfg["scidownload_dir"], "3.SCIDownload.py")
    if not os.path.isfile(script):
        raise SystemExit(f"找不到 SCIDownload 主程序：{script}（检查 config.scidownload_dir）")
    cmd = [sys.executable, script, input_path, "--out", out_dir,
           "--retry-failed", str(retry_failed)]
    cmd += ["--si"] if si else ["--no-si"]
    if ephemeral:
        cmd += ["--ephemeral-profile"]
    if limit:
        cmd += ["--limit", str(limit)]
    if only:
        cmd += ["--only", only]
    if login_wait > 0:
        cmd += ["--login-wait", str(login_wait)]
    os.makedirs(out_dir, exist_ok=True)
    log("调用 SCIDownload：" + " ".join(cmd))
    proc = subprocess.run(cmd, cwd=cfg["scidownload_dir"],
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    text = (proc.stdout or "") + (proc.stderr or "")
    with open(os.path.join(out_dir, "pipeline-download.log"), "w",
              encoding="utf-8") as f:
        f.write(text)
    log(text)
    return proc.returncode, text


def run_finddoi(cfg: dict, titles_path: str) -> str:
    script = os.path.join(cfg["scidownload_dir"], "2.FindDOI.py")
    out_csv = os.path.splitext(titles_path)[0] + "_DOI.csv"
    cmd = [sys.executable, script, titles_path, "--out", out_csv]
    log("标题反查 DOI：" + " ".join(cmd))
    proc = subprocess.run(cmd, cwd=cfg["scidownload_dir"],
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    log((proc.stdout or "") + (proc.stderr or ""))
    if proc.returncode != 0 or not os.path.exists(out_csv):
        raise SystemExit("FindDOI 失败，无法继续。")
    return out_csv


# ----------------------------------------------------------------- archive
def archive(cfg: dict, out_dir: str, dry_run: bool = False) -> dict:
    import_dir = cfg["endnote_import_dir"]
    si_dir = cfg["si_archive_dir"]
    pdf_src = os.path.join(out_dir, "PDFs")
    si_src = os.path.join(out_dir, "SupportingInformation")
    records = parse_manifest(out_dir)
    if not dry_run:
        os.makedirs(import_dir, exist_ok=True)
        os.makedirs(si_dir, exist_ok=True)
    copied, skipped, si_archived, guide = [], [], [], []
    for rec in records:
        doi = rec.get("doi", "")
        stem = rec.get("stem") or doi.replace("/", "_")
        if rec.get("pdf_status") == "downloaded" and rec.get("pdf"):
            src = os.path.join(pdf_src, rec["pdf"])
            dst = os.path.join(import_dir, rec["pdf"])
            if os.path.isfile(src):
                if os.path.exists(dst):
                    skipped.append(rec["pdf"])
                elif dry_run:
                    copied.append(rec["pdf"])
                else:
                    shutil.copy2(src, dst)
                    copied.append(rec["pdf"])
        si_files = rec.get("si") or []
        if si_files:
            target = os.path.join(si_dir, stem)
            if not dry_run:
                os.makedirs(target, exist_ok=True)
            local = []
            for name in si_files:
                s = os.path.join(si_src, name)
                if os.path.isfile(s):
                    if not dry_run:
                        shutil.copy2(s, os.path.join(target, name))
                    local.append(name)
                    si_archived.append(os.path.join(stem, name))
            if local:
                guide.append({"doi": doi, "main_pdf": rec.get("pdf"),
                              "si_files": ";".join(local), "si_folder": target})
    guide_path = os.path.join(out_dir, "si-attach-guide.csv")
    if guide and not dry_run:
        with open(guide_path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["doi", "main_pdf", "si_files", "si_folder"])
            w.writeheader()
            w.writerows(guide)
    return {
        "import_dir": import_dir,
        "pdfs_copied": copied,
        "pdfs_skipped_existing": skipped,
        "si_files_archived": si_archived,
        "si_attach_guide": guide_path if guide and not dry_run else None,
        "si_note": "SI 不进自动导入文件夹；按 si-attach-guide.csv 在 EndNote 对应题录上手动 Attach File。",
    }


def build_report(cfg: dict, out_dir: str, arch: dict, lib_info: dict) -> dict:
    records = parse_manifest(out_dir)
    ok = [r for r in records if r.get("pdf_status") == "downloaded"]
    bad = [r for r in records if r.get("pdf_status") != "downloaded"]
    report = {
        "run_dir": out_dir,
        "target_library": lib_info.get("target"),
        "open_libraries": lib_info.get("open_libraries", []),
        "total": len(records),
        "downloaded": len(ok),
        "failed": len(bad),
        "downloaded_dois": [r["doi"] for r in ok],
        "failed_detail": [{"doi": r.get("doi"), "status": r.get("status"),
                           "note": r.get("note", "")[:120]} for r in bad],
        "needs_manual_login": [r["doi"] for r in records
                               if r.get("status") == "needs_manual_login"],
        "no_entitlement": [r["doi"] for r in records if r.get("status") == "no_entitlement"],
        "unsupported_publisher": [r["doi"] for r in records
                                  if r.get("status") == "unsupported_publisher"],
        "archive": arch,
        "endnote_running": endnote_running(),
        "warnings": list(lib_info.get("warnings", [])),
    }
    if not report["endnote_running"]:
        report["warnings"].append("EndNote 未在运行：自动导入不会触发；打开目标库后 PDF 会自动导入。")
    if report["needs_manual_login"]:
        report["warnings"].append("部分文献停在机构登录页：手动重跑 run --login-wait 300 --persistent-profile。")
    if report["unsupported_publisher"]:
        report["warnings"].append("部分出版商暂不支持（Springer/T&F/Cambridge 等）：走手动或馆际互借。")
    return report


# ----------------------------------------------------------------- commands
def cmd_libraries(cfg: dict, as_json: bool) -> int:
    libs = discover_libraries(cfg)
    open_names = open_library_names()
    info = {"target_library": cfg.get("endnote_library"),
            "open_libraries": open_names, "discovered": libs}
    if as_json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        log(f"当前配置的目標库：{cfg.get('endnote_library') or '(未设置)'}")
        log(f"EndNote 当前打开的库：{open_names or '(无/未运行)'}")
        log(f"发现 {len(libs)} 个 .enl 库：")
        for p in libs:
            mark = "  <-- 当前打开" if os.path.basename(p) in open_names else ""
            log("  " + p + mark)
        log("\n设置目标库：python endnote_pipeline.py config --set endnote_library \"<完整路径>\"")
    return 0


def cmd_setup(cfg: dict, as_json: bool) -> int:
    for key in ("work_dir", "endnote_import_dir", "si_archive_dir"):
        os.makedirs(cfg[key], exist_ok=True)
    exe = resolve_endnote_exe(cfg)
    info = {
        "created_dirs": [cfg[k] for k in ("work_dir", "endnote_import_dir", "si_archive_dir")],
        "endnote_exe": exe,
        "endnote_running": endnote_running(),
        "open_libraries": open_library_names(),
        "target_library": cfg.get("endnote_library"),
        "scidownload_ok": os.path.isfile(os.path.join(cfg["scidownload_dir"], "3.SCIDownload.py")),
        "next_steps": [
            "1. 选定目标库：python endnote_pipeline.py libraries 查看，再 config --set endnote_library \"<路径>\"。",
            "2. 打开 EndNote，打开该目标库。",
            "3. Edit → Preferences → PDF Handling → 勾选 Enable automatic importing。",
            "4. 导入文件夹设为：" + cfg["endnote_import_dir"],
            "5. 运行：python endnote_pipeline.py run --dois dois.txt",
            "注意：自动导入是全局设置，进入活动库；多库同时打开时请确保目标库为活动库。",
        ],
    }
    if as_json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        log("已创建目录：")
        for d in info["created_dirs"]:
            log("  " + d)
        log(f"EndNote 可执行文件：{exe or '(未找到，请 config --set endnote_exe)'}；"
            f"运行中：{info['endnote_running']}；打开的库：{info['open_libraries']}")
        log(f"SCIDownload 就绪：{info['scidownload_ok']}；目标库：{info['target_library'] or '(未设置)'}")
        log("\n一次性配置：")
        for s in info["next_steps"]:
            log("  " + s)
    return 0


def cmd_config(cfg: dict, args) -> int:
    if args.set:
        key, value = args.set
        if key not in DEFAULT_CONFIG:
            log(f"未知配置项：{key}；可用：{', '.join(DEFAULT_CONFIG)}")
            return 2
        if key in LIST_KEYS:
            value = [v.strip() for v in value.replace(";", ",").split(",") if v.strip()]
        elif isinstance(DEFAULT_CONFIG[key], bool):
            value = value.lower() in ("1", "true", "yes", "on")
        elif isinstance(DEFAULT_CONFIG[key], int):
            value = int(value)
        cfg[key] = value
        save_config(cfg)
        log(f"已设置 {key} = {value}")
    if args.reset:
        save_config(dict(DEFAULT_CONFIG))
        log("已重置为默认配置。")
    log(json.dumps(cfg, ensure_ascii=False, indent=2))
    return 0


def _prepare_input(cfg: dict, args) -> str:
    if args.dois:
        if not os.path.isfile(args.dois):
            raise SystemExit(f"清单不存在：{args.dois}")
        return args.dois
    if args.titles:
        if not os.path.isfile(args.titles):
            raise SystemExit(f"标题清单不存在：{args.titles}")
        return run_finddoi(cfg, args.titles)
    raise SystemExit("需要 --dois 或 --titles 之一。")


def _resolve_target(cfg: dict, args) -> str:
    return getattr(args, "library", None) or cfg.get("endnote_library") or ""


def cmd_run(cfg: dict, args, do_archive: bool) -> int:
    input_path = _prepare_input(cfg, args)
    run_id = time.strftime("%Y%m%d-%H%M%S")
    out_dir = args.out or os.path.join(cfg["work_dir"], run_id)
    si = cfg["si"] and not args.no_si
    ephemeral = cfg["ephemeral_profile"] and not args.persistent_profile
    target = _resolve_target(cfg, args)

    if args.dry_run:
        plan = {"input": input_path, "out_dir": out_dir, "si": si,
                "ephemeral_profile": ephemeral, "limit": args.limit, "only": args.only,
                "archive": do_archive, "target_library": target,
                "import_dir": cfg["endnote_import_dir"],
                "open_libraries": open_library_names()}
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0

    rc, _ = run_scidownload(cfg, input_path, out_dir, limit=args.limit,
                            only=args.only, si=si, ephemeral=ephemeral,
                            login_wait=args.login_wait or cfg["login_wait"],
                            retry_failed=cfg["retry_failed"])

    lib_info = {"target": target, "open_libraries": open_library_names(), "warnings": []}
    arch = {}
    if do_archive:
        ok, lib_info = ensure_target_library(cfg, target, args.no_launch, args.force)
        if not ok and not args.force:
            log("⚠ 目标库校验未通过，已下载但不归档（防止进错库）：")
            for w in lib_info["warnings"]:
                log("  - " + w)
            log(f"  已下载文件保留在：{out_dir}")
            log("  处理后重试归档：python endnote_pipeline.py archive --from \"" + out_dir + "\"")
            report = build_report(cfg, out_dir, arch, lib_info)
            report["archive_skipped"] = True
            _emit_report(cfg, out_dir, report, args.json)
            return 2
        arch = archive(cfg, out_dir, dry_run=False)

    report = build_report(cfg, out_dir, arch, lib_info)
    _emit_report(cfg, out_dir, report, args.json)
    if report["failed"] == 0 and report["total"] > 0:
        return 0
    if report["downloaded"] > 0:
        return 1
    return 2


def _emit_report(cfg: dict, out_dir: str, report: dict, as_json: bool) -> None:
    report_path = os.path.join(out_dir, "pipeline-report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    report["report_path"] = report_path
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        log("\n==== 流水线结果 ====")
        log(f"目标库：{report.get('target_library') or '(未设置)'}")
        log(f"下载 {report['downloaded']}/{report['total']}；"
            f"归档 PDF {len(report.get('archive', {}).get('pdfs_copied', []))} 个")
        log(f"EndNote 导入文件夹：{cfg['endnote_import_dir']}；运行中：{report['endnote_running']}")
        for w in report["warnings"]:
            log("⚠ " + w)
        log(f"报告：{report_path}")


def cmd_archive(cfg: dict, args) -> int:
    if not os.path.isdir(args.from_dir):
        raise SystemExit(f"输出目录不存在：{args.from_dir}")
    target = _resolve_target(cfg, args)
    ok, lib_info = ensure_target_library(cfg, target, args.no_launch, args.force)
    if not ok and not args.force:
        log("⚠ 目标库校验未通过，拒绝归档（防止进错库）：")
        for w in lib_info["warnings"]:
            log("  - " + w)
        if args.json:
            print(json.dumps({"ok": False, "library": lib_info}, ensure_ascii=False, indent=2))
        return 2
    arch = archive(cfg, args.from_dir, dry_run=args.dry_run)
    report = build_report(cfg, args.from_dir, arch, lib_info)
    if args.json:
        print(json.dumps({"ok": True, "library": lib_info, "archive": arch,
                          "summary": report}, ensure_ascii=False, indent=2))
    else:
        log(f"目标库：{target}")
        log(f"复制正文 {len(arch['pdfs_copied'])} 个 → {arch['import_dir']}")
        log(f"跳过已存在 {len(arch['pdfs_skipped_existing'])} 个；SI 归档 {len(arch['si_files_archived'])} 个")
        if arch["si_attach_guide"]:
            log(f"SI 挂载指引：{arch['si_attach_guide']}")
        for w in report["warnings"]:
            log("⚠ " + w)
    return 0


# ----------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description="EndNote PDF Pipeline（指定库归档，可被 agent 调用）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_run_args(p):
        p.add_argument("--dois", help="DOI 清单：txt/csv/tsv/xlsx")
        p.add_argument("--titles", help="标题清单（先经 FindDOI 反查）")
        p.add_argument("--limit", type=int, default=0)
        p.add_argument("--only", default="")
        p.add_argument("--out", default=None)
        p.add_argument("--library", default=None, help="目标 EndNote 库 .enl 完整路径（覆盖配置）")
        p.add_argument("--no-si", action="store_true")
        p.add_argument("--persistent-profile", action="store_true")
        p.add_argument("--login-wait", type=float, default=0)
        p.add_argument("--no-launch", action="store_true", help="目标库未打开时不自动启动 EndNote")
        p.add_argument("--force", action="store_true", help="目标库校验未通过仍强制归档")
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--json", action="store_true")

    p_run = sub.add_parser("run", help="下载 + 归档到指定库")
    add_run_args(p_run)
    p_dl = sub.add_parser("download", help="只下载")
    add_run_args(p_dl)
    p_ar = sub.add_parser("archive", help="从已有输出目录归档到指定库")
    p_ar.add_argument("--from", dest="from_dir", required=True)
    p_ar.add_argument("--library", default=None)
    p_ar.add_argument("--no-launch", action="store_true")
    p_ar.add_argument("--force", action="store_true")
    p_ar.add_argument("--dry-run", action="store_true")
    p_ar.add_argument("--json", action="store_true")
    p_li = sub.add_parser("libraries", help="发现所有库 + 当前打开的库")
    p_li.add_argument("--json", action="store_true")
    p_cf = sub.add_parser("config", help="查看/修改配置")
    p_cf.add_argument("--set", nargs=2, metavar=("KEY", "VALUE"))
    p_cf.add_argument("--reset", action="store_true")
    p_su = sub.add_parser("setup", help="建目录 + EndNote 配置指引")
    p_su.add_argument("--json", action="store_true")

    args = ap.parse_args()
    cfg = load_config()
    if args.cmd == "libraries":
        return cmd_libraries(cfg, args.json)
    if args.cmd == "setup":
        return cmd_setup(cfg, args.json)
    if args.cmd == "config":
        return cmd_config(cfg, args)
    if args.cmd == "archive":
        return cmd_archive(cfg, args)
    if args.cmd == "run":
        return cmd_run(cfg, args, do_archive=True)
    if args.cmd == "download":
        return cmd_run(cfg, args, do_archive=False)
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        log("\n已中断。已下载文件不受影响，重跑会续传。")
        raise SystemExit(130)