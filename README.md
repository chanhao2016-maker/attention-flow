# Attention Flow · 注意力流动

**世界的注意力往哪里流，现实又发生了什么。**

一个自己会更新的公开网站：每天的维基百科热门条目和 Google 热搜，对照维基编辑依据新闻整理的「当天发生的事」，找出被低估的故事。从 2015 年 7 月开始。

没有服务器、没有资料库主机：GitHub Actions 定时跑 Python pipeline，结果发布到 GitHub Pages，网站在浏览器里用 DuckDB-WASM 直接查询 Parquet 文件。

---

## 架构

```
                    ┌────────────── GitHub Actions（每小时）──────────────┐
Wikimedia API ──▶ fetch_top.py          每日前 1,000 名（全部 + 手机端）    │
Wikipedia API ──▶ fetch_events.py       Current events：当天发生的事        │──▶ data/raw/  (commit 回 repo)
Wikimedia API ──▶ fetch_story_views.py  每个「故事」条目的每日浏览量         │
Google Trends ──▶ fetch_trends.py       14 国热搜快照                       │
                    └──────────────────────────────────────────────────────┘
                                       │
                                  build.py  (DuckDB)
               清洗 → 机器人过滤 → 热门↔事件配对 → 故事评分 → 导出
                                       │
                         site/data/*.json + *.parquet
                                       │
                        GitHub Pages：site/index.html + app.js
                 （d3 画图；历史查询在浏览器里用 DuckDB-WASM 跑 SQL）
```

| 文件 | 作用 |
|---|---|
| `pipeline/fetch_top.py` | 维基每日前 1,000 名。抓「全部」和「手机端」两份，用来过滤机器人 |
| `pipeline/fetch_events.py` | 维基 Current events 每日页面（原始 HTML） |
| `pipeline/parse_events.py` | 把 HTML 拆成事件：类别、主题、故事、句子、链接、新闻来源数、死伤人数 |
| `pipeline/fetch_story_views.py` | 每个故事条目自己的每日浏览量（热榜看不到的小故事也包括） |
| `pipeline/fetch_trends.py` | Google 热搜 RSS 快照，只在有变化时存完整内容 |
| `pipeline/fetch_youtube.py` | YouTube 热门榜快照（需要 API key） |
| `pipeline/fetch_topics.py` | 给每个热门条目加上主题和简短描述，用来分领域 |
| `pipeline/domains.py` | 十个领域的定义和对照规则 |
| `pipeline/build.py` | 全部的定义和转换逻辑，输出网站数据 |
| `site/` | 静态网站 |
| `.github/workflows/update.yml` | 排程：抓取 → commit → build → 部署 |

所有抓取程序都可以**重复执行、中断后接着跑**：已经有的日子会跳过，每次只花固定的时间（`--max-minutes`）。所以 2015 年以来的回补，是由每小时的排程一点一点自动补齐的。

---

## 定义（全部写在 `pipeline/build.py` 开头）

**注意力**
- 维基百科：英文版每日浏览量（真实次数）。
- Google 热搜：14 个国家，每小时快照，只有大概量级（例如「20,000+」）。Google 不提供历史，所以历史从网站开始运行那天累积。

**现实**
- 维基百科 Current events：编辑每天依据新闻整理的事件，每条都归在一个类别和故事底下（例如「俄乌战争 › 基辅空袭」）。
- 程序从事件句子里抽出报道的死亡和受伤人数，每个故事只取最大的数字，不做加总。

**热门 ↔ 事件配对**
- 某天的热门条目，如果在前 3 天内是某事件的故事或主题，或在事件句子中被链接，就算配对。
- 太常被提到的通用条目（例如国家名、军队）只有本身是故事时才算，否则「Ukraine」会配到所有乌克兰相关的事件。

**机器人过滤**
- 条目当天的手机端浏览占比低于 10%，视为疑似自动流量，从热榜剔除。被剔除的清单在 `site/data/filtered.json`。

**被低估**
- 影响 = 故事活跃天数、事件数、新闻来源数、最大死亡人数，四者各自的百分位取平均（0–1）
- 注意力 = 故事条目从第一个事件到最后一个事件后 30 天的总浏览量，取百分位（0–1）
- **被低估 = 影响 ≥ 0.70，而且注意力 ≤ 0.30**。没有预先挑选任何话题。
- 模式：
  - `never_seen` 从没被看见：每日浏览量从没超过 5,000
  - `faded_early` 热度早退：注意力在第一周达到高峰，现在不到高峰的 10%，但过去 14 天还有新事件
  - `late` 迟到的关注：高峰出现在第一个事件的 14 天之后

---

## 十个领域

| 领域 | 包含 |
|---|---|
| 科技 | 软件、互联网、AI、硬件、科技公司 |
| 金融 | 股市、加密货币、公司、经济、货币 |
| 娱乐 | 电影、剧集、音乐、游戏、名人、网络文化 |
| 生活 | 个人日常：饮食、旅游、时尚、交通、消费 |
| 体育 | 比赛、球队、运动员 |
| 政治 | 选举、政府、外交、战争与冲突、犯罪与法律 |
| 科学 | 物理、生物、太空、地球科学、基础研究 |
| 健康 | 疾病、医疗、药物、公共卫生 |
| 文明 | 人类长期的进步或退步：历史、社会、教育、宗教与哲学、人权、长寿 |
| 灾难与意外 | 地震、水灾、风灾、火灾、爆炸、空难与交通事故、建筑倒塌、大停电 |

另有三个「分不进领域」的类别：人物（只知道是传记）、地方（国家和城市本身）、其他。
成人内容和消歧义页**不计入任何领域**，也不算进领域比例的分母；网站另外显示它们占全部热门浏览量的比例。

**怎么分**（`pipeline/domains.py`）：
1. Wikimedia 的主题模型给每个条目约 64 个主题中的几个，附信心分数；同一领域的主题分数加总，取最高的领域。
2. 人物条目，以及模型只认出「传记」或「地方」的条目，改用条目的一行简短描述判断（例如「Prime Minister of Israel」→ 政治、「British boxer」→ 体育）。
   灾难与意外、成人内容、消歧义页，主题模型没有对应的主题，一律由描述判断。
3. YouTube 用上传者为视频选的类别。

网站「领域」页的每个条目都标明是用哪种方法分的。

**YouTube**：`pipeline/fetch_youtube.py` 读取 10 个大地区的热门榜（网站不显示国家）。需要在 repo 的 Actions secrets 设定 `YOUTUBE_API_KEY`。YouTube 不提供历史，历史从开始收集那天累积。
- 总热门榜本身大部分是娱乐，用它比较领域会失真，所以领域比较改用**各类别自己的热门榜**（每天一次，每地区每类前 10 名）。
- **YouTube 热度** = 每个类别热门榜前 10 名视频「平均每小时增加的播放量」（播放量 ÷ 发布至今的小时数）的中位数，按领域加总后的比例。

---

## 在自己电脑上跑

**Windows：双击 `run.bat`。** 或在任何系统上执行：

```bash
python run.py              # 抓最新数据 → 建立 → 自动在浏览器打开网站
python run.py --offline    # 不抓数据，用已有的数据重建并打开（几秒钟）
python run.py --backfill 30   # 每个来源额外花 30 分钟回补 2015 年以来的数据
python run.py --no-serve   # 只抓取和建立，不开网站
```

第一次执行会自动安装需要的 Python 套件。网站开在 http://localhost:8000，按 Ctrl+C 结束。

## 部署到 GitHub

1. 把这个 repo 推上 GitHub（公开 repo 的 Actions 和 Pages 都免费）
2. Settings → Pages → Source 选 **GitHub Actions**
3. Actions → `update` → **Run workflow** 先跑一次，之后每小时自动跑

## 已知限制

- 英文维基百科偏向英语世界、学生和网络使用者，不等于全人类的注意力。
- Current events 是志愿编辑写的，也有偏差：能被写进去的事件，本身就已经被某些人看见了。
- 死伤人数用规则从句子里抽取，会漏掉写法特殊的句子。
- 每日前 1,000 名之外的条目，只有被当作「故事」的才有完整浏览量。

## 数据来源与授权

- Wikimedia Pageviews API 与 Wikipedia 内容：CC BY-SA，请依照 Wikimedia 的 [API 使用规范](https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits) 设定 User-Agent
- Google Trends RSS：只存热搜词、量级和新闻标题
