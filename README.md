# Info Radar

> 低噪音个人信息流：规则选稿，不追热榜。
>
> RSS / 公开接口抓取 → **规则**选稿 → 只对入选条目翻译、总结 → 网页 / Android App / RSS / Markdown 都能看 → 红心和点击只存在你自己的服务端，不发给任何模型。

![简报页（手机）](docs/brief.png)

## 为什么做这个

信息流产品大多按「热度」排序：谁转发多、谁标题响，谁就排前面。结果是软文、行情日报、人物言论播报、标题党把真正值得看的东西淹掉。

Info Radar 换了个做法：**选稿是纯规则，可解释、可调**。每一栏有明确的入选门槛和排序信号（star 净增、HN 分数、判断句密度、来源等级……），规则先筛，模型只在条目**入选之后**才用来翻译和写总结。于是：

- **低噪音 > 全面**。某一栏今天没有合格的内容，它就是 0 条，不凑数。
- 省额度。模型只处理入选的几十条，不处理抓到的几千条。
- 每条内容都能回答「为什么是它」。

## 功能

### 六个栏目

| 栏目 | 来源 | 排序信号 | 入选要点 |
|---|---|---|---|
| **今日重点** | 下面各栏里选 | 按你的红心 / 屏蔽画像 | 最多 6 条，每条带推荐理由（「推荐：你关注过 · 常看 Hacker News · 主题 Agent」） |
| **项目与 Skill** | GitHub 搜索（15 组查询，AI topic + 全站新晋） | **真实观测到的 24h / 7d star 净增** | 只展示有基线且净增 > 0 的仓库；展示过的降权、让位；非 AI 项目最多 3 个；每个仓库有三段总结（是什么 / 能做什么 / 效果证据） |
| **社区风向** | Hacker News | AI 帖：按你的红心做锚点算相关度 × log(热度)；非 AI 技术帖：≥300 分 | 密码学、编译器、内核、数据库这类硬技术帖也能进，最多 2 条 |
| **AI 动向** | 量子位 / 极客公园 / 钛媒体 / AI科技评论 + Interconnects、Import AI、One Useful Thing、Simon Willison、MIT TR、The Verge、Ars Technica 等 | 质量分（判断句密度 + 相关度 + 篇幅 + 深度源加分） | 国内国外合在一栏，不设国内配额；中文软文 / PR 稿有专门过滤；Substack **付费稿不入选** |
| **政策文件** | 国务院政策文件库 + 部委文件库 | 发布时间 | 只留 AI / 算力 / 数据等主题对口的文件 |
| **方向与判断** | 第一财经 + Elad Gil、Not Boring、Noah Pinion、Benedict Evans、Fed Notes、Damodaran、Conversable Economist 等 | 判断分（判断句密度 + 署名） | 要的是「别人怎么判断方向」，不是「钱流向了哪里」；**彭博**（RSS 导语，排在判断文章之后）也并在这里 |

还有**周总结**：把每日选稿的时间窗口扩大到一周，过同一套规则，按各栏自己的热度排。每周日生成一次，只在周日当天展示。

### 各端

| 端 | 说明 |
|---|---|
| **网页版**（`web/index.html`，单文件、无框架） | 手机端底部六栏导航，桌面端顶部横向导航；阅读视图在应用内看正文；即时翻译；**可装成 PWA** |
| **Android App**（`app/`，Flutter） | 离线缓存秒开、左右滑切篇、长按「不感兴趣」、字号调节；数据全部来自你自己的服务端 `/api/*` |
| **RSS** | `output/feed.xml`，可订阅到任何阅读器 |
| **Markdown 简报** | `output/report.md` |
| **桌面版**（Windows，PyInstaller） | `python build.py` 打出一个文件夹，双击 exe 即用，数据在 `data\` 里 |

### 一些值得说的细节

- **英文内容中英对照**，不是只给译文。译文按内容哈希缓存，人工改过的永远不被覆盖。
- **译文核对**：入库前做机械核对（人名 / 公司名词干、数字、月份），没通过的不入库、不重试，留给人工——模型偶尔会把数字和人名编错，这里不靠模型自查。
- **同一事件数出版方，不数条条**：同一家连发三篇讲一件事只留分最高的一篇；不同家都在报的记「印证数」。
- **来源可信度**和「重不重要」是两个数，分开显示（官方背景 / 财经媒体 / 利益相关）。
- **「不感兴趣」**长按任意条目即可，立刻从所有列表消失，可撤销、可恢复。
- **反馈只存本地**：红心 / 点击 / 屏蔽写在你自己的 `output/feedback.json`，不转发给任何第三方，也不送进模型。

## 截图

| | |
|---|---|
| ![项目与 Skill](docs/repos.png) | ![AI 动向](docs/ai.png) |
| 项目与 Skill：语言标签、「你关注过」、中英对照、24h / 7d star 净增 | AI 动向：「全文」标记、原站链接、中英对照 |
| ![方向与判断](docs/judge.png) | ![社区风向](docs/community.png) |
| 方向与判断：「译」标记、来源可信度标签 | 社区风向：HN 分数、评论数、匹配度 |
| ![往期](docs/archive.png) | ![我的](docs/mine.png) |
| 往期：按日期和栏目筛选，「是什么」摘要 | 我的：红心 / 已读 / 已屏蔽 / 同步状态 |
| ![周总结](docs/weekly.png) | ![桌面宽度](docs/desktop.png) |
| 周总结（只在周日显示） | 桌面宽度：顶部横向导航 |

## 快速开始

### 依赖

- Python **3.9+**，**不需要任何第三方包**（采集、Web 服务、翻译全是标准库）。
- App 另外需要 Flutter SDK（仅构建 App 时）。

### 1. 配置（只走环境变量，不写进任何文件）

| 变量 | 必需 | 说明 |
|---|---|---|
| `IR_GLM_KEY` | 翻译 / 总结需要 | 智谱 GLM 的 API key（OpenAI 兼容接口）。**不设也能跑**：页面显示原文，译文位置标「待翻译」 |
| `IR_GLM_BASE_URL` | 可选 | 默认 `https://open.bigmodel.cn/api/paas/v4`；用兼容接口的中转时改这里 |
| `IR_GLM_MODEL` | 可选 | 默认 `glm-5.3-flash` |
| `GITHUB_TOKEN` | 可选 | 不设也能用，只是 GitHub 搜索限额 10 次/分钟，采集会慢一些（设置后 30 次/分钟） |
| `IR_PASSWORD` | 公网部署时**必需** | 访问口令。为空 = 局域网模式，不做鉴权。**服务一旦暴露到公网就必须设** |
| `IR_PORT` | 可选 | Web 端口，默认 `8788` |
| `IR_BIND` | 可选 | 监听地址，默认 `0.0.0.0`；放在反向代理后面时设 `127.0.0.1` |
| `IR_DATA` | 可选 | 数据目录，默认是代码所在目录；想将数据和代码分开时设 |
| `IR_HTTP_TIMEOUT` / `IR_HTTP_RETRIES` | 可选 | 抓取超时（秒，默认 12）和重试次数（默认 1） |

参考 [`.env.example`](.env.example)。**密钥只放环境变量**：这个仓库里没有任何配置文件，也不会读取 `.env`——请用 `setx`（Windows）、`export` / `.bashrc`、systemd 的 `EnvironmentFile=` 等方式注入。

### 2. 跑起来

```bash
# 采集 + 选稿 + 翻译 + 输出（约 4–10 分钟，取决于 GitHub 限额和网络）
python info_radar.py

# 起 Web 服务（默认 0.0.0.0:8788，同一 Wi-Fi 的手机可直接访问）
python serve.py

# 公网模式：设了口令之后，除 /login 和 /health 外都需要登录
IR_PASSWORD=你的口令 python serve.py
```

打开 `http://127.0.0.1:8788`。第一条数据要等采集跑完；之后再打开就是上次的结果，采集在后台定时跑（见下）。

### 3. 定时采集

每天两次（早上、傍晚）。Linux 用 systemd timer 或 cron：

```cron
30 7,17 * * *  cd /path/to/info-radar && IR_GLM_KEY=… python info_radar.py >> output/run.log 2>&1
```

Windows 用任务计划程序跑 `run-daily.bat`（在脚本所在目录运行，参数原样传给 `info_radar.py`）。

`info_radar.py` 的常用参数：

| 参数 | 说明 |
|---|---|
| `--max-repo` / `--max-ai` / `--max-policy` / `--max-judge` / `--max-bbg` | 各栏条数 |
| `--skip-github` | 沿用上一轮的项目条目，约省 3–4 分钟 |
| `--skip-readme` | 不抓仓库 README（不写三段总结） |
| `--no-write` | 只跑采集与选稿，不落盘（看日志用） |
| `--weekly-only` | 只重算周总结；已有本周完整版就跳过。加 `--force` 一定重算（联网，约 9 分钟） |

### 4. Android App

```bash
cd app
flutter pub get
flutter run                 # 调试
flutter build apk --release # 产物 app/build/app/outputs/flutter-apk/app-release.apk
```

首次启动填「服务器地址 + 口令」（地址形如 `https://你的域名`，不带尾斜杠），点「测试并进入」验证 `/health` 通了才保存。App 不含任何地址或口令，全部存在手机的私有目录里。

> 仓库里的 release 配置用的是 **debug 签名**，自己装没问题；要上架或分发给别人长期升级，请换成自己的签名（`key.properties` 已在 `.gitignore` 里）。

### 5. 桌面版（Windows）

```bash
pip install pyinstaller
python build.py
```

产物在 `dist/InfoRadar/`，整个文件夹拷走即可用，数据在同目录 `data\` 里。`InfoRadar.exe --lan` 让同一 Wi-Fi 的手机也能访问。

## 目录结构

```
info_radar.py        采集 + 选稿 + 翻译 + 输出。所有规则都在这一个文件里
serve.py             Web 服务（纯标准库 HTTP）：静态页面、/api/*、口令登录、/me 跨设备同步、/track 埋点
reader.py            阅读视图 + 即时翻译
paths.py             程序资源（只读）与用户数据（可写）分离，支持 IR_DATA 覆盖
test_rules.py        规则回归测试（纯标准库，只读）
web/                 网页版：index.html（单文件）+ manifest.json + sw.js + 图标
app/                 Android App（Flutter）
apply_translations.py  导入人工翻译 / 项目总结到 enrich_cache.json
analyze_feedback.py    分析红心 / 点击，看哪些来源在产出你关心的东西
pull_feedback.py       从服务器拉回反馈数据（scp）
push_translations.py   把本机 translations.json 推到服务器（需口令）
desktop.py / build.py  桌面版入口 / 打包
docs/                截图与设计文档
```

运行之后会在数据目录生成这些**不属于仓库**的文件：`state.json`（已展示 / 追踪中的仓库）、`star_snapshot.json`（star 快照，净增的基线）、`enrich_cache.json`（译文 + 总结）、`archive.json`（往期）、`output/`（`data.json`、`feed.xml`、`report.md`、`weekly.json`、`feedback.json`、`me.json`）。

## 测试

```bash
python test_rules.py     # 规则回归：同一事件合并、译文核对、来源可信度、项目栏选稿、周总结……末尾用真实 archive.json 回放
cd app && flutter test   # App：周总结显示时机、隐藏后的提示条
```

## 设计文档

选稿哲学、每一栏的具体规则和它们为什么长这样、翻译机制、周总结的口径、已知的来源限制——见 [docs/DESIGN.md](docs/DESIGN.md)。

## 数据来源

- **GitHub**：搜索 API（15 组查询）+ GraphQL（刷新 1000+ 个已追踪仓库的 star）
- **Hacker News**：官方 Firebase API + Algolia 搜索
- **RSS**：每个源的地址和各自的过滤规则都在 `info_radar.py` 的 `INTL_FEEDS` / `JUDGE_FEEDS` / 中文源列表里，旁边有注释说明为什么选它、哪些源测过不合适
- **政策**：国务院政策文件库、部委文件库的公开检索接口
- **彭博**：公开 RSS（标题 + 署名 + 导语）；有雅虎财经授权转载的条目可以读到全文
- **翻译**：采集时的标题 / 摘要 / 总结走 GLM（可配）；阅读时的正文段落走 Google 的免费接口，失败时 GLM 兜底

各来源的版权归原作者 / 出版方所有。本项目只做聚合与导航，正文在原站。

## 已知限制

- **24h / 7d star 净增需要积累**：第一天没有基线，显示「数据积累中」；24 小时后才准。
- **周总结的项目 / 彭博 / 政策三栏取自往期**（这三类回溯不了一周），所以是「这一周上过页面的」，不是全量重排。
- **彭博正文**在原站抓不到（付费墙 + 人机验证），只有 RSS 导语；雅虎转载比 RSS 晚，所以不是每条都有全文。
- **Substack 付费稿**只看得到免费前半截，所以直接不入选。
- 采集一轮 4–10 分钟：十几个 RSS 串行抓取、GitHub 搜索要等限额、GLM 不并发（有意为之）。

## 安全

- 服务端只提供**白名单路由**，不做任意路径拼接；源码、密钥文件、反馈文件一律 404。
- 公网模式：登录 Cookie 是 HMAC 签名、HttpOnly、SameSite=Lax，经 HTTPS 时加 Secure；登录失败按 IP 限速。**请放在 Caddy / Nginx 等 HTTPS 反向代理后面**，并设 `IR_BIND=127.0.0.1`。
- 所有密钥只从环境变量读；仓库里没有任何密钥、地址、口令。

## License

[MIT](LICENSE)
