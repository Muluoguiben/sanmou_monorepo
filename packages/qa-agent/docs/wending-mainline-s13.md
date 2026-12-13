# 问鼎赛季主线任务与奖励

本表收录《兴汉讨逆》时期的玩家攻略。涵盖第 1–17 章，按原图保留 146 行，另有一条[跨章索引](../knowledge_sources/chapter.yaml#L266)。第 18–20 章未见于图中。新号 S1、后续剧本和当前服务器的任务需另行核对。

## 来源与查阅

- [任务、消耗、各项奖励与整章奖励](../knowledge_sources/chapters/mainline.yaml)。每条 `wending-s13-chapter-NN` 对应原图一个章节，`tasks` 列表按图中行序排列。
- [蘸酱孙小妹的原表](../ingestion/raw/rules/bilibili-wending-s13-BV18JAUzyEvj.png)，由用户于 2026-12-14 提供。来自墨镜老表 2026-02-27 的[开荒攻略视频](https://www.bilibili.com/video/BV18JAUzyEvj/)下的[置顶评论](https://www.bilibili.com/video/BV18JAUzyEvj/#reply293793480832)。原图宽 4924、高 22454，SHA-256 为 `3c73871060cb6c3bf0b9380bbfd7d550a5027557409fb4119b8df6d1e9a7965c`。
- 用 QA 工具查「问鼎赛季章节表」「第5章」「第八章」「第十四章军营20级」。可按图中目标和章号回查，避免混淆主线、军演与远征。未将攻略写入实机预算或操作许可。

在安装了项目依赖的 `packages/qa-agent` 目录运行以下离线查询。

```bash
PYTHONPATH=src:../sanmou-common/src python3.12 -m qa_agent.app.query lookup_topic "问鼎赛季章节表" --domain chapter
PYTHONPATH=src:../sanmou-common/src python3.12 -m qa_agent.app.query answer_rule_question "第14章军营升20级需要多少资源？" --domain chapter
PYTHONPATH=src:../sanmou-common/src python3.12 -m qa_agent.app.query resolve_term "第八章" --domain chapter
```

## 各章任务成本与土地增量

以下已应用两处玩家校正。点击章号可查逐项奖励。表内为未扣除奖励的消耗，横杠表示图中未列。内城土地和鸡腿属于整章奖励，城外上限来自单项任务。

| 主线章节 | 行数 | 木材 | 铁矿 | 石料 | 新增内城地 | 城外上限增量 | 鸡腿 |
|---|---:|---:|---:|---:|---|---:|---:|
| [1 初芒锋露](../knowledge_sources/chapters/mainline.yaml#L1) | 4 | 3,300 | 3,300 | 4,400 | — | — | — |
| [2 百废待兴](../knowledge_sources/chapters/mainline.yaml#L50) | 4 | 27,800 | 27,800 | 36,400 | — | — | 2 |
| [3 养精蓄锐](../knowledge_sources/chapters/mainline.yaml#L98) | 6 | 93,500 | 93,500 | 125,000 | — | — | 2 |
| [4 养精蓄锐](../knowledge_sources/chapters/mainline.yaml#L151) | 5 | — | — | — | 3 级 × 2 | — | 2 |
| [5 （未列标题）](../knowledge_sources/chapters/mainline.yaml#L204) | 8 | 164,600 | 164,600 | 201,800 | 3 级 × 2 | — | 2 |
| [6 平定贼寇](../knowledge_sources/chapters/mainline.yaml#L268) | 6 | 60,000 | 60,000 | 80,000 | 3 级 × 2 | 2 | 2 |
| [7 过关斩将](../knowledge_sources/chapters/mainline.yaml#L325) | 8 | 210,000 | 210,000 | 280,000 | 4 级 × 2 | — | 2 |
| [8 百战不殆](../knowledge_sources/chapters/mainline.yaml#L388) | 11 | 210,300 | 210,300 | 246,400 | 5 级 × 2 | 2 | 2 |
| [9 势如破竹](../knowledge_sources/chapters/mainline.yaml#L466) | 13 | 312,000 | 312,000 | 395,000 | 5 级 × 2 | 3 | 3 |
| [10 忠肝义胆](../knowledge_sources/chapters/mainline.yaml#L546) | 10 | 525,300 | 525,300 | 630,600 | — | 3 | 4 |
| [11 运筹帷幄](../knowledge_sources/chapters/mainline.yaml#L615) | 11 | 1,021,000 | 1,021,000 | 1,258,000 | 6 级 × 2 | 3 | — |
| [12 决胜千里](../knowledge_sources/chapters/mainline.yaml#L690) | 10 | 434,400 | 434,400 | 463,200 | — | 4 | — |
| [13 横扫六合](../knowledge_sources/chapters/mainline.yaml#L758) | 14 | 2,214,500 | 2,214,500 | 2,808,000 | 7 级 × 2 | 5 | — |
| [14 名扬四海](../knowledge_sources/chapters/mainline.yaml#L845) | 10 | 2,319,500 | 2,319,500 | 2,937,000 | 7 级 × 2 | 5 | — |
| [15 远交近攻](../knowledge_sources/chapters/mainline.yaml#L926) | 8 | 436,800 | 436,800 | 470,400 | 8 级 × 2 | 5 | — |
| [16 上兵伐谋](../knowledge_sources/chapters/mainline.yaml#L992) | 7 | 1,380,000 | 1,380,000 | 1,840,000 | — | 5 | — |
| [17 天下归心](../knowledge_sources/chapters/mainline.yaml#L1051) | 11 | 6,929,600 | 6,929,600 | 8,122,800 | — | 5 | — |

## 如何读数

- `cost` 和 `reward` 分别是每行任务的消耗与奖励，`total_cost`、`total_reward` 只加总各自的数值列。多级升级的金额沿用原表起点，已经部分完成时不能再扣全额。
- `bonus` 单列天赋经验、城外领地上限、兵力及材料。整章奖励仅在 `chapter_reward` 及 `inner_land_level`、`inner_land_count`，不重复计入任务合计。例：第 14 章整章给 2 块内城 7 级地，城外领地上限增加 5 块则对应繁荣度 5 万的单项任务。
- 数值均为整数。原图横杠或空白省略键，不推断免费。第 11 章粮食合计原图明确写 0。奖励栏「铜钱」「铜」统一为「铜币」。「4k5」「1w5」「2w8」等任务文字分别指 4500、15000、28000。图中「治铁场」按原文字形保留，指冶铁场。
- 依据玩家说明，可以提前达成后续章节的条件，进入相应章节后才可领取对应奖励。计算库存时应按实际领取时间入账。
- 第 3、4 章原图同名，第 5 章未列标题。第 10 章括号序号是作者建议顺序。第 13 章锥形阵与鱼鳞阵的前置和消耗共用一行，仅计一次。

## 2026-12-14 玩家校正

查询及计算采用下表校正值。`printed_cost` 与 `printed_total_cost` 只在校正处保留原图读数，便于核对。两套合计均按明细校验，校正尚无同版本游戏界面佐证。

| 任务 | 原图消耗 | 校正消耗 | 原图对应列合计 | 校正后对应列合计 |
|---|---|---|---|---|
| 第 5 章君王殿达到 4 级 | 木铁各 7,500 | 木铁各 75,000 | 木铁各 97,100 | 木铁各 164,600 |
| 第 8 章仓库升至 5 级 | 铁栏横杠 | 铁 48,000 | 铁 162,300 | 铁 210,300 |

## 待核对

第 14 章第 3 行写作「内城开垦5开土地至8级」，疑为 5 块，未作数值推断。第 15 章原图 8 行，未列精训营，后续版本的精训营条件未据评论补录。新增来源需要明确版本与适用范围。

## 离线验证

- 2026-12-14，章节数据与查询实现固定在 [4e6e572](https://github.com/Muluoguiben/sanmou_monorepo/commit/4e6e5724161d16b2ea813d1cf034e4553bd5110d)。新版开发评测 v6 继承 v5 的问题与标签，12 个开发样例的检索结果和排序一致。E0 v3 只校验评测准备状态，未建立人工金标准或独立保留集。
- [章节回归](../tests/test_wending_chapters.py)检查原件摘要、各行复算、玩家校正、长章节末项、跨赛季与缺章拒答、重新发布和查询。Mac 专项 86 项通过。Linux Python 3.12 全套 QA 535 项、common 15 项通过，pioneer 1,424 项通过、2 项仅适用于 Windows 的测试跳过。首次运行 pioneer 时子进程缺 Pillow，在独立环境加入依赖后重跑全套通过。
- 可从 QA 包目录重验。基线使用的全部知识源和生产源码变化都需要显式版本更新，不覆盖历史冻结文件。

```bash
PYTHONPATH=src:../sanmou-common/src python3.12 -B -m unittest discover -s tests -p 'test_wending_chapters.py'
PYTHONPATH=src:../sanmou-common/src python3.12 -B scripts/verify_e0_review_v3.py
```
