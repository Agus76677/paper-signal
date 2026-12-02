# 全文下载与私人卡片

Paper Signal 从同一份经过身份校验的 PDF 裁图、提取实验段落和页码。公开日报每天北京时间 07:50 由 GitHub Actions 触发。本机的 Windows 任务使用已登录的 Chrome 补取机构订阅资源，并把符合原有筛选条件的论文编入私人期数。调试阶段微信总开关保持关闭。

## 下载顺序

1. 试论文自带的 arXiv、IACR ePrint、公开 PDF 链接和备选链接。遇到预印本站点不可用时，按编号与标题核对已配置的公开镜像。
2. 有 DOI 时使用同一套 `auto-paper-download` 的 OpenAlex、Unpaywall、Crossref 客户端。已登记的作者稿、返回的其他开放位置和 Semantic Scholar 的精确 DOI 记录也可提供原件。每一份文件都要经过身份验证。
3. Actions 跑完公开评级后生成 `paper-signal-fulltext` 清单，保存 14 天。清单只有公开书目信息、评审和来源，GitHub 托管机只使用公开网络。网页可照常托管在 GitHub Pages 或 Cloudflare Pages。
4. 本机拉取清单，先复用已验证的私人文献，再尝试对应出版社授权接口，最后在用户同意后使用 Chrome 扩展。API 授权限于上游支持的出版社。本机任务共享同一份 SQLite 限速账本。机构首篇通过校验，才会继续其他 DOI。
5. 私人卡片用同一套图表提取、实验证据校验和 Top 10 筛选。云端只读到公开输入。仅有公开摘要可评级时，本地卡片标明评级依据，并单独从当前 PDF 核对实验数值、生成读图指引。缺少合格评审的文件仍会留在文献库。

## 安装与本地设置

- 使用 Python 3.12，固定上游提交 `4bcb9b505157a6342847631795056c8d7067a432`，命令行版本 `0.4.0`。Windows 下载扩展使用 `@playwright/cli@0.1.25`。Actions 安装无浏览器的 `requirements-fulltext.txt`。[下载器源码与许可](https://github.com/jxtse/auto-paper-harvester/tree/4bcb9b505157a6342847631795056c8d7067a432)
- Codex 技能安装来源为同一提交的 `.claude/skills/paper-download`。学术来源联系邮箱已配置在本机私有设置及 GitHub Actions Secret `OPENALEX_MAILTO`。[技能说明](https://github.com/jxtse/auto-paper-harvester/blob/4bcb9b505157a6342847631795056c8d7067a432/.claude/skills/paper-download/SKILL.md)
- 下列命令用于在新电脑上安装。先安装 Git、GitHub CLI、uv、Node.js，使用当前 Windows 用户登录 GitHub CLI。已有虚拟环境可直接执行安装依赖的命令。

```powershell
uv venv --python 3.12 .venv-harvester
uv pip install --python .venv-harvester/Scripts/python.exe -r requirements-harvester.txt
npm.cmd install --prefix work/dependencies/harvester-browser --save-exact @playwright/cli@0.1.25
./scripts/paper_download.ps1 ui
```

在本机 UI 设置三个开放服务的本人联系邮箱。安装官方 Playwright Extension，在平常登录图书馆的 Chrome 配置文件中完成一次机构登录，将扩展令牌保存到本机 UI。若 npm CLI 没进入 PATH，在 `private-library/tool-config/.env` 设置 `PLAYWRIGHT_CLI` 为本项目 `work/dependencies/harvester-browser/node_modules/.bin/playwright-cli.cmd` 的绝对路径，并可设置 `PLAYWRIGHT_MCP_PROFILE_DIR_NAME=Default` 指定配置文件。扩展令牌的格式检查可以修正重复粘贴的变量名。[微软 Playwright CLI](https://github.com/microsoft/playwright-cli)

```powershell
.venv-harvester/Scripts/python.exe scripts/configure_harvester.py
./scripts/paper_download.ps1 doctor
./scripts/local_library.ps1 -Action InstallTask
./scripts/local_library.ps1 -Action Sync
```

`InstallTask` 在当前用户下注册 **Paper Signal - Private Library**。它在用户登录时和每 30 分钟运行。学校首次授权、会话到期后的登录及验证码由本人在官方页面完成。订阅 PDF 和扩展只存在于本机。关闭电脑期间 Actions 仍可发公开期数，回到这台电脑后任务补取保留期内的清单。新仓库使用 `-Repository owner/name` 指定来源。

### 运行和费用

GitHub Actions 与 Windows 任务运行 Python 代码。下载、去重、PDF 校验、裁图、排版和微信发送都由程序完成。Gemini API 仅处理公开材料的评级和中文解读。当前仓库的首选模型是 `gemini-3.5-flash-lite`，备选模型来自 `config.yaml`。定时运行独立于 Codex 聊天。

Google 为该模型提供免费层，实际计费和限额取决于 API Key 所属的 Google Cloud 项目。在 AI Studio 的项目用量页可以查看当前层级。使用免费项目时，超出配额可能使部分评审延后。[Gemini 官方定价](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite) · [Gemini 官方限额说明](https://ai.google.dev/gemini-api/docs/rate-limits)

## 阅读和追踪

- 打开 [本机私人卡片流](http://127.0.0.1:8771/)。首个本机期数生成之前，首页展示仓库已有的公开期数。看历史验证使用 [私人回放](http://127.0.0.1:8771/replay/)，查看本机原始批次表使用 [逐篇校验记录](http://127.0.0.1:8771/recovery/)。
- `private-library/papers/<论文标识>/<SHA256>.pdf` 是永久原件，`imports/` 保存下载输入。各版本回执存在 `receipts/`，包括实际获取路径、时间、版本依据、页数、校验作者和 DOI。未能确定的版本标为待确认。
- `private-library/daily/status.json` 和 `replay/status.json` 保存获取与入选状态，`daily/last-sync.log` 保存最近一次本机同步结果。整个私人文献库受 Git 忽略规则保护。阅读服务只监听 `127.0.0.1`，提供卡片及按 SHA256 映射的原件。
- 每站点冷却与每日配额由 `tool-config/ledger.sqlite` 执行。网络中断、无公开副本、扩展未连通、机构登录和出版商返回的拒绝分别记录。获得新授权后可用 `--retry-pilot` 复测首篇，仍服从该账本。
- 可以在 `config.yaml` 的 `fulltext.public_copies` 添加核实过的开放副本，填写 DOI、PDF URL、版本、来源记录和 SHA256。文件版本变化会触发重新核验。`doi_budget_seconds` 限制公开 DOI 补查使用的时间，延后的候选保留在本期清单。

## 用原始运行记录回放

在 **Actions → Daily Paper Signal → Run workflow** 填写 `replay_run`，例如 `46917106888`。程序从指定运行日志恢复失败 DOI，再从该次提交的候选目录核对标题和作者，只验证那一批。回放产物名为 `paper-signal-replay`，不会发微信、修改正式归档或部署 Pages。

```powershell
gh run download RUN_ID -n paper-signal-replay -D work/replay-queue
.venv-harvester/Scripts/python.exe -m scripts.library_worker --manifest work/replay-queue/fulltext-queue.json --replay --institution --tdm
./scripts/local_library.ps1 -Action Serve
```

`RUN_ID` 指刚完成的回放运行。本机任务后续会重试这批尚未取得的文件。校验字段和状态以本机最新回执为准。

```powershell
.venv-harvester/Scripts/python.exe -m unittest discover -s tests -q
.venv-harvester/Scripts/python.exe -m scripts.report_fulltext_recovery
```

接口配置可用、扩展连接成功、取得 PDF、版本身份验证和卡片入选分别留有记录。恢复原始 9 篇的表格保存在本机忽略目录 `outputs/`，私人原图预览保存在 `private-library/preview/`。
