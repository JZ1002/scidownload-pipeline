# SCIDownload 硬化版修改记录（1.6.1-hardened.1）

- **上游基线**：`J4419/SCIDownload`，分支 `main`，commit `6569ecf9784a942a9c7b82b47b080b6db9a0d1f3`（2026-10-03）
- **审计与硬化日期**：2026-12-07
- **性质**：在审计通过的 commit 上做的本地硬化副本，未向上游提交任何内容。本仓库的 `scidownload/` 目录即硬化后的完整源码。
- **完整性清单**：见仓库根目录 `SHA256SUMS.txt`（UTF-8）。校验命令：`python -c "import hashlib;print(hashlib.sha256(open('文件名','rb').read()).hexdigest())"`

## 修改清单（对应审计报告风险编号）

| # | 风险 | 修改 | 文件 |
|---|---|---|---|
| P1 | R4 浏览器侧盲 SSRF 面 | 新增 `is_safe_fetch_url()`：拒绝非 http(s)、含凭据 URL、非标准端口、localhost/`.local` 等内网主机名、回环/私网/链路本地/保留/CGNAT IP 字面量；域名解析结果含真实私网地址即拒绝。应用于通用 PDF 候选、出版商规则候选（防御纵深）、SI 直链 | 3.SCIDownload.py |
| P2 | R4 SI 链接子串正则可被伪造域绕过 | SI 链接改为解析主机名后精确匹配 `ars.els-cdn.com` / `*.onlinelibrary.wiley.com`，再过 P1 检查；ScienceDirect 正文 PDF 入口限定 `sciencedirect.com` 域内 | 3.SCIDownload.py |
| P3 | R1 固定调试端口可预测 | `--port` 默认改为 `0` = 每次运行由 OS 随机分配空闲回环端口（`cdp.pick_free_port()`）；仍可显式指定 | 3.SCIDownload.py、SCIDownload_cdp.py |
| P4 | R1 登录态持久驻留 | 新增 `--ephemeral-profile`：一次性临时 profile，退出（含 Ctrl+C）先停浏览器再删除；与 `--keep-browser`、`--profile` 互斥。**校园网 IP 授权（无需登录）场景推荐** | 3.SCIDownload.py |
| P5 | R7 xlsx zip bomb | 读取前校验：条目数 ≤5000、解压后总体积 ≤100MB；损坏 ZIP 给出友好报错 | 3.SCIDownload.py |
| P6 | R8/R2 同目录模块植入 | 完整性哈希链：主程序加载 CDP 模块前校验其 SHA256；FindDOI 执行主模块前校验；ClearCache 加载 CDP 前校验。不一致一律拒绝运行 | 三个入口文件 |
| P7 | R10 死代码含第三方 IP 查询 | 删除从未被调用的 `probe_entitlement()`（内含 ipinfo.io 访问路径） | SCIDownload_cdp.py |
| P8 | R3 激进节奏合规风险 | `--pace <3`、`--batch-rest <60`、`--batch-size >50` 时输出警告（不阻止） | 3.SCIDownload.py |

## 行为变化与兼容性

1. **默认端口不再是 9222**。旧文档/脚本里写死 `--port 9222` 的仍可用；不写则每次随机。`--port 0` 显式表示自动。
2. **fake-IP DNS 兼容（本机实测发现）**：Clash fake-IP 模式下出版商域名解析到 `198.18.0.0/15`。P1 的 DNS 检查对该段**跳过解析判定**（结构检查仍生效），避免误杀全部正常下载；若解析结果混有真实私网地址仍拒绝。普通 DNS 环境下 DNS 重绑定防护照常工作。
3. `--ephemeral-profile` 下 CARSI 登录只在本次运行内有效（`--login-wait` 仍可用），退出即失。需要保存登录态就用默认持久 profile。
4. 版本号显示为 `1.6.1-hardened.1`；`2.FindDOI.py` 功能未变（仅加哈希门）。
5. 原始 `使用说明.md` 未逐处改写，与本文件冲突处以本文件为准。

## 完整性哈希链维护

修改任一被校验文件后必须同步更新常量，否则拒绝运行（这是设计行为）：

- 改了 `SCIDownload_cdp.py` → 更新 `3.SCIDownload.py` 与 `4.ClearCache.py` 中的 `_EXPECTED_CDP_SHA256`
- 改了 `3.SCIDownload.py` → 更新 `2.FindDOI.py` 中的 `_EXPECTED_MAIN_SHA256`
- 最后重新生成 `SHA256SUMS.txt`

当前值：CDP `97dfe47f3f4a0d9d10e2c63335760806bc7f7cf997b18f69270897c29763f033`；主程序 `399b630eace8c2e0f079c20980709fe89510e07c610ea441e501ab4d40069f8e`。

## 验证记录（2026-12-07）

已执行：

- `py_compile` 全部 5 个 Python 文件：通过（仅编译，未执行项目逻辑）
- 隔离函数测试 31 项全部通过（测试脚本留存于维护者本地，未随仓库分发）：URL 守卫 15 拒绝 + 4 放行 + fake-IP/mocked DNS 3 项、文件名/路径逃逸 2 项、xlsx 守卫 2 项、随机端口 1 项、死代码移除 1 项、哈希门 2 项
- CLI 检查：`--help` 正常；`--ephemeral-profile --keep-browser` 正确报错退出；`4.ClearCache.py --dry-run` 正常（哈希门通过，未做删除）

**未执行**：完整下载流程（未启动浏览器、未产生出版商流量）。首次真实使用请按原说明 `--limit 3 --si` 试跑。

## 残余风险（修改无法消除的部分）

- **R1 固有面**：运行期间回环 CDP 端口对本机进程开放（Chrome 机制，无认证）；随机端口只是降低可预测性。持久 profile 的 Cookie 仍受本机同用户进程威胁 → 专机专用、用完清理。
- **R3 合规**：批量下载与机构订阅协议的关系不变，靠节奏与分批控制，需自行核对图书馆条款。
- **R5 数据外发**：FindDOI 仍会把标题发给 OpenAlex/Crossref（功能本身）；涉密选题不用它。
- **R6 维护**：上游停更风险转由你自己承担；本副本已固定，更新需重新审计 diff。
- **DNS TOCTOU**：URL 检查与浏览器实际解析之间存在时间窗；fake-IP 环境下解析判定被跳过，真实路由由 Clash 规则决定（出版商域名务必直连）。