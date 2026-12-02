# 本地私人全文补下载（人工验证阶段）

本流程不接入 `.github/workflows/daily.yml`，不调用微信模块，不更新 `seen_papers.json`。先验证真实下载，再决定每日自动化方案。

## 已验证的安装

- 独立环境：项目根目录 `.venv-harvester/`，Python 3.12.16。
- `auto-paper-download` 0.4.0，上游提交 `4bcb9b505157a6342847631795056c8d7067a432`。
- `paper-download` skill 已安装到 Codex skills；其 SKILL.md 与该提交的原始 Git 文件 SHA256 一致：`b1c1f922347b6c7139baa563717a75e2f0bc83396adb284ce02f857541da9d62`。
- 独立 Node 依赖：`work/dependencies/harvester-browser/` 内的 `@playwright/cli` 0.1.25。已验证 Windows 子进程可以运行该 `.cmd`；尚不等于 Chrome 机构访问成功。

重新安装 Python 依赖：

```powershell
$env:UV_PYTHON_INSTALL_DIR = Join-Path (Get-Location) 'work/dependencies/python'
uv venv --python 3.12 .venv-harvester
uv pip install --python .venv-harvester/Scripts/python.exe -r requirements-harvester.txt
npm.cmd install --prefix work/dependencies/harvester-browser --save-exact @playwright/cli@0.1.25
```

技能安装使用 Codex 的 skill-installer，指定上游 `.claude/skills/paper-download` 和以上固定提交；已经安装时不要重复覆盖。

## 私人目录及配置

固定目录为项目根目录下的 `private-library/`，整个目录受 Git 忽略保护：

```text
private-library/
  papers/<DOI slug>/<SHA256>.pdf      # 校验后的永久全文，内容寻址
  imports/                           # CLI / 手动下载的原件，保留不删除
  receipts/                          # 原运行日志关联、来源 API 响应、下载与校验回执
  tool-config/.env                    # 邮箱、可选 API 授权和扩展令牌；仅本地
  tool-config/ledger.sqlite           # 限速、成功数量、站点冷却状态
  preview/                           # 从上述 PDF 提取的原图、证据和本地预览
  artifact-cache/                    # 只读检查公开代码仓库的缓存
```

在 `private-library/tool-config/.env` 设置 `OPENALEX_MAILTO`、`UNPAYWALL_EMAIL`、`CROSSREF_MAILTO`，使用本人提供的联系邮箱。浏览器 CLI 路径设为本项目 `work/dependencies/harvester-browser/node_modules/.bin/playwright-cli.cmd` 的绝对路径。

```powershell
./scripts/paper_download.ps1 doctor
./scripts/paper_download.ps1 ui
```

UI 只监听 `127.0.0.1`，带随机访问令牌；不要对外转发其端口或 URL。出版社 API Key 和 Chrome 扩展令牌只在该本地 UI 填写，不粘贴聊天，不进仓库。

`doctor` 的 3b 行只检查 Python Playwright 包，不能证明独立 Chromium 可启动、已登录或有订阅。复用现有 Chrome 使用第 3 项扩展路径，不需要复制 Chrome profile 或导出 Cookie。

## 恢复指定运行中的失败名单

读取实际失败日志，同时从同一运行的源码提交读取 `data/backfill_catalog.json`。标题和 DOI 必须唯一匹配；旧日志缺少细节时如实标为“仅 PDF=unavailable”，不猜测订阅权限。

```powershell
gh run view 46917106888 --log > work/harvester-source-run-46917106888.log
.venv-harvester/Scripts/python.exe scripts/retry_fulltext_sources.py `
  --restore-log work/harvester-source-run-46917106888.log `
  --source-commit ffc29772f349093d58b1f5aceb4b91f45ea8632d `
  --source-run 46917106888
```

已有不同的 cohort 回执时，脚本拒绝覆盖，先人工核对最新运行。运行 ID 仅说明本次恢复批次；不要将其当作未来永远最新的运行。

## 获取顺序

1. 现有 ePrint、arXiv、已知公开 PDF 路径继续保留。
2. 对恢复出的 DOI 运行已安装 CLI，依次查询 OpenAlex、Unpaywall、Crossref：

```powershell
.venv-harvester/Scripts/python.exe scripts/retry_fulltext_sources.py --all --direct-network
```

`--direct-network` 仅在本机的 HTTP 代理妨碍公开 API 请求时使用。脚本保存原始 CLI JSON、HTTP 状态和各来源元数据，不记录请求 Cookie/Authorization。重复运行默认复用回执；需要新一次尝试时显式 `--retry`，仍遵守原 ledger 的限额和冷却。

3. 上游支持 Elsevier/Wiley/Springer 的授权接口；未配置就跳过。此次 9 篇来自 IEEE/ACM，不能以“配置任意出版社 Key”替代它们的订阅权限。
4. API 没有 PDF 直链时，可核查同一篇论文的作者主页、大学机构库或公开预印本，不能随意换成同名或引用它的论文。用 `recover_fulltexts.py --public-url` 下载时也复用同一 ledger。
5. 最后在用户已登录的 Chrome 测试机构访问。按上游 skill 要求，用户手动安装 Playwright Extension、在本地 UI 配置令牌；`doctor` 第 3 项 OK 才表示配置齐备，实际成功仍以 PDF 校验为准。先测试 1 篇，成功后再逐篇执行。登录、验证码由用户完成。

上一次电脑控制被自动安全检查拒绝，原因是无法可靠确认当前 Chrome URL。不能通过其他自动化通道绕过这个拒绝。本地 UI 可由用户亲自操作完成首篇测试；代理控制恢复后再验证自动机构路径。

不使用 `--no-ledger`、不提高默认限额、不清空 ledger。验证码/站点封锁尊重 24 小时冷却，HTTP 429 尊重工具退避。不能把冷却、缺少订阅、登录失效和未找到公开版本混为一谈。

## PDF 验证与导入

CLI 的“下载成功”只是线索，不能直接入库。验证包含 PDF 文件头、全页可解析、首页正文之前的标题和作者、显式 DOI 冲突检查、页数、原始元数据及 SHA256。预印本未印后来的 DOI 时记录“标题和作者匹配、DOI 来自目标目录映射”，不伪造 DOI 匹配。

例：HQC 的大学机构库作者接受稿（已实际验证 14 页）：

```powershell
$env:PAPER_SIGNAL_DIRECT_NETWORK = '1'
.venv-harvester/Scripts/python.exe scripts/recover_fulltexts.py `
  --doi 10.1109/tc.2025.3558044 `
  --public-url https://re.public.polimi.it/retrieve/595ec190-f60b-440a-8319-96e6000b5d30/main.pdf `
  --version accepted_manuscript `
  --version-evidence 'https://re.public.polimi.it/handle/11311/1288768 labels main.pdf as Post-Print / AAM' `
  --enrich
```

手动从机构浏览器下载到 `private-library/imports/` 后：

```powershell
.venv-harvester/Scripts/python.exe scripts/recover_fulltexts.py `
  --doi TARGET_DOI --import-pdf private-library/imports/article.pdf `
  --source-url ACTUAL_SOURCE_URL --downloaded-at 'ACTUAL_ISO_8601_TIME_WITH_TIMEZONE' `
  --version version_of_record --version-evidence '实际页面/出版页的版本证据' --enrich
```

不能确认版本时用 `--version unknown` 并解释依据，不能只按下载域名猜测。下载时间必须为实际时间，导入验证时间另记。原件保留；校验后的 PDF 保存到固定内容哈希路径。

`--enrich` 复用现有 `extract_figures`、`extract_evidence` 和公开代码链接检查。图像来自真实 PDF，页码、版本和哈希与该文件绑定；不执行论文附带代码。没有发现代码链接写“未发现”，不等于证明作者未开源。

目前仅生成私人证据卡草稿，尚未纳入正式日报。正式星级和指标解读必须经过现有审稿校验；不能用 Mock 分数冒充正式评级。`rank_papers.py` 与 `build_site.py` 已增加检查：含 `visibility: private` 或位于私人目录的数据只能输出到私人目录。机构全文与其私人卡片不得进入公开 GitHub / Pages。

## 本次验证状态（2026-12-03，北京时间）

- 9/9 个 DOI 已实际运行三个公开 API 查找流程，CLI 没有直接恢复 PDF。
- 补查公开作者库/预印本后，真实验证成功 2/9：HQC AAM 14 页；Local-Masked NTT 预印本镜像 24 页。
- 两篇共提取 6 张实际图，保存实验段落与 PDF 身份回执；正式日报未改、seen 未改。
- 其余 7 篇待机构访问/作者公开版本补充；不能声称学校没有订阅。
- Chrome 机构下载未验证。自动 UI 访问受限，本地页面保留供用户手动完成首篇测试。
- 33 项测试通过，包含登录 HTML 拒绝、引用中误匹配拒绝、DOI 冲突拒绝、私人内容公开构建拦截，以及原有流水线回归。
- 详细逐篇表与真实原图预览保存在被忽略的 `outputs/fulltext-recovery-2026-12-03.html`。

后续若机构访问只能在本机进行，应设计“本地私人全文库 + 明确许可的派生数据”与 Actions 配合；不要将学校 Cookie、扩展令牌或订阅 PDF 当作 GitHub Actions 上传物。
