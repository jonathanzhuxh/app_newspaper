# Private Newspaper 生成规范（统一模板 · 手动一键触发）

本仓库内置轻量辅助脚本 `scripts/brief_helper.py` 与云端生成器 `scripts/generate_brief_gemini.py`，自动完成**上次成功生成时间戳解析、动态窗口时间计算、新加坡气象抓取、汇率与涨跌幅计算、全板块 RSS/Atom/RDF/JSON 并发抓取、统一模板渲染、去重日志更新、加密与推送，以及可选的生成完毕邮件通知**。

统一品牌为 **Private Newspaper**，共用 `template/edition-template.html` 模板；不设固定定时调度，改为从 GitHub App / 网页端一键手动触发，抓取窗口固定为「**上次成功生成 Private Newspaper → 本次任务触发时刻**」。

## 一、三步极简执行流程

1. **拉取最新仓库并获取基础数据**（并发抓取约 5–7 秒，无需 AI 盲扫）：
   ```bash
   git pull --rebase origin main
   python3 scripts/brief_helper.py base   # 默认以上次生成 editions.enc.json 到触发时刻为窗口；可用 --since <ISO8601> 覆盖
   ```
   脚本输出 `WINDOW_START_UTC`、`WINDOW_END_UTC`、`RUN_DATE`、`RUN_TIME`、`GENERATED_TIME`、新加坡天气与空气质量、SGD 汇率，以及覆盖全部 12 个板块的 `rss_hints`（含各板块官方 RSS/Atom/RDF 与定向 Google News RSS 的标题及摘要，按 `[上次生成时刻, 当前触发时刻]` 与关键词严格预筛并动态改写 Google News `when:` 参数；外加 Launch Library 2 发射详情与预告、ESPN 勇士战绩/赛程、球队新闻与窗口内球员 Box Score 及伤病动态）；个别源超时或回退备用源会在 `rss_errors` 中注明，不阻塞生成。

2. **汇总新闻并写入 JSON 文件**（例如 `/tmp/brief_content.json`）：
   - **选稿铁律**：**每个大栏目不限制条数，但每个内容方向都不必硬凑**。某方向在当前抓取窗口内无实质更新就直接略过；整栏无更新时可留空或省略该字段（脚本会自动填「本期窗口内无重大新增动态。」），勇士与小嶋阳菜的表格同样按需渲染，无数据时不输出空表。
   - **父子栏目去重（专题优先、常规排除）**：榜鹅本地与重大工程不进「国内新闻」；SAF 不进「军事新闻」；SpaceX 不进「全球航天新闻」；SpaceX/Starlink/Starship 归「SpaceX 动态」，Antigravity、Claude、xAI/Grok Bot 归「科技新闻」。
   - **第一部分：常规新闻**
     - `WEATHER_NOTE`（可选）：**天气和气象**补充提示（气象四项数据已由 `base` 自动填充，无特殊降雨/烟霾预警可省略）
     - `LOCAL_NEWS_ITEMS`：**国内新闻**（新加坡本地政治、经济、社会新闻，排除娱乐/体育、榜鹅社区与重大工程）
     - `WORLD_NEWS_ITEMS`：**国际新闻**（仅限北美、欧洲、日韩台、澳新重要政治与经济新闻；SGD 汇率已自动内嵌于本栏顶部；排除中东/非洲/拉美地区冲突与体育/社会花边）
     - `TECH_NEWS_ITEMS`：**科技新闻**（大厂产品与模型动态：Google/Antigravity、Apple、Microsoft、OpenAI、Anthropic/Claude、xAI/Grok Bot）
     - `MILITARY_NEWS_ITEMS`：**军事新闻**（北美、欧洲、俄乌、日韩、澳新最新装备列装、军购与军队编制动态，排除 SAF，不写战线每日流水账）
     - `GLOBAL_SPACE_ITEMS`：**全球航天新闻**（排除 SpaceX）
   - **第二部分：专题新闻**
     - `PUNGGOL_ITEMS`：**榜鹅本地新闻**（Punggol 议员、市镇会、社区与设施动态）
     - `SPECIAL_TOPICS_ITEMS`：**新加坡重大工程建设**（MRT/LRT、大士港、NSC、PLAB 迁移、长岛计划、南部濒水区、PDD 重大规划）
     - `SAF_ITEMS`：**新加坡军队动态**（MINDEF 与 SAF）
     - `SPACEX_ITEMS`：**SpaceX 动态**（Starship、Starbase 产线/测试、猎鹰发射与回收、龙飞船、Starlink、公司战略，优先结合 NASASpaceflight、LabPadre、CSI Starbase 等专业追踪者）
     - `GSW_ITEMS`：**金州勇士**（最新比分/战绩、下场赛程、比赛复盘与技战术分析）；如本窗口内有已完成比赛再填 `GSW_BOXSCORE_TITLE`、`GSW_BOXSCORE_ROWS`、`GSW_BOXSCORE_CAPTION`
     - `HLT_ITEMS`：**小嶋阳菜**（本人动态、Her lip to / BEAUTY / ROSIER / yutori 商业动态与消费者风评）；如有实质风评/渠道数据更新再填 `HLT_TABLE_ROWS`、`HLT_TABLE_CAPTION`
   - **收尾字段**：
     - `SOURCES_ITEMS`（参考来源 `<li>...</li>`）
     - `MEMORY_SUMMARY`（字符串数组，用于写入 `memory/memory-log.md`，不写入通知邮件）

3. **一键渲染、加密与推送**：
   ```bash
   python3 scripts/brief_helper.py publish --json-file /tmp/brief_content.json
   ```
   脚本会自动渲染 `index.html`、更新 `memory/memory-log.md`、加密生成 `editions.enc.json`（提交信息附带 `generated=<UTC ISO>` 供下一次自动衔接时间窗口）、并在 macOS 上防休眠 `git push`。邮件默认关闭；只有配置好 SMTP、发布命令显式加 `--notify`，且成功推送才发送链接，不附正文或内容摘要。

## 二、优先参考来源

标有「已接入 `base`」的 RSS、Atom、RDF 和 JSON 接口会在第 1 步自动并发拉取，并由脚本按「上次成功生成时刻 → 本次触发时刻」时间窗口与白/黑名单关键词（`filter_keywords` / `exclude_keywords`）预筛去重；下节官方社媒在手动补充检索或人工核查时按需核对。所有来源排除中国大陆官媒、香港英文亲建制媒体及法轮功系媒体。

| 栏目 | 优先参考（以已接入 `base` 为主） | 补充与备用 |
| --- | --- | --- |
| 国内新闻（新加坡） | [CNA 新加坡 RSS](https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml&category=10416)、[海峡时报新加坡 RSS](https://www.straitstimes.com/news/singapore/rss.xml)、[CNA 商业 RSS](https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml&category=6936)、Mothership、联合早报新加坡、SFA 食品警报（Google News 定向 RSS，均已接入 `base`） | [联合早报新加坡栏目](https://www.zaobao.com.sg/news/singapore)。 |
| 国际新闻（北美/欧洲/日韩台/澳新政经） | [BBC US & Canada](https://feeds.bbci.co.uk/news/world/us_and_canada/rss.xml)、[POLITICO US](https://rss.politico.com/politics-news.xml)、[CNBC Economy](https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258)、[BBC Business](https://feeds.bbci.co.uk/news/business/rss.xml)、[BBC Europe](https://feeds.bbci.co.uk/news/world/europe/rss.xml)、[Guardian Europe](https://www.theguardian.com/world/europe-news/rss)、[DW Europe](https://rss.dw.com/xml/rss-en-eu)、[Guardian AU Pol](https://www.theguardian.com/australia-news/australian-politics/rss)、[ABC AU Biz](https://www.abc.net.au/news/feed/51892/rss.xml)、[RNZ Pol](https://www.rnz.co.nz/rss/political.xml) / [Biz](https://www.rnz.co.nz/rss/business.xml)、[Japan Times Biz](https://www.japantimes.co.jp/business/feed/)、[Nikkei Asia](https://asia.nikkei.com/rss/feed/nar)、韩联社（[National](https://en.yna.co.kr/RSS/national.xml) / [News](https://en.yna.co.kr/RSS/news.xml)）、中央社（[政治](https://feeds.feedburner.com/rsscna/politics) / [财经](https://feeds.feedburner.com/rsscna/finance)）（均已接入 `base`） | 汇率由 `base` 自动抓取 Frankfurter (ECB) 并内嵌本栏顶部；板块黑名单自动屏蔽中东冲突与体育社会花边。 |
| 科技新闻（六大厂） | [Google The Keyword](https://blog.google/rss/)、[DeepMind Blog](https://deepmind.google/blog/rss.xml)、[9to5Google](https://9to5google.com/feed/)、Antigravity CLI Releases & Google News、[Apple Newsroom](https://www.apple.com/newsroom/rss-feed.rss)、[9to5Mac](https://9to5mac.com/feed/)、[Microsoft Blog](https://blogs.microsoft.com/feed/)、[OpenAI News](https://openai.com/news/rss.xml)、Anthropic News/Engineering 镜像、xAI News 镜像 & Grok Bot 定向 RSS（均已接入 `base`） | [The Verge RSS](https://www.theverge.com/rss/index.xml)、[TechCrunch RSS](https://techcrunch.com/feed/) 补行业评测；Anthropic 与 xAI 可对照 X 官方号。 |
| 军事新闻（全球装备与编制） | [Defense News RSS](https://www.defensenews.com/arc/outboundfeeds/rss/?outputType=xml)、[Breaking Defense RSS](https://breakingdefense.com/feed/)、[The War Zone RSS](https://www.twz.com/feed)、[Naval News RSS](https://www.navalnews.com/feed/)（均已接入 `base`） | [Asian Military Review RSS](https://www.asianmilitaryreview.com/feed/)（已接入 `base`，补日韩/澳新与亚太装备）、[UK Defence Journal RSS](https://ukdefencejournal.org.uk/feed/)（已接入 `base`，补欧洲/北约防务）。 |
| 全球航天新闻 | [NASA 新闻 RSS](https://www.nasa.gov/news-release/feed/)、[ESA 最新新闻 RSS](https://www.esa.int/rss/latest-news-homepage.rss)、[JAXA 英文新闻稿 RSS](https://global.jaxa.jp/rss/press.rdf)、[NASASpaceflight](https://www.nasaspaceflight.com/feed/)、[Spaceflight Now RSS](https://spaceflightnow.com/feed/)、[SpaceNews RSS](https://spacenews.com/feed/)（均已接入 `base`，NSF/SFN 自动跨栏共享） | [JPL 新闻 RSS](https://www.jpl.nasa.gov/feeds/news/)、[European Spaceflight RSS](https://europeanspaceflight.com/feed/)、[Marcus House YouTube Atom](https://www.youtube.com/feeds/videos.xml?channel_id=UCBNHHEoiSF8pcLgqLKVugOw)（均已接入 `base`）；在轨编目可查 X `@planet4589`。 |
| 榜鹅本地新闻 | 榜鹅本地与 4 位议员 Google News SG 定向 RSS（已接入 `base`），叠加本地主流媒体涉 Punggol 关键词自动分流 | [Punggol Town Council](https://punggol-tc.org.sg/) 与议员、设施 FB/IG 官方号可按需人工核对。 |
| 新加坡重大工程建设 | [URA 新闻稿 RSS](https://www.ura.gov.sg/Corporate/Media-Room/Media-Releases/rss.xml)、[MPA 新闻稿 RSS](https://www.mpa.gov.sg/feeds/media-releases)、[Land Transport Guru RSS](https://landtransportguru.net/feed/)、LTA/HDB/JTC/NParks/MOT/PUB 新闻室及重大工程 Google News SG 定向 RSS（均已接入 `base`），叠加本地媒体关键词分流 | 官网页面：[HDB Pulse](https://www.hdb.gov.sg/hdb-pulse/news)、[LTA 新闻室](https://www.lta.gov.sg/content/ltagov/en/newsroom.html)、[JTC PDD](https://www.jtc.gov.sg/about-jtc/news-and-stories?press-estate=punggol-digital-district)、[NParks 新闻](https://www.nparks.gov.sg/news)。 |
| 新加坡军队动态 | [MINDEF 最新发布 RSS](https://www.mindef.gov.sg/news-and-events/latest-releases/rss.xml)、SAF / MINDEF Google News SG 定向 RSS（已接入 `base`） | 叠加本地主流媒体涉 SAF/MINDEF 自动分流与 Naval News / Asian Military Review；官方结论以内文公告为准。 |
| SpaceX 动态 | [NASASpaceflight RSS](https://www.nasaspaceflight.com/feed/)、[NSF YouTube Atom](https://www.youtube.com/feeds/videos.xml?channel_id=UCSUu1lih2RifWkKtDOJdsBA)、[Launch Library 2 预告与历史发射](https://ll.thespacedevs.com/docs)、[Spaceflight Now](https://spaceflightnow.com/feed/)、[Teslarati SpaceX](https://www.teslarati.com/category/spacex/feed/)、[NASA ISS Blog](https://blogs.nasa.gov/spacestation/feed/)、[SpaceX YouTube](https://www.youtube.com/feeds/videos.xml?channel_id=UCtI0Hodo5o5dUb67FeUjDeA)、[LabPadre](https://www.youtube.com/feeds/videos.xml?channel_id=UCFwMITSkc1Fms6PoJoh1OUQ)、[CSI Starbase](https://www.youtube.com/feeds/videos.xml?channel_id=UCy6Q9UCG7Wa-N7nht2BFrHA)、[Everyday Astronaut](https://www.youtube.com/feeds/videos.xml?channel_id=UC6uKrU_WqJ1R2HMTY3LIx5Q)、[Marcus House](https://www.youtube.com/feeds/videos.xml?channel_id=UCBNHHEoiSF8pcLgqLKVugOw)、[Ars Technica Space](https://arstechnica.com/space/feed/)（均已接入 `base`） | [SpaceX 发射页](https://www.spacex.com/launches/)、[spaceOFFSHORE](https://space-offshore.com/spacex) 与下方 X 专业追踪者矩阵。 |
| 金州勇士 | [ESPN 勇士公开 JSON 接口](https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/gs)（战绩/赛果/Box Score/伤病/球队新闻/下场赛程，已接入 `base`）、[勇士 YouTube Atom](https://www.youtube.com/feeds/videos.xml?user=GoldenStateWarriors)、[Golden State of Mind Atom](https://www.goldenstateofmind.com/rss/index.xml)、[Dubs Talk RSS](https://feeds.simplecast.com/XRRpWZze)、勇士 Google News 定向 RSS（均已接入 `base`） | [NBA 官方赛程及技术统计](https://www.nba.com/schedule/warriors) 及球队官方社媒。 |
| 小嶋阳菜 | [Her lip to 新闻 Atom](https://herlipto.jp/blogs/news.atom)、[运营公告 Atom](https://herlipto.jp/blogs/information.atom)、[BEAUTY 公告 Atom](https://herlipto.jp/blogs/information-beauty.atom)、[ROSIER 公告 Atom](https://herlipto.jp/blogs/information-rosier.atom)、[HLT Edits Atom](https://herlipto.jp/blogs/her-edits.atom)、[PR TIMES heart relation RSS](https://prtimes.jp/companyrdf.php?company_id=74953)、[PR TIMES yutori RSS](https://prtimes.jp/companyrdf.php?company_id=34263)、小嶋阳菜与 Her lip to YouTube Atom、[FASHIONSNAP RSS](https://www.fashionsnap.com/rss.xml)（白名单预筛）、3 条精准 Google News JP RSS（`Her lip to` / `小嶋陽菜+品牌经营` / `yutori IR`，叠加黑名单排除怀旧图文与旧写真） | 个人/品牌 X 与 IG。 |

## 三、固定社媒来源（X / Instagram / Facebook）

| 栏目 | X（Twitter） | Instagram / Facebook |
| --- | --- | --- |
| 科技新闻（AI 重点） | [Anthropic](https://x.com/AnthropicAI)、[xAI](https://x.com/xai)、[OpenAI](https://x.com/OpenAI)、[Google DeepMind](https://x.com/GoogleDeepMind) | — |
| 榜鹅本地 — Punggol 议员 | — | **颜金勇**（Punggol North）：[IG](https://www.instagram.com/gankimyong/) / [FB](https://www.facebook.com/GANKIMYONGPAGE)；**孙雪玲**（Punggol West）：[IG](https://www.instagram.com/sun.xueling/) / [FB](https://www.facebook.com/helloxueling)；**普杰立**（Punggol Coast）：[IG](https://www.instagram.com/janilputhucheary/) / [FB](https://www.facebook.com/JPuthucheary)；**杨涴凌**（Punggol Shore）：[IG](https://www.instagram.com/wan_ling_yeo/) / [FB](https://www.facebook.com/hellowanling) |
| 榜鹅本地 — 设施与市镇会 | — | **Punggol Town Council**：[IG](https://www.instagram.com/punggol_towncouncil/) / [FB](https://www.facebook.com/punggoltc/)；**One Punggol**：[IG](https://www.instagram.com/OnePunggol/) / [FB](https://www.facebook.com/OnePunggol/)；**SAFRA Punggol**：[IG](https://www.instagram.com/safrapunggol) / [FB](https://www.facebook.com/SAFRApg) |
| SpaceX — 官方与核心 | [SpaceX](https://x.com/SpaceX)、[Starlink](https://x.com/Starlink)、[Elon Musk](https://x.com/elonmusk) | [SpaceX](https://www.instagram.com/spacex/) |
| SpaceX — 专业现场与技术追踪者 | [NASASpaceflight](https://x.com/NASASpaceflight)、[LabPadre](https://x.com/LabPadre)、[RGV Aerial Photography](https://x.com/RGVaerialphotos)、[Starship Gazer](https://x.com/StarshipGazer)、[BocaChicaGal](https://x.com/BocaChicaGal)、[CSI Starbase](https://x.com/CSI_Starbase)、[spaceOFFSHORE](https://x.com/SpaceOffshore)、[Jonathan McDowell](https://x.com/planet4589) | — |
| 全球航天 | [NASA](https://x.com/NASA)、[ESA](https://x.com/esa)、[Jonathan McDowell](https://x.com/planet4589) | [NASA](https://www.instagram.com/nasa/)、[ESA](https://www.instagram.com/europeanspaceagency/) |
| 金州勇士 | [NBA](https://x.com/NBA)、[金州勇士](https://x.com/warriors) | [NBA](https://www.instagram.com/nba/)、[金州勇士](https://www.instagram.com/warriors/) |
| 小嶋阳菜 | [小嶋阳菜](https://x.com/kojiharunyan)、[Her lip to](https://x.com/Herlipto_info) | [小嶋阳菜](https://www.instagram.com/nyanchan22/)、[Her lip to](https://www.instagram.com/herlipto/)、[Her lip to BEAUTY](https://www.instagram.com/herliptobeauty/)、[ROSIER by Her lip to](https://www.instagram.com/rosier_by_hlt/) |

- X、Instagram 和 Facebook 的公开原创帖按当期相关栏目固定检查。原帖是发布者公告与发言的一手来源，跨平台去重；转述不是一手消息。社媒或 RSSHub 取不到时改查官方网页，不阻塞生成，也不要视为无更新。
- 专业追踪者账号用于获取现场测试、航拍、工程结构、回收船与在轨编目的一手线索；正式发射时间、赛果和官方里程碑仍与官网核对，未经官方证实的推断标注「未经证实，仅供参考」。

## 四、生成完毕邮件通知配置（可选）

`scripts/brief_helper.py publish` 支持在 `git push` 完成后自动发一封纯文本提醒邮件（带阅读链接，不附正文或内容摘要），使用 Python 内置 `smtplib`，无需安装任何第三方依赖。

1. 先把 `.notify.json` 加进 `.gitignore`（**切勿提交到公开仓库**）。
2. 在仓库根目录创建 `.notify.json`（以 Gmail 应用专用密码为例）：
   ```json
   {
     "smtp_host": "smtp.gmail.com",
     "smtp_port": 465,
     "smtp_user": "你的邮箱@gmail.com",
     "smtp_pass": "你的16位Gmail应用专用密码",
     "notify_to": "你的邮箱@gmail.com",
     "site_url": "https://jonathanzhuxh.github.io/app_newspaper/"
   }
   ```
3. 运行一次测试验证即可：
   ```bash
   python3 scripts/brief_helper.py test-email
   ```

默认不发邮件。仅在验证收件人并希望该次通知发出时，给 `publish` 加 `--notify`；`--no-push` 时不会发出。

## 五、消息源管理

阅读器支持在当前浏览器建立草稿并导出 `sources.json`，不会要求 GitHub 写入令牌，也不会从浏览器推送。先审核导出的公开链接，再在发布用机器更新清单，或用 `base --sources-file` 读取本机私有副本。请勿把凭据、需要登录的链接或私人订阅写入公开清单。

## 六、GitHub Actions 云端一键生成

在仓库 Settings → Secrets and variables → Actions 新增 Secret `GEMINI_API_KEY`，并配置仓库变量 `GEMINI_MODEL`（当前 `gemini-4-hydrogen`，负责专题新闻）、`GEMINI_PART1_MODEL`（当前 `gemini-3.5-flash-lite`，负责常规新闻）与 `ENABLE_SEARCH_GROUNDING`（建议设为 `false`，完全由定点 RSS/Atom/API + Python 预筛驱动）。不要把密钥放到代码、数据源或聊天里。

工作流 `Actions → Generate Private Newspaper`（`.github/workflows/generate-brief.yml`）已移除全部定时调度，且**无需任何输入参数**——在 GitHub iOS App 或网页端点击 **Run workflow** 即可一键生成并自动加密发布到 `editions.enc.json`。

检出时启用 `fetch-depth: 0` 以读取 `editions.enc.json` 最近一次成功发布的提交时间（优先解析提交标题中的 `generated=<UTC ISO>`，兼容历史提交时间），将抓源窗口精确锁定为「**上一次成功生成 Private Newspaper → 本次任务触发时刻**」，并自动改写 Google News RSS 的 `when:` 参数。生成分两阶段执行（先专题新闻、再常规新闻，严格执行「专题优先、常规排除」），关闭搜索时省略 `manual_sources` 清单并启用 `responseSchema` 强制 JSON 输出，在 Actions 日志打印各阶段与总计的纯数字 token 用量与预估 USD/SGD 成本；仅使用公钥 `newspaper-key.json` 加密更新 `editions.enc.json`（格式为 `{"index": html}`）。阅读器解锁后直接拉取最新 `editions.enc.json`，无需重新部署 Pages；不提交明文、不缓存私人去重记录、不发送邮件。
