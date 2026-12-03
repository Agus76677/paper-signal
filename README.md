# Paper Signal：每日顶刊与预印本论文卡片流

面向 **抗量子密码（PQC）硬件加速**、**FHE / 隐私计算**与**密态大模型推理**的自动化早报。每天北京时间 07:50 从真实学术源取回严格时间窗内的新论文，持久去重，经 LLM 克制地评为 0—3 星，只保留 Top 10，生成手机竖屏静态卡片流并通过已配置的微信渠道推送。

在线入口：[每日论文卡片流](https://agus76677.github.io/paper-signal/) · [Actions 运行记录](https://github.com/Agus76677/paper-signal/actions)

第三版：**近两年顶刊顶会硬件补读、多张真实原图及逐图解读、实验结果、开源与复现说明、完整卡片收藏**。主线为 PQC；FHE 最多两篇且占比不超过 35%，理论/纯软件系统最多一篇。逐卡 ⭐ 评级与可关闭的分级音效保留。

2026-12-02 上线适配：该账号对旧 `gemini-2.5-flash` / `gemini-2.0-flash` 调用返回 404，现使用已经实测返回 200 的 `gemini-3.5-flash-lite`（[官方价格与免费层](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.5-flash-lite)）。旧模型仍保留为可配置兼容项。

> 当前为调试模式：微信发送总开关 `NOTIFICATIONS_ENABLED=false`，即使配置了 PushPlus Token 也不会发送；调试生成不消耗 seen 账本。结束调试后再明确打开总开关。
>
> 新论文不足时，从过去两个自然年内、未读过的顶刊顶会硬件论文补齐至 10 篇。卡片醒目标注“近期新作”或“近两年补读”，保留真实发表日期。若两个池都没有足够合格论文，则如实显示可用数量，不捏造论文、不突破两年边界。

## 系统一览

```text
.
├─ .github/workflows/daily.yml   # 07:50 抓取、评级、部署、推送
├─ .github/workflows/private-library.yml # 云端补读并同步私有卡片库
├─ .github/workflows/deploy-private-reader.yml # 部署口令保护的私人阅读 Worker
├─ config.yaml                   # 关键词、来源、顶刊、模型与时间窗
├─ data/
│  ├─ seen_papers.json           # 永久去重账本
│  ├─ candidate_cache.json       # 窗口内已验证元数据，抵御 RSS 列表轮换
│  ├─ backfill_catalog.json      # 近两年顶刊顶会补读候选，仍执行永久去重
│  ├─ latest.json                # 最新一期
│  ├─ assets/papers/             # 最终入选论文的原图节选（带出处）
│  └─ archive/YYYY-MM-DD.json    # 历史日报
├─ scripts/
│  ├─ fetch_papers.py            # IACR/arXiv/TCHES/OpenAlex 抓取与初筛
│  ├─ enrich_papers.py           # 公开 PDF → 原图节选 + 带页码的实验依据
│  ├─ backfill_papers.py         # 两年补读池，优先具体 FPGA/ASIC 架构
│  ├─ inspect_artifacts.py       # 原文仓库链接 + README/许可证核查，不执行代码
│  ├─ rank_papers.py             # Gemini / OpenAI-compatible 严格评级
│  ├─ build_site.py              # web/ + data/ → docs/
│  ├─ notify_wechat.py           # PushPlus/WxPusher/Server酱
│  └─ dry_run.py                 # 不联网、不花钱、不写 seen 的完整预览
├─ web/                          # 原生 HTML/CSS/JS 站点源文件
├─ docs/                         # GitHub Pages / Cloudflare Pages 发布目录
└─ tests/fixtures/               # 离线测试论文
```

公开日报完成后，云端私人任务可在 GitHub Actions runner 上补取开放全文、已授权 TDM 全文和学校订阅全文，并把私人卡片与 PDF 放在私有 Cloudflare R2。私人阅读 Worker 使用独立口令保护卡片、原图和 PDF。完成一次性 Cloudflare、GitHub Secrets 与私有文献库迁移后，日常过程不依赖 Windows 电脑。学校认证遇到验证码、MFA 或未知登录域名时会安全停止；配置和首次迁移步骤见 [全文下载与私人卡片](FULLTEXT_RECOVERY.md)。

数据链路：

```text
真实学术源 → 新作 72h/14d + 顶刊顶会两年补读 → 关键词过滤 / 永久去重
          → 多张原图、实验、开源依据 → LLM 0—3 星评级 → 硬件优先 / PQC 配额 / Top 10
          → JSON 与图片归档 → 静态卡片页 → 微信
```

## 五分钟部署

### 1. 建仓库

把本项目推到一个 GitHub 仓库，默认分支建议为 `main`。本项目不会自动创建远程仓库，也不会在没有授权时上传源码。

如果 GitHub Actions 无法推送自动生成的数据，到仓库 **Settings → Actions → General → Workflow permissions**，确认工作流允许写入仓库内容。工作流自身已经声明 `contents: write`。

### 2. 配置大模型

只需选择一种后端。

#### 方案 A：Gemini 免费层（推荐）

1. 打开 [Google AI Studio API keys](https://aistudio.google.com/apikey)，登录后创建或复制 API Key。Google 的[官方快速开始](https://ai.google.dev/gemini-api/docs/get-started)说明，新用户会自动获得项目与 Key；实际免费额度以[官方价格页](https://ai.google.dev/gemini-api/docs/pricing)为准。
2. 进入 GitHub 仓库 **Settings → Secrets and variables → Actions → Secrets → New repository secret**。
3. 新建 Secret：

   | Name | Value |
   |---|---|
   | `GEMINI_API_KEY` | 刚复制的 Key |

4. 可选：在同页面的 **Variables** 标签新建 `GEMINI_MODEL=gemini-3.5-flash-lite`。不填时按 `config.yaml` 的 `ranking.gemini_models` 顺序尝试。支持旧 2.5/2.0 模型，但 Google 对新账号可能返回 404。

#### 方案 B：DeepSeek 或其他 OpenAI-compatible API

DeepSeek 当前官方 OpenAI 格式入口与模型名见其[快速开始](https://api-docs.deepseek.com/quick_start/pricing%EF%BF%BCDeepSeek)。配置：

**Secrets**

| Name | Value |
|---|---|
| `DEEPSEEK_API_KEY` | DeepSeek API Key |

**Variables**

| Name | Value |
|---|---|
| `LLM_PROVIDER` | `openai` |
| `OPENAI_BASE_URL` | `https://api.deepseek.com` |
| `OPENAI_MODEL` | `deepseek-flash` |

对其他兼容服务，Secret 使用 `OPENAI_API_KEY`，Variables 填对应的 `OPENAI_BASE_URL` 与 `OPENAI_MODEL`。`OPENAI_BASE_URL` 可以是 API 根地址，也可以直接是完整的 `/chat/completions` 地址。若兼容端不支持 `response_format`，脚本会在 HTTP 400 时移除该参数重试，并仍对返回 JSON 做严格本地校验。

> API Key 只进入 GitHub Secrets 与服务端 Actions 环境，不会写入 `docs/`、浏览器 JavaScript、日志或 Git 历史。

### 3. 配置 OpenAlex 礼貌池

在 **Actions → Secrets** 新建（也兼容同名 Variable）：

| Name | Value |
|---|---|
| `OPENALEX_MAILTO` | 你的真实联系邮箱 |

脚本会把它作为 `mailto` 参数发送。若你的 OpenAlex 账户需要 API Key，再添加可选 Secret `OPENALEX_API_KEY`。OpenAlex 的日期过滤、OR 语法和字段选择来自其官方的[过滤](https://help.openalex.org/api/filtering/)、[搜索](https://help.openalex.org/api/searching/)与[字段选择](https://help.openalex.org/api/selecting-fields/)文档。

### 4. 绑定微信推送

可只配一个，也可三种同时配置。默认保持调试静默；确认调试结束后，在 **Actions → Variables** 将 `NOTIFICATIONS_ENABLED` 设为 `true`，脚本才向每个已完整配置的渠道发送一份。没有推送 Secret 时只部署页面。

#### PushPlus（最省事）

1. 打开 [PushPlus](https://www.pushplus.plus/)，微信扫码登录。
2. 在个人中心复制 Token。
3. 新建 GitHub Secret：`PUSHPLUS_TOKEN=你的Token`。

接口使用官方文档所列的 `POST https://www.pushplus.plus/send` 和 Markdown 模板，详见 [PushPlus 消息接口](https://www.pushplus.plus/doc/guide/api.html)。

#### WxPusher

1. 打开 [WxPusher 管理后台](https://wxpusher.zjiecode.com/admin/)，创建应用并复制 `appToken`。
2. 关注应用后，在 WxPusher 的“我的 UID”处取得 `UID_xxx`。
3. 新建两个 GitHub Secrets：

   | Name | Value |
   |---|---|
   | `WXPUSHER_APP_TOKEN` | `AT_xxx` |
   | `WXPUSHER_UID` | `UID_xxx`；多个 UID 用英文逗号分隔 |

请求体遵循 [WxPusher 官方发送文档](https://wxpusher.zjiecode.com/docs/api-reference.html)：`contentType=3`（Markdown）、`uids` 数组和直达 URL。

#### Server酱·Turbo

1. 打开 [Server酱·Turbo](https://sct.ftqq.com/)，微信扫码登录。
2. 复制以 `SCT` 开头的 SendKey。
3. 新建 Secret：`SERVERCHAN_KEY=你的SendKey`。

脚本调用 `POST https://sctapi.ftqq.com/{key}.send`。免费额度与 SendKey 获取方式见[官方说明](https://sct.ftqq.com/docs/getting-started/sendkey/)。

### 5. 开启 GitHub Pages

1. 进入仓库 **Settings → Pages**。
2. 在 **Build and deployment → Source** 选择 **GitHub Actions**。
3. 到 **Actions → Daily Paper Signal → Run workflow** 手动跑一次。
4. 成功后 Pages 地址通常为 `https://你的用户名.github.io/仓库名/`。
5. 在 **Actions → Variables** 新建 `SITE_URL`，填上完整地址。若不填，Actions 会根据 `GITHUB_REPOSITORY` 自动推导该标准地址。

工作流会部署 `docs/`，同时把 `data/` 与 `docs/` 提交回当前默认分支。GitHub Pages 的自定义 Actions 发布流程可参考[官方文档](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)。

### 6. 可选：接入 Cloudflare Pages

Cloudflare 在国内微信内置浏览器中的实际连通性取决于网络环境和域名，不作可用性保证；自定义域名通常比 `pages.dev` 更容易维护稳定入口。

1. Cloudflare Dashboard → **Workers & Pages** → 创建 Pages 项目 → 连接 GitHub 仓库。
2. Production branch 选 `main`。
3. Framework preset 选 **None**。
4. Build command 留空。
5. Build output directory 填 `docs`。
6. 部署成功后，把 `SITE_URL` 改为 Cloudflare Pages 或自定义域名地址。

纯静态项目无需构建命令；这与 Cloudflare 的[构建配置](https://developers.cloudflare.com/pages/configuration/build-configuration/)和 [Git 集成](https://developers.cloudflare.com/pages/configuration/git-integration/)说明一致。每次 Actions 推送新日报后，Cloudflare 会自动发布 `docs/` 的新版本。

## 定时任务行为

`.github/workflows/daily.yml` 使用：

```yaml
schedule:
  - cron: '50 23 * * *'
```

每天北京时间 07:50 触发。Actions 抓取候选后，先从预印本、作者稿和 DOI 多来源获取并核验全文，再从同一份 PDF 提取原图、页码和实验段落，交给现有评级与 Top 10 筛选。公开期数发布后，剩余补读候选的公开摘要也可用于私人队列评级。学校登录、订阅全文及其原图保存在本机。Windows 任务在用户登录后每 30 分钟接收新期数，离线后可补取最近 14 天的清单。[全文自动化与私人卡片使用说明](FULLTEXT_RECOVERY.md)

GitHub 官方说明 schedule 在负载高峰可能延迟，因此“08:00 前”是正常情况下的目标而不是平台 SLA。如果 08:00 是硬约束，可把 cron 提前到 `45 23 * * *`，或使用有执行 SLA 的外部调度器触发 `workflow_dispatch`。

手动测试的 `skip_notify` 默认勾选。总开关 `NOTIFICATIONS_ENABLED=false` 时，定时与手动任务均不发送，并传递 `--no-update-seen`，不把调试预览算成已推送。界面顶部会显示“调试预览 · 微信推送已暂停”。恢复正常使用须主动设总开关为 `true`；单次手动发送还需取消 `skip_notify`。

只调整样式时勾选 `rebuild_only`：复用已保存日报，跳过抓取与模型调用，并强制不发微信。

需要用新规则升级**当天**已生成的日报时，另勾选 `refresh_today`。它只重新考虑当天已审读的记录，新作仍检查 72 小时 / 14 天窗口，补读仍检查两年边界；更早已推送的论文继续排除。正常模式的普通部署重试不勾选，直接复用已保存日报。

## 本地一键 dry-run

这个命令完全离线：使用 12 篇明确标注的合成测试文本、模拟评级，过滤噪音后构建页面并打印微信文案。不会生成或插入仿造论文图片，不会修改 `data/seen_papers.json`，也不会调用通知接口。检查真实图片和解读时，用下面的真实抓取预演或当前已发布日报。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-fulltext.txt
$env:PYTHONUTF8 = '1'
python scripts/dry_run.py
python -m http.server 8000 --directory work/preview/docs
```

浏览器打开 `http://127.0.0.1:8000/`。也可以直接：

```powershell
python scripts/dry_run.py --serve --port 8000
```

不要直接双击 `index.html`；浏览器在 `file://` 下通常会拦截前端读取 JSON。

### 不污染 seen 的真实抓取预演

```powershell
$env:OPENALEX_MAILTO = 'you@example.com'
$env:GEMINI_API_KEY = '你的Key'
python scripts/fetch_papers.py --output work/live/candidates.json --cache work/live/candidate_cache.json
python scripts/enrich_papers.py --input work/live/candidates.json --output work/live/enriched.json
python scripts/rank_papers.py `
  --input work/live/enriched.json `
  --data-dir work/live/data `
  --seen data/seen_papers.json `
  --no-update-seen
python scripts/build_site.py `
  --data-dir work/live/data `
  --output-dir work/live/docs
python -m http.server 8000 --directory work/live/docs
```

## 新作与两年补读如何去重

- IACR ePrint 与 arXiv：只接受运行时刻往前 72 小时内的论文。
- TCHES 与 OpenAlex 目标 venue：只接受往前 14 天内的新上线记录。
- 补读池单独从 OpenAlex 检索过去两年目标 venue 的硬件论文，不把其冒充近期新作。标题须包含 FPGA/ASIC/hardware/accelerator/architecture/RTL/OpenTitan 等实现线索，排除没有硬件设计贡献的纯攻击标题；LLM 再判断主要贡献是否确为硬件。日更新作保持原有高召回规则。数据库收录日期不代替发表日期。
- arXiv 使用首发 `published`，不会因老论文更新版本而重新进入日更池。
- arXiv 搜索 API 返回错误时使用官方 Atom 公告源，仅处理 `new`/`v1`，并逐篇读取原文页 `citation_date` 验证最初日期；无法验证则跳过，不拿 RSS 更新时间代替首发日期。日精度按 UTC 零点保守判断，可能漏掉窗口边缘文献。
- OpenAlex 使用 `publication_date`，并同时设置起止日期；不会用数据库更新时间冒充新论文。
- 每篇论文生成多把钥匙：`doi:`、`arxiv:`、`eprint:`、`openalex:`、标准化标题 SHA-256。任意一把已在账本中命中就过滤。
- 同一次抓取内的跨源副本会先合并，尽量保留更完整的作者、摘要、标识符与 PDF 链接。
- 只有最终 Top 10 与已判定为 0 星的噪音写入 seen；未入选但大于 0 星的论文在时间窗尚未结束时仍有下一次被重新比较的机会。
- seen 不自动过期，因此不会几个月后把旧文重新推送。
- `backfill_catalog.json` 缓存补读来源元数据；每次重新检查两年日期边界、venue、方向和 seen。库存不足或七天后重新搜索。总开关关闭期间不写 seen。
- `candidate_cache.json` 保留窗口内已抓到的来源元数据，以防 RSS 列表轮换时短暂丢失当天论文。每次仍按**最初发布时间**重新检查 72 小时 / 14 天，并执行 seen 去重；缓存写入时间不能延长论文寿命。过期记录自动移出缓存。

如果四个来源全部失败，抓取脚本会报错并停止，拒绝把“网络故障”发布成“今日无新论文”。部分来源失败时，成功来源继续处理，同时把错误摘要写入日报 `source_meta` 便于排查。

OpenAlex 429/5xx 会有限重试，单个检索组失败不会丢掉其他组的成功结果。微信正文会提示来源不完整。同一天重新执行生产评级时复用已保存日报，避免部署重试因 seen 过滤而把当天归档覆盖成空期。

## 严格评级与排序

完整 0—3 星标准写在 `scripts/rank_papers.py` 的 `SYSTEM_PROMPT` 中，并要求模型按 JSON Schema 返回。每批输出还会在本地检查：

- ID 必须来自输入，不能新增或漏掉；
- `stars` 必须是 0—3 的整数；
- 标签必须有 2—3 个；
- 中文标题必填；
- 若硬件解读明确说“未涉及 FPGA/ASIC 定制”，即使模型误选硬件标签，也会纠正为理论或 FHE 软件系统；
- 失败时只重试未通过的论文，保留已校验结果；多次仍失败的候选不入选、不写 seen，记录数量与 ID。全部失败时停止发布并保留上一期。

先排除非主线和 0 星噪音，再分 PQC/FHE 池；FHE 最多两篇且不超过最终篇数的 35%。入选优先具体硬件实现，同类先选新作、再选补读，并比较星级、venue、相关性。理论/纯软件最多一篇；补读只收硬件。最终最多 10 篇，展示仍按星级降序，合格三星在前。两个池确实不足时才少于 10 篇。

### 原图与硬件实验如何保证可信

- `enrich_papers.py` 下载公开 PDF（单篇上限 35 MiB），使用 PyMuPDF 渲染带图注的图表区域，因此向量图也能保留。不会用 AI 配图替代原图。自动裁切可能包含相邻文字；卡片标为“节选”，可放大并跳转 PDF 页码核对。
- 每篇最多三张不同图表，优先硬件架构、数据流、互连和流水线。横滑或点击 01/02/03 切换，每图附独立中文解读。Gemini 同时读取真实裁图和图注/页内上下文；OpenAI-compatible 路径依据图注及上下文解读，不声称看到了未提供的图像。
- Actions 的公开 PDF 在忽略的 `work/` 中暂存，本机校验通过的全文长期保存在忽略的 `private-library/papers/`；公开目录只保存最终入选论文的图像、摘要解读和短证据引文，保留原文链接与 PDF 哈希。
- 模型读取带页码的原文片段，优先提取器件/工艺、LUT/FF/DSP/BRAM、频率、延迟、吞吐、功耗和同条件基线。每个结果须带连续原文引句；程序统一 PDF 断行、空格与 LaTeX 数学符号后，校验引句确实出现在该页片段，且结果数字出现在引句里。单篇不重复引文合计限制为 180 英文词。未通过的结果重试或丢弃，不以猜测补齐。
- 页码、连续引句与数字校验能防止无来源数字；语义解释仍需阅读原文复核。CPU/GPU 结果、理论界和 FPGA/ASIC 实测必须区分。没有硬件实验时明确说明，不把“未报告”写成零开销或零资源。
- 如果当前引句只覆盖本文测量值、未覆盖对比表另一行的基线，保留已核验的本文指标，删除未获支持的基线数字，并在卡片上说明，不把它变成无依据的加速比。
- 1—3 星解读目标为 90—160 字，另有痛点/创新、硬件价值与实验条件。零星仍是一句短评，默认不推送。正文可在卡片内滚动，星级和底部操作固定可见。
- ePrint PDF 不可用时，尝试配置的 Open Cryptology 公开副本；先验证同一 ePrint ID 与标题，再跟随其 `citation_pdf_url`，标注实际图源。全文都不可用时显示明确提示；没有可辨识图表的理论论文展示真实首页并标明“未识别到图表”。这不改变首发日期或严格时间窗。

### 开源与复现说明

从论文文本和 PDF 超链接找 GitHub/GitLab 仓库，再读取公开 README、根目录及许可证。模型必须区分作者仓库与引用的第三方依赖；整套系统、核心部件、仅评测脚本分别标注。卡片附仓库链接、核查时间、环境要求和可核对的 README 命令。没有找到作者仓库时显示“未找到并核实”，不武断宣称未开源。

自动检查**不克隆或执行第三方代码、不运行 FPGA 综合**。“README 有运行入口”不等于一键可复现，更不等于已经跑通；所有卡片保留“未实际运行”说明。GitHub Actions 用内置 `github.token` 读取公开 API，避免匿名限流；该令牌不会进入网页。

## 修改关键词与顶刊

所有日常定制都在 `config.yaml`：

```yaml
keywords:
  domain:
    - post-quantum
    - ML-KEM
    - homomorphic encryption
  privacy_anchors:
    - cryptography
    - FHE
    - private inference

venues:
  - name: TCHES
    priority: 100
    security_focused: true
    aliases:
      - TCHES
      - Transactions on Cryptographic Hardware and Embedded Systems
```

- `domain`：所有来源至少命中一个，高召回入口。
- `privacy_anchors`：`cs.AR`、`cs.DC` 和一般硬件 venue 还必须命中一个，防止普通 AI/CPU 加速器混入。
- `security_focused: true`：密码与安全专属 venue 可跳过第二层锚点，但仍需命中 `domain`。
- `priority`：同星级时的 venue 排序权重，数值越大越靠前。
- `aliases`：OpenAlex 实际 source 名称的匹配别名。所有别名使用词边界，避免把 `Cryptography` 错认成 `CRYPTO`、把 TCAS-II 错认成 TCAS-I。
- `sources.openalex_queries`：OpenAlex 的三组高召回布尔检索式。
- `selection.pqc_keywords / fhe_keywords / hardware_keywords`：主线分类与硬件偏好；仅有歧义词 Falcon 或泛背景提及不够，LLM 还会复核主要贡献。
- `selection.require_pqc_title_or_hardware`：默认开启；无硬件内容的纯理论候选，标题本身也须命中 PQC 术语，减少仅在背景提到格密码的泛 AI 文章。可关闭以提高理论文章召回。
- `selection.max_fhe_papers / max_fhe_fraction`：默认 `2 / 0.35`；`include_zero_stars` 默认 `false`。
- `selection.max_theory_papers`：默认 `1`；`backfill.years / max_candidates / min_stars`：默认 `2 / 24 / 1`。`backfill.require_fulltext=true` 只补读拿到全文的论文，保证能够提供真实原图；`enrichment.max_figures` 默认 `3`。
- `enrichment.max_evidence_chars`：每篇正文证据字符预算，默认 20000；`ranking.batch_size` 默认 3，平衡全文分析成本与 JSON 输出长度。

修改后先跑：

```powershell
python -m unittest discover -s tests -v
python scripts/dry_run.py
```

## 页面交互

- 每卡一屏，使用 `scroll-snap-type: y mandatory`；高度同时提供 `100vh` 与 `100dvh`，并计入 iOS/微信安全区。
- 0 星为浅灰纸面；1 星为暖白；2 星有暗朱红书脊；3 星是全站唯一炭黑/香槟金卡。
- 每一期第一次真正滚到 3 星卡时只播放一次 0.8 秒金线扫光；状态保存在浏览器 `localStorage`。
- 顶栏可切换归档、显示进度、仅看 2—3 星。
- 每张卡顶部固定显示 `☆ 0 星`、`⭐ 1 星`、`⭐⭐ 2 星` 或 `⭐⭐⭐ GOLD`。
- 图片点击放大；实验指标可展开原文引句并跳转出处页码。
- 顶栏“音效”默认关闭，点击后才创建/恢复 Web Audio：一星单音轻敲、二星双音、三星三音金铃，零星静音。关闭立即停止声音，后台不播放。音效由代码原创合成，无插件、无远程音频、无音频版权依赖。
- 按[浏览器自动播放规则](https://developer.mozilla.org/en-US/docs/Web/API/Web_Audio_API/Best_practices)，每次新打开页面需主动点击启用。静音模式、微信宿主限制等仍可能让设备不出声。
- 每张卡可打开 PDF/原文、复制标题、复制 BibTeX、本地收藏。
- 卡片底部“收藏”会持久保存完整内容。顶栏“收藏”打开抽屉，点“回看完整卡片”可进入收藏卡片流；点“返回当期”恢复日报。
- 收藏只保存在当前浏览器，不自动跨设备同步。抽屉支持导出/导入 JSON 备份；图像引用站点归档，不把 PDF 下载到本地。微信与系统浏览器的存储彼此独立。
- 新作和补读都没有合格论文时显示空期，可从日期选择器翻往期。

## 常见问题

**为什么今天少于 10 篇？**
先检查两年补读池是否可访问、是否有未读的合格硬件论文。系统会尽量补到 10 篇；若来源不可用、候选不符合硬件方向或都已读，则显示实际数量并保留来源告警，不用无关文章凑数。

**为什么 Actions 没在 07:50 整启动？**
GitHub schedule 可能排队。也要确认 workflow 文件在默认分支，且仓库最近仍有活动。

**为什么微信有消息但页面还是上一期？**
GitHub Pages 在推送前已经完成部署；Cloudflare Git 集成则可能仍在构建。检查 Cloudflare Deployments，并确保输出目录是 `docs`。长期使用建议 `SITE_URL` 指向你实际验证过的主入口。

**为什么没有微信消息？**
先检查总开关 `NOTIFICATIONS_ENABLED`，调试期间为 `false` 是预期状态；再检查手动输入 `skip_notify`。恢复后查看 Actions 的 `Send WeChat briefing` 步骤。PushPlus 成功码为 200，WxPusher 为 1000，Server酱为 0。日志不打印密钥。

**可以只用 DeepSeek 吗？**
可以。不要同时放无意使用的 `GEMINI_API_KEY`，或者明确设置 Variable `LLM_PROVIDER=openai`。

**Gemini 模型下线怎么办？**
只改 Variable `GEMINI_MODEL` 或 `config.yaml → ranking.gemini_models`，无需改代码。

## 许可

[MIT](LICENSE)

应用源码为 MIT；新增依赖 [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html) 使用其自身的 AGPL / 商业双许可，部署或再分发时请遵守对应条款。论文图表和引文属于原作者，原文的许可不因本仓库 MIT 许可而改变。
