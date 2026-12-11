# scidownload-pipeline

[中文](#简介) · 一键「批量查找/下载文献 PDF + 补充材料(SI) → 归档到 EndNote 指定库」的本地流水线。
可独立用命令行，也可被任何 AI agent（Qoder / Claude Code / Codex 等）通过 shell 调用。

> **English**: A Windows-local pipeline that batch-downloads papers (main text + supplementary
> materials) you already have institutional access to, and archives the PDFs into a chosen
> EndNote library via EndNote's native auto-import folder. Pure Python stdlib; CLI contract
> (`--json`, stable exit codes) designed for AI-agent invocation. See [Agent 调用](#agent-调用与提示词).

## 简介

```
DOI 清单 (txt/csv/xlsx) 或 标题清单
        │
        ▼
SCIDownload（硬化版，驱动真实 Chrome/Edge，用你已有的机构权限下载正文 + SI）
        │  PDFs/ 与 SupportingInformation/
        ▼
endnote_pipeline（归档器）
        ├─ 正文 → endnote-import/（EndNote 原生自动导入 → 自动建题录、抓元数据、挂附件）
        ├─ SI   → si-archive/<doi>/（单独归档，生成挂载指引 CSV，手动挂到对应题录）
        └─ pipeline-report.json（JSON 报告，agent 可解析）
```

- **合法边界**：只自动完成你已有权进行的下载，不提供订阅、不绕过付费墙（见 [SECURITY.md](scidownload/SECURITY.md)）。
- **底层引擎**：[J4419/SCIDownload](https://github.com/J4419/SCIDownload)（MIT）的**安全硬化版**，
  修改清单见 [scidownload/PATCHES.md](scidownload/PATCHES.md)。

## 环境要求

| 项目 | 要求 |
|---|---|
| 系统 | Windows 10/11（Mac/Linux 理论可用，未验证） |
| Python | ≥ 3.10，纯标准库，无需 pip install |
| 浏览器 | Chrome / Edge / Chromium 任一 |
| EndNote | EndNote 20/21（用其原生 PDF 自动导入归档；不用 EndNote 则只下载不归档） |
| 网络 | 校园网/机构 VPN/远程访问，使出版商域名走机构出口 IP。**出版商域名不要走第三方代理**（IP 授权认出口） |

## 快速开始

```bat
:: 1. 环境自检（Python/浏览器/EndNote/文件完整性）
python install_check.py

:: 2. 发现 EndNote 库，选定目标库
python endnote_pipeline\endnote_pipeline.py libraries
python endnote_pipeline\endnote_pipeline.py config --set endnote_library "E:\文献库\MyLibrary.enl"

:: 3. EndNote 一次性设置（图形界面，只做一次）
::    打开目标库 → Edit → Preferences → PDF Handling →
::    勾选 Enable automatic importing → 文件夹设为 endnote_pipeline\endnote-import\

:: 4. 试跑 3 篇
python endnote_pipeline\endnote_pipeline.py run --dois dois.txt --limit 3

:: 5. 全量
python endnote_pipeline\endnote_pipeline.py run --dois dois.txt
```

DOI 清单格式：`txt` 每行一个 DOI；或 `csv/tsv/xlsx` 带 `DOI` 表头。
只有标题时用 `run --titles 清单.xlsx`（走 OpenAlex/Crossref 反查，带相似度门槛防下错）。

## 多库机制（重要）

EndNote **没有按库导入的 API**，其 PDF 自动导入是应用级全局设置，PDF 进入「当前活动/打开的库」。
本流水线的做法：

1. 指定目标库（`config --set endnote_library` 或每次 `--library`）；
2. 归档前解析 EndNote 窗口标题，校验目标库是否已打开；
3. 未打开则用 `EndNote.exe "<目标库.enl>"` 启动/激活；
4. 仍不匹配 → **拒绝导入**（除非 `--force`），已下载文件保留，可稍后 `archive` 重试。

已知限制：窗口标题只含文件名不含路径——若多个目录存在**同名库**，插件无法区分，会告警；
批量导入时请**只打开目标库**。换目标库不需要改导入文件夹，只需保证目标库是活动库。

## 命令一览

| 命令 | 作用 |
|---|---|
| `run --dois/--titles` | 下载 + 归档（全流程） |
| `download` | 只下载 |
| `archive --from <输出目录>` | 把已有下载结果归档到指定库 |
| `libraries` | 发现所有 .enl 库 + 显示 EndNote 当前打开的库 |
| `config --set/--reset` | 配置（目标库、搜索根、EndNote 路径等） |
| `setup` | 建目录 + 一次性配置指引 |

常用开关：`--limit N`、`--only "doi1,doi2"`、`--no-si`、`--library <路径>`、
`--login-wait 300 --persistent-profile`（机构登录态失效时手动首登）、
`--no-launch`、`--force`、`--dry-run`、`--json`。

退出码：`0` 全部成功 / `1` 部分成功 / `2` 配置、输入或库校验错误。

## Agent 调用与提示词

CLI 专为 agent 设计：稳定子命令、`--json` 机器可读输出、明确退出码、默认非交互（不卡登录）。
JSON 报告字段：`downloaded_dois`、`failed_detail`、`needs_manual_login`、`no_entitlement`、
`unsupported_publisher`、`archive.pdfs_copied`、`target_library`、`open_libraries`、`warnings`、`report_path`。

**提示词 A：首次配置**（粘贴给任意带 shell 工具的 agent）

```text
请帮我在这台电脑上配置 scidownload-pipeline 文献下载流水线：
1. 进入本仓库目录，运行 `python install_check.py`，按输出处理缺失项；
2. 运行 `python endnote_pipeline/endnote_pipeline.py libraries`，把发现的所有 .enl 库列出给我选；
3. 我确认目标库后执行 config --set endnote_library "<完整路径>"；
   如果存在多个同名库，必须提醒我窗口标题无法区分路径的歧义风险；
4. 引导我完成 EndNote 一次性设置：打开目标库 → Edit → Preferences → PDF Handling →
   Enable automatic importing，导入文件夹设为 endnote_pipeline/endnote-import；
5. 约束：不要修改下载节奏参数，不要使用 --force，不要绕过任何拒绝性检查。
```

**提示词 B：批量下载并归档**（粘贴给任意带 shell 工具的 agent）

```text
请用 scidownload-pipeline 帮我批量下载文献并归档到 EndNote：
1. 使用我提供的清单 <路径>。每行一个 DOI；如果只有标题，先运行 run --titles 让程序反查 DOI，
   「待确认」行必须让我人工核对后才纳入下载；
2. 先试跑：python endnote_pipeline/endnote_pipeline.py run --dois <清单> --limit 3 --json，
   解析 JSON：全部 downloaded → 去掉 --limit 全量跑；
   出现 no_entitlement 或 needs_manual_login → 提示我在弹出的浏览器窗口完成机构登录，
   然后用 --login-wait 300 --persistent-profile 重跑；
3. 全量完成后解析 pipeline-report.json 并汇报：成功/失败清单、unsupported_publisher（重试无用，
   建议手动或馆际互借）、archive.pdfs_copied 数量、EndNote 是否运行、warnings；
4. 如果有 SI 文件，按 si-attach-guide.csv 指导我把 SI 手动 Attach 到 EndNote 对应题录；
5. 硬性约束：保持默认节奏参数；目标库校验失败绝不能用 --force 绕过；
   不要把 si-archive 里的文件放进自动导入文件夹；单批不超过 100 篇，更多分天跑。
```

## 安全设计（硬化版要点）

详见 [scidownload/PATCHES.md](scidownload/PATCHES.md)：URL 公网守卫（含 fake-IP DNS 兼容）、
SI 链接出版商域精确匹配、随机回环 CDP 端口、`--ephemeral-profile`（登录态零驻留）、
xlsx zip-bomb 防护、模块 SHA256 完整性链、仓库级 `SHA256SUMS.txt`。

`config.json`、`runs/`、`endnote-import/`、`si-archive/`、浏览器 profile 均已 gitignore，
不会把你的库路径或下载记录提交到仓库。

## 合规边界

工具只自动化你**已有权限**的下载。出版商订阅协议普遍限制系统性批量下载，
请保持默认节奏、大批量分天、核对所在机构图书馆条款。代码 MIT 许可
**不**授予所下载文献内容的使用权利。

## 致谢与许可

- 底层引擎：[J4419/SCIDownload](https://github.com/J4419/SCIDownload)（MIT License，
  见 [scidownload/LICENSE](scidownload/LICENSE)），本仓库在其 commit `6569ecf` 基础上做安全硬化并附加归档流水线。
- 本仓库整体按 MIT 发布（见 [LICENSE](LICENSE)）。
