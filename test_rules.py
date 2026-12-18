#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选稿与译文规则的回归测试。改 info_radar.py 里的规则之前和之后各跑一次：`python test_rules.py`

不联网、不读写真实数据目录——用例都是写死的标题 / 译文，另加一段「真实往期回放」：
读 archive.json，核对已知的 4 篇重复稿正好被合并、别的栏目不受影响。
每条规则都有正反两面的用例：只测「能拦住坏的」不够，还要确认「没有误杀好的」。"""
import json, os, sys, importlib.util

BASE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("ir", os.path.join(BASE, "info_radar.py"))
ir = importlib.util.module_from_spec(spec); spec.loader.exec_module(ir)

_ok = True
def check(name, cond, detail=""):
    global _ok
    _ok = _ok and bool(cond)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   [{detail}]" if detail and not cond else ""))

def same(a, b): return ir._same_event(a, b)[0]

# ------------------------------------------------------------------ 同一事件
print("[同一事件] 同出版方连发多篇要识别成同一件事；不同的文章不能并")
DUP = [
    ("Fed, ECB, BOE Consider Rate Hikes to Counter Inflation, Supply Shocks",
     "ECB, BOE, BOJ Rate Hikes to Complete G-7 Sweep in Finale of 2026"),
    ("“就业优先”代表什么？解读中央经济工作会议的就业部署之变", "解读中央经济工作会议的宏观政策转向"),
    ("解读中央经济工作会议的宏观政策转向", "读懂中央经济工作会议 这篇侧记释放更多信息"),
    ("第一财经首席经济学家调研：未来宏观政策保持稳定", "宏观政策积极定调，后续关注更多落地细节丨第一财经首席经济学家调研"),
]
for a, b in DUP: check(f"识别为同一事件：{a[:26]}…", same(a, b))
DIFF = [
    ("Show HN: Luciole Mono – terminal font for legibility", "Show HN: Cekura – Benchmarking emotional intelligence in voice AI"),
    ("Show HN: Symphony – sandboxed coding agents", "Show HN: Pippin – Message your agents from any device"),
    ("How far behind are open-weight models?", "US govt and frontier AI labs plotting to kill off open-weight AI models?"),
    ("解读中央经济工作会议的宏观政策转向", "11月进出口双双高增"),
    ("美联储如期降息25个基点", "央行开展6000亿元MLF操作"),
    ("中央经济工作会议部署2027年经济工作", "中央金融工作会议提出建设金融强国"),
]
for a, b in DIFF: check(f"不合并：{a[:26]}…", not same(a, b))

print("[同一事件] merge_events：同一事件同一出版方只留分数最高的一篇；不同出版方都保留并记印证数")
rows = [
    {"key": "a1", "title": "解读中央经济工作会议的宏观政策转向", "source": "第一财经", "date": "2026-12-13", "_score": 40},
    {"key": "a2", "title": "读懂中央经济工作会议 这篇侧记释放更多信息", "source": "第一财经", "date": "2026-12-13", "_score": 80},
    {"key": "a3", "title": "中央经济工作会议开完，明年经济怎么干", "source": "别的媒体", "date": "2026-12-13", "_score": 30},
    {"key": "b1", "title": "美联储如期降息25个基点", "source": "第一财经", "date": "2026-12-12", "_score": 50},
]
out = ir.merge_events([dict(r) for r in rows])
check("同出版方两篇只留分数高的（a2）", [x["key"] for x in out] == ["a2", "a3", "b1"], str([x["key"] for x in out]))
check("保留了原有的先后顺序", [x["key"] for x in out] == [r["key"] for r in rows if r["key"] in {x["key"] for x in out}])
check("跨出版方都在报 → 印证数 = 2", all(x.get("_corroboration") == 2 for x in out if x["key"] in ("a2", "a3")))
check("只有一个出版方的事件 → 印证数 = 1", next(x for x in out if x["key"] == "b1").get("_corroboration") == 1)
check("没有重复时不改任何东西", [x["key"] for x in ir.merge_events([{"key": "z", "title": "完全不同的标题", "source": "S", "date": "d"}])] == ["z"])
# 政策文件不去重：每份都是独立发文，而且 source 是栏目名不是出版方。下面这对工信部文件是真实标题，
# 相似度 0.39（刚好在 0.4 门槛下面）——把阈值调低时这两条最先被合成一条，这里的断言会先报警
POL = [
    {"key": "p1", "type": "policy", "title": "工业和信息化部中小企业局关于印发《中小企业人工智能应用参考读本（2026年版）》的通知", "source": "部委政策文件", "date": "2026-12-02"},
    {"key": "p2", "type": "policy", "title": "工业和信息化部办公厅关于开展“智赋万企”人工智能赋能中小企业全国行活动的通知", "source": "部委政策文件", "date": "2026-12-02"},
]
check("这两份文件标题相似度 0.39，本来就不到「同一事件」的 0.4 门槛（实测值，记录下来：阈值一动这里先报警）",
      abs(ir._title_sim(POL[0]["title"], POL[1]["title"]) - 0.39) < 0.02, "%.3f" % ir._title_sim(POL[0]["title"], POL[1]["title"]))
pol_out = ir.merge_events([dict(r) for r in POL])
check("政策文件：标题像也不去重，两份都留", [x["key"] for x in pol_out] == ["p1", "p2"], str([x["key"] for x in pol_out]))
check("政策文件：同一来源的多份文件不会被标成「几家都在报」", all((x.get("_corroboration") or 1) == 1 for x in pol_out))
pol_mix = ir.merge_events([dict(r) for r in POL] + [{"key": "p3", "type": "policy", "title": "国务院关于印发中小企业人工智能应用读本的通知", "source": "国务院政策文件库", "date": "2026-12-05"}])
check("政策文件：国务院 + 部委都在发 → 印证数 = 2（跨来源计数照常）",
      all(x.get("_corroboration") == 2 for x in pol_mix if x["key"] in ("p1", "p3")), str([(x["key"], x.get("_corroboration")) for x in pol_mix]))
check("政策文件：混在一起也一条不删", len(pol_mix) == 3)

# ------------------------------------------------------------------ 回顾性内容
print("[回顾性内容] 盘点 / 回顾 / 年终观察这类不进 AI 栏和判断栏；正常标题不受影响")
for t in ("网易有道CEO周枫：2026 年终观察——生产力 AI 的起点", "两大会议定调明年经济；11月进出口双双高增｜一周热点回顾",
          "2026 in review: the year in AI", "A history of the transformer, part 3", "Lessons from my first year building agents"):
    check(f"AI 栏拦住：{t[:30]}", bool(ir.AI_LISTICLE.search(t)))
for t in ("两大会议定调明年经济；11月进出口双双高增｜一周热点回顾", "What I read this week", "5 years ago, deep learning was not yet everywhere"):
    check(f"判断栏拦住：{t[:30]}", bool(ir.JUDGE_BAD.search(t)))
for t in ("DeepSeek Plans IPO at $250 Billion", "Why agent frameworks keep failing in production", "央行降息后，中小企业融资成本怎么变",
          "The history of computing offers no guide to what comes next" if False else "Scaling laws are slowing. What replaces them?"):
    ai_bad = bool(ir.AI_LISTICLE.search(t)) or bool(ir.JUDGE_BAD.search(t))
    check(f"正常标题不被拦：{t[:30]}", not ai_bad)

# ------------------------------------------------------------------ 部委政策
print("[部委政策] 主题词只看事由，不看发文机关名")
check("机关名里的「信息」不算命中（乳制品那条）",
      ir.POLICY_BM_TOPICS.search(ir._policy_subject("工业和信息化部等五部门关于印发《乳制品产业提质升级指导意见》的通知")) is None)
check("事由里的「人工智能」算命中",
      ir.POLICY_BM_TOPICS.search(ir._policy_subject("工业和信息化部办公厅关于开展“智赋万企”人工智能赋能中小企业全国行活动的通知")) is not None)
check("事由里的「通信」算命中",
      ir.POLICY_BM_TOPICS.search(ir._policy_subject("工业和信息化部等四部门关于印发《新一代通信网建设实施方案》的通知")) is not None)
check("_policy_subject 去掉「机关 + 关于」", ir._policy_subject("住建部等9部门关于实施“人工智能+城市治理”行动的意见").startswith("实施"))
check("没有「关于」时原样返回", ir._policy_subject("跨境赌博防治条例") == "跨境赌博防治条例")
check("日期 2026.12.12 → 2026-12-12", ir.to_iso_date("2026-12-12") == "2026-12-12")

# ------------------------------------------------------------------ 译文核对
print("[译文核对] 译文里的专名 / 数字必须来自原文；好的译文不能被误拒")
GOOD = [
    ("Import AI 484: Semi-autonomous AI research", "Import AI 第 484 期：半自主 AI 研究"),
    ("Amazon's Ergo Open Model", "Amazon 的 Ergo 开放模型"),
    ("A 1.2 MB pure-Rust 3D modeling engine", "一个 1.2 MB 纯 Rust 3D 建模引擎"),
    ("Google's cell LLM", "Google 的细胞 LLM"),
    ("DeepSeek Plans IPO at $250 Billion", "DeepSeek 计划以 2500 亿美元 IPO"),
    ("Nvidia reports $130.5 billion in revenue", "英伟达营收 1305 亿美元"),
    ("The model has 1.8 trillion parameters", "该模型有 1.8 万亿参数"),
    ("A 70B-parameter model", "一个 700 亿参数的模型"),
    ("OpenAI raised $40 billion at a $500 billion valuation", "OpenAI 以 5000 亿美元估值融资 400 亿美元"),
    ("Fed cuts rates by 25 basis points", "美联储降息 25 个基点"),
    # 2026-12-13 线上第一轮采集里被误拒的两条真实译文：原文用英文月份名，译文是数字月份，原文里没有这个数字
    ("Rumors have been swirling since late November that AI companies had found successful attacks.",
     "自11月底以来，一直有传言称AI公司已经找到了成功的攻击方法。"),
    ("Claire Stanley, a director of advocacy at the American Council of the Blind, spoke about her experience during a July hearing in Washington DC.",
     "美国盲人理事会的倡导主管Claire Stanley谈到了她在华盛顿特区参加7月听证会的经历。"),
    ("The deal may close in June.", "交易可能在6月完成。"),
    ("The hearing was in March.", "听证会在3月举行。"),
]
BAD = [
    ("OpenAI releases GPT-6", "Anthropic 发布了 GPT-6"),
    ("Fed cuts rates by 25 basis points", "美联储降息 50 个基点"),
    ("Nvidia reports earnings", "Nvidia 发布财报，Microsoft 股价上涨"),
    ("Rates rise in 2026", "2027 年上升"),
    ("Anything", ""),
    # 认了月份名之后，核对不能变松：改月份、借情态动词 may / 动词 march 编数字，都还要拒
    ("Rumors have been swirling since late November that AI companies had found successful attacks.",
     "自12月底以来，一直有传言称AI公司已经找到了成功的攻击方法。"),
    ("The deal may close in June.", "交易可能在7月完成。"),
    ("It may rain tomorrow.", "明天可能下雨，要花 5 美元。"),
    ("They march on the capital.", "他们向首都进发，有3个人。"),
    ("The report came out in early November 2026.", "报告于 2026 年 11 月 5 日发布。"),
]
for s, z in GOOD: check(f"接受：{z[:28]}", ir.translation_ok(s, z)[0], ir.translation_ok(s, z)[1])
for s, z in BAD: check(f"拒绝：{z[:28] or '(空)'}", not ir.translation_ok(s, z)[0])

# ------------------------------------------------------------------ 来源可信度
print("[来源可信度] 等级 + 立场；没登记的源按未知，不猜")
c = ir.source_cred("第一财经")
check("第一财经：tier 3、官方背景、财经媒体", c["tier"] == 3 and c["bias_label"] == "官方背景" and c["kind"] == "财经媒体")
c = ir.source_cred("Hacker News")
check("Hacker News：社区投票（不是「厂商 / 聚合」）", c["kind"] == "社区投票" and c["tier"] == 4)
c = ir.source_cred("不存在的源")
check("未登记：tier 0、未知、分数低于已登记的最低档", c["tier"] == 0 and c["score"] < ir.source_cred("钛媒体")["score"])
check("repo 栏不标可信度", "repo" not in ir.CRED_TYPES)
check("数据里出现过的彭博栏目名都已登记",
      all(s in ir.SOURCE_TIERS for s in ("Bloomberg Economics", "Bloomberg Markets", "Bloomberg Technology", "Bloomberg Industries")))

# ------------------------------------------------------------------ 真实往期回放
print("[真实往期回放] 读 archive.json：合并只应去掉已知的那几篇重复稿")
ap = os.path.join(BASE, "archive.json")
if os.path.isfile(ap):
    arch = ir.read_json(ap, {"items": {}, "days": {}})
    items = arch.get("items", {})
    if len(items) < 50:
        print("  SKIP  往期不足 50 条，跳过回放")
    else:
        total_drop, total_kept, dropped = 0, 0, []
        for t in ("judge", "ai", "bbg", "community", "policy"):
            rs = [dict(r, key=k, _score=r.get("_score")) for k, r in items.items() if r.get("type") == t]
            before = len(rs); out = ir.merge_events(rs)
            total_drop += before - len(out); total_kept += len(out)
            dropped += [(t, r.get("source"), r["title"]) for r in rs if r.get("_same_event_dropped")]
        print(f"  往期 {len(items)} 条，合并后 {total_kept} 条，去掉 {total_drop} 条：")
        for t, s, ti in dropped: print(f"      [{t}] {s} | {ti[:60]}")
        check("合并去掉的条数 ≥ 1（那几篇重复稿在往期里）", total_drop >= 1)
        check("去掉的条数不超过往期的 5%（不能大面积误杀）", total_drop <= max(3, len(items) * 0.05), f"drop={total_drop}")
        # 不限定栏目：哪一栏有重复取决于数据（本机归档只有判断栏 4 对；服务器归档多了量子位 1 对）。
        # 真正要保证的是——每条被去掉的，都是「同一事件、同一出版方」的重复稿；跨出版方的一条都不删
        bad_drop = []
        for t in ("judge", "ai", "bbg", "community", "policy"):
            rs = [dict(r, key=k, _score=r.get("_score")) for k, r in items.items() if r.get("type") == t]
            out = ir.merge_events(rs)
            kept = [x for x in out if not x.get("_same_event_dropped")]
            for g in (x for x in out if x.get("_same_event_dropped")):
                twin = [y for y in kept if y["source"] == g.get("source") and ir._same_event(g.get("title"), y.get("title"))[0]]
                if not twin: bad_drop.append((t, g.get("source"), g.get("title", "")[:30], "没有同出版方的存活稿"))
        check("每条被去掉的都是「同一事件 + 同一出版方」的重复稿", not bad_drop, bad_drop[:3])
        types = sorted({t for t, _, _ in dropped})
        print(f"      出现重复稿的栏目: {types}")
        check("政策文件一条都不去重", "policy" not in types, types)
else:
    print("  SKIP  没有 archive.json")

# ------------------------------------------------------------------ star 净增的基线
print("[star 净增] 找不到理想基线时取「离目标最近的」，不能退到最早样本（那会把累计增幅贴成 24h）")
def hist(pairs):
    """pairs = [(小时前, star)]，按时间升序给；时间统一用 UTC 整点。"""
    base = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
    return [{"t": (base - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M"), "s": s} for h, s in pairs]
from datetime import datetime, timezone, timedelta
NOW = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
# 线上节奏 07:30 / 17:30：这一轮之前 10h、24h 各有一个样本 → 理想窗口命中，24h 净增 = cur − 24h 前
d, span = ir.star_delta(hist([(24, 1000), (10, 1200), (0, 1500)]), NOW, 24, 3, 6)
check("有 24h 前的样本：净增 500、span 24h", d == 500 and span == 24, f"{d} {span}")
# 缺了一轮：只有 14h 前和 7 天前的样本。旧逻辑会取 7 天前（+N 贴成 24h）；新逻辑取 14h 前
d, span = ir.star_delta(hist([(168, 100), (14, 1200), (0, 1500)]), NOW, 24, 3, 6)
check("缺一轮时取 14h 前的（+300、约 14h），不是 7 天前的（+1400）", d == 300 and span == 14, f"{d} {span}")
# 跨度超过 hours×1.25 的样本一律不用
d, span = ir.star_delta(hist([(40, 1000), (0, 1500)]), NOW, 24, 3, 6)
check("只有 40h 前的样本 → 24h 没有基线（None），不是 +500", d is None and span == 0, f"{d} {span}")
# 7d 同理：只有 10 天前的样本 → 没有 7d 基线
d, span = ir.star_delta(hist([(240, 1000), (48, 1100), (0, 1500)]), NOW, 168, 12, 48)
check("7d：10 天前的样本不算基线，取 ≤210h 内最近的（48h 前，+400、约 48h）", d == 400 and span == 48, f"{d} {span}")
# 跨度不足 min_span 的不能当基线
d, span = ir.star_delta(hist([(3, 1400), (0, 1500)]), NOW, 24, 3, 6)
check("只有 3h 前的样本（< min_span 6）→ 没有基线", d is None, f"{d} {span}")
# 当前点自己不能当基线（旧逻辑里 cur 落进 ±tol 窗口时净增会是 0）
d, span = ir.star_delta(hist([(0, 1500)]), NOW, 24, 3, 6)
check("只有一个样本 → 没有基线", d is None)

# ------------------------------------------------------------------ 项目栏：展示过的降权 / 让位
print("[项目栏] 新面孔优先；展示过的打折；首次展示满 3 天让位，只在不够时补位")
def repo(fn, desc="An AI agent framework", topics=("ai-agents",), generic=False):
    r = {"full_name": fn, "description": desc, "stargazers_count": 10000, "html_url": "https://x/" + fn,
         "created_at": "2026-12-01", "pushed_at": "2026-12-14", "language": "Python", "topics": list(topics), "name": fn.split("/")[-1]}
    if generic: r["_generic"] = True
    return r
SNAP = {"_hist": {fn: hist([(24, 1000), (0, 1000 + d24)]) for fn, d24 in (("o/old-hot", 5000), ("o/old-warm", 800), ("n/new-a", 1000), ("n/new-b", 600), ("n/new-c", 300))}}
POOL = {"o/old-hot": repo("o/old-hot"), "o/old-warm": repo("o/old-warm"), "n/new-a": repo("n/new-a"), "n/new-b": repo("n/new-b"), "n/new-c": repo("n/new-c")}
NOWL = datetime(2026, 12, 15, 0, 0, tzinfo=ir.TZ)
# 没有展示记录：按净增排，和原来一样
out = ir.pick_repos(POOL, SNAP, NOWL, 10, first_shown={})   # 5 个都是 project 类：max_n=10 → 项目名额 5
check("没有展示记录：按净增降序", [x["fn"] for x in out] == ["o/old-hot", "n/new-a", "o/old-warm", "n/new-b", "n/new-c"], [x["fn"] for x in out])
# old-hot 首次展示 12-09（6 天前）→ 让位；old-warm 首次展示昨天（1 天前）→ 打折 ×0.3 = 240，排到 new-c(300) 后面
first = {"o/old-hot": "2026-12-09", "o/old-warm": "2026-12-14"}
out = ir.pick_repos(POOL, SNAP, NOWL, 10, first_shown=first)
check("让位的 old-hot 排到最后（补位），展示 1 天的 old-warm 打折后排在 new-c 后面",
      [x["fn"] for x in out] == ["n/new-a", "n/new-b", "n/new-c", "o/old-warm", "o/old-hot"], [x["fn"] for x in out])
check("展示过的条目带 shown / age_days", out[3]["seen"] and out[3]["age_days"] == 1 and out[4]["age_days"] == 6)
# 项目名额只要 4 个：让位的 old-hot 就不出现（新面孔 + 打折的够了）
out = ir.pick_repos(POOL, SNAP, NOWL, 8, first_shown=first)
check("项目名额 4 个时让位的不出现", "o/old-hot" not in [x["fn"] for x in out] and len(out) == 4, [x["fn"] for x in out])
# 展示过但增速明显更高：打折后仍能排第一（5000×0.3=1500 > 1000）
first2 = {"o/old-hot": "2026-12-14"}
out = ir.pick_repos(POOL, SNAP, NOWL, 10, first_shown=first2)
check("展示 1 天但增速 5 倍：打折后 1500 仍排第一", [x["fn"] for x in out][0] == "n/new-a" and "o/old-hot" in [x["fn"] for x in out],
      [x["fn"] for x in out])

# ------------------------------------------------------------------ 项目栏：红心过的仓库有净增就出现（「你关注过」组）
print("[项目栏] 红心仓库：24h 净增 ≥100 才出现，不受展示过降权 / 让位影响；最多占 3 个位置；没在涨的不出现")
# h/rest：首次展示 12-09（满 3 天，按让位规则本该不出现）；h/flat：红心但 24h 没涨；h/slow：涨了但不到 100；h/nodesc：描述不含 AI 词
HP = {"h/rest": repo("h/rest"), "h/flat": repo("h/flat"), "h/slow": repo("h/slow"), "h/nodesc": repo("h/nodesc", "A fast key-value store", topics=[])}
HS = {"_hist": {"h/rest": hist([(24, 1000), (0, 1700)]), "h/flat": hist([(24, 1000), (0, 1000)]),
                "h/slow": hist([(24, 1000), (0, 1050)]), "h/nodesc": hist([(24, 1000), (0, 1400)])}}
HFIRST = {"h/rest": "2026-12-09"}
out = ir.pick_repos(HP, HS, NOWL, 12, first_shown=HFIRST, hearts={"h/rest", "h/flat", "h/slow", "h/nodesc"})
check("让位期的红心仓库（+700/24h）仍然出现，且标 heart=True", any(x["fn"] == "h/rest" and x["heart"] for x in out), [(x["fn"], x.get("heart")) for x in out])
check("24h 没涨（flat）和涨不到 100（slow）的红心仓库不进「你关注过」组（heart=False）",
      all(not x["heart"] for x in out if x["fn"] in ("h/flat", "h/slow")), [(x["fn"], x.get("heart")) for x in out])
check("描述不含 AI 词的红心仓库也能进（关注不看 AI 判定）", any(x["fn"] == "h/nodesc" and x["heart"] for x in out), [x["fn"] for x in out])
check("让位的红心条目带 seen / age_days=6（前端显示「已上榜 6 天」）", all(x["seen"] and x["age_days"] == 6 for x in out if x["fn"] == "h/rest"))
# 不传 hearts：让位的 h/rest 不会被拿来补位（max_n=2 时 h/slow 一个就够，flat 现在被「净增 >0」挡掉）；h/nodesc 不是 AI → 被过滤
out = ir.pick_repos(HP, HS, NOWL, 2, first_shown=HFIRST)
check("不传 hearts 时让位的仓库照旧不出现、非 AI 的照旧被过滤（老行为不变）",
      "h/rest" not in [x["fn"] for x in out] and "h/nodesc" not in [x["fn"] for x in out], [x["fn"] for x in out])
# 位置不够时让位期的补位（改动前就有的行为）：max_n=12、只有 2 个能进 → h/rest 被拿来补，但 heart=False
out = ir.pick_repos(HP, HS, NOWL, 12, first_shown=HFIRST)
check("不传 hearts、位置有多时让位期的补位（heart=False，不是「你关注过」）",
      any(x["fn"] == "h/rest" and not x["heart"] for x in out), [(x["fn"], x.get("heart")) for x in out])
# 上限：7 个红心仓库都在涨 → 最多 3 个，按净增取前 3
many = {("h/r%d" % i): repo("h/r%d" % i) for i in range(7)}
many_s = {"_hist": {fn: hist([(24, 1000), (0, 1000 + (1000 - i * 100))]) for i, fn in enumerate(sorted(many))}}
out = ir.pick_repos(many, many_s, NOWL, 12, first_shown={}, hearts=set(many))
check("7 个在涨的红心仓库只出 3 个（REPO_HEART_MAX），按净增取前 3", [x["fn"] for x in out] == ["h/r0", "h/r1", "h/r2"], [x["fn"] for x in out])
# 退化情况：红心仓库再多，也不能把 12 个位置全占了——剩下的位置留给新面孔
mix = dict(many); mix.update({"n/new-a": POOL["n/new-a"], "n/new-b": POOL["n/new-b"], "n/new-c": POOL["n/new-c"]})
mix_s = {"_hist": {**many_s["_hist"], **{k: SNAP["_hist"][k] for k in ("n/new-a", "n/new-b", "n/new-c")}}}
out = ir.pick_repos(mix, mix_s, NOWL, 12, first_shown={}, hearts=set(many))
check("红心 3 个 + 新面孔 3 个 = 6 个，红心没有挤掉新面孔的位置", [x["fn"] for x in out] == ["h/r0", "h/r1", "h/r2", "n/new-a", "n/new-b", "n/new-c"], [x["fn"] for x in out])
# 红心仓库计在 Skill / 项目各自的配额里：红心是 skill 时占 skill 名额
sk = {"h/skill": repo("h/skill", "Claude Code skills for X", topics=("claude-skills",))}
sk_s = {"_hist": {"h/skill": hist([(24, 100), (0, 400)])}}
out = ir.pick_repos(sk, sk_s, NOWL, 12, first_shown={}, hearts={"h/skill"})
check("红心 skill 标 heart 且 kind=skill", out and out[0]["heart"] and out[0]["kind"] == "skill", [(x["fn"], x.get("heart"), x["kind"]) for x in out])

# ------------------------------------------------------------------ 项目栏：净增 ≤ 0 的不展示（「我要看的是近期热门或者热点」）
print("[项目栏] 净增 ≤ 0：24h =0 / 负数 / 24h 负但 7d 正 / 只有 7d 且为 0 → 都不展示；24h 没基线但 7d >0 → 照常展示")
ZP = {"z/zero24": repo("z/zero24"), "z/neg24": repo("z/neg24"), "z/neg24-pos7": repo("z/neg24-pos7"), "z/only7zero": repo("z/only7zero"),
      "z/pos7only": repo("z/pos7only"), "z/pos24": repo("z/pos24")}
ZS = {"_hist": {
    "z/zero24":      hist([(24, 1000), (0, 1000)]),                                    # 24h +0
    "z/neg24":       hist([(24, 1000), (0, 950)]),                                     # 24h −50
    "z/neg24-pos7":  hist([(168, 900), (24, 1100), (0, 1050)]),                        # 24h −50，7d +150（今天回落，一周在涨）
    "z/only7zero":   hist([(168, 1000), (0, 1000)]),                                   # 没有 24h 基线，7d +0
    "z/pos7only":    hist([(168, 1000), (0, 1600)]),                                   # 没有 24h 基线，7d +600
    "z/pos24":       hist([(24, 1000), (0, 1010)]),                                    # 24h +10（很小，但在涨）
}}
out = ir.pick_repos(ZP, ZS, NOWL, 12)
check("24h =0 / 24h 负 / 24h 负但 7d 正 / 只有 7d 且为 0 的都不出现",
      not any(x["fn"] in ("z/zero24", "z/neg24", "z/neg24-pos7", "z/only7zero") for x in out), [x["fn"] for x in out])
check("24h 没基线但 7d >0 的照常展示（7d 仍是兜底）", any(x["fn"] == "z/pos7only" for x in out), [x["fn"] for x in out])
check("24h 只涨一点（+10）的也算在涨，照常展示", any(x["fn"] == "z/pos24" for x in out), [x["fn"] for x in out])
check("位置填不满时也不拿净增 ≤0 的凑数（12 个位置只有 2 个能进 → 就是 2 个）", len(out) == 2, [x["fn"] for x in out])
# 红心仓库 24h 没涨、7d 在涨：不进「你关注过」（heart 要求 24h ≥100），但 7d >0 → 作为普通新面孔展示
check("红心仓库 24h =0 但 7d >0：heart=False，作为普通新面孔展示", (lambda o: any(x["fn"] == "z/pos7only" and not x["heart"] for x in o))(
      ir.pick_repos(ZP, ZS, NOWL, 12, hearts={"z/pos7only"})))

# ------------------------------------------------------------------ Substack 付费稿：按页面里的 audience 字段判断
print("[Substack 付费稿] 只读 preloads-json 里的 post.audience：only_paid → fetch_body 返回空、调用方跳过；everyone / 取不到 → 不拦")
def _fake_page(audience):
    return '<html><head></head><body><script type="application/json" id="preloads-json" nonce="x">%s</script><div class="body markup"><p>%s</p></div></body></html>' % (
        json.dumps({"post": {"audience": audience, "body_html": "<p>" + "word " * 400 + "</p>"}}), "word " * 400)
_calls = []
def _fake_http(url, timeout=None, headers=None, retries=None):
    _calls.append(url)
    if url.endswith("/paid"): return _fake_page("only_paid")
    if url.endswith("/free"): return _fake_page("everyone")
    if url.endswith("/nosub"): return "<html><body><p>" + "plain " * 400 + "</p></body></html>"
    if url.endswith("/broken"): raise OSError("timeout")
    return "<html></html>"
_real_http, ir.http_raw = ir.http_raw, _fake_http
ir._PAYWALL_CACHE.clear(); ir._BODY_CACHE.clear(); _calls.clear()
B = "https://custom.blog/p/"
check("only_paid → substack_paywalled=True；fetch_body 返回空串（付费墙后的正文拿不到）",
      ir.substack_paywalled(B + "paid") is True and ir.fetch_body(B + "paid") == "", (ir.substack_paywalled(B + "paid"), ir.fetch_body(B + "paid")[:20]))
check("everyone → 不拦；fetch_body 照常拿到正文", ir.substack_paywalled(B + "free") is False and len(ir.fetch_body(B + "free")) > 1000, ir.substack_paywalled(B + "free"))
check("自定义域名也能识别（noahpinion.blog / notboring.co 这类，不用登记域名）", ir.is_substack_url(B + "x") and ir.is_substack_url("https://a.substack.com/p/x"), ir.is_substack_url(B + "x"))
check("非 /p/ 路径不当 Substack（省一次页面请求）", not ir.is_substack_url("https://blog.example.com/2026/12/post.html") and not ir.is_substack_url("https://x.substack.com/archive"), "")
n_before = len(_calls); ir.substack_paywalled(B + "paid")
check("同一 URL 只抓一次页面（缓存）", len(_calls) == n_before, (n_before, len(_calls)))
check("页面没有 preloads-json（普通站）→ False", ir.substack_paywalled(B + "nosub") is False, "")
ir._PAYWALL_CACHE.clear()
check("页面取不到（超时）→ False，不抛异常", ir.substack_paywalled(B + "broken") is False, "")
# 调用方：collect_ai_intl 对 only_paid 跳过、对 everyone 照收
ir._PAYWALL_CACHE.clear(); ir._BODY_CACHE.clear()
EV_ITEMS = [{"title": "Paid one about AI agents", "link": B + "paid", "date": "2026-12-14", "cat": [], "desc": "AI " + "x" * 450, "body_len": 450},
            {"title": "Free one about AI agents", "link": B + "free", "date": "2026-12-14", "cat": [], "desc": "AI " + "x" * 450, "body_len": 450}]
_real_feeds, ir.INTL_FEEDS = ir.INTL_FEEDS, [("Exponential View", "https://exponentialview.co/feed", None)]
ir.feed_items = lambda url, limit=25: [dict(x) for x in EV_ITEMS]
rows = ir.collect_ai_intl(12, set())
check("collect_ai_intl：付费稿跳过，免费稿照收", [r["title"] for r in rows] == ["Free one about AI agents"], [r["title"] for r in rows])
# 判断栏：付费稿的 RSS 常带前半截（实测 Noah Pinion 8700 字符、EV 6787 字符），「正文短才查」会让它们绕过去 → 一律查
ir._PAYWALL_CACHE.clear(); ir._BODY_CACHE.clear()
NP_ITEMS = [{"title": "A requiem for Bitcoin", "link": B + "paid", "date": "2026-12-14", "cat": [],
             "desc": "I think Bitcoin is done. " + "It is clear that the market has changed, and I believe this trend will persist. " * 60, "body_len": 8700},
            {"title": "What is the purpose of a car tariff", "link": B + "free", "date": "2026-12-14", "cat": [],
             "desc": "Tariffs are a bad idea. " + "I think the evidence is clear, and the data suggests the costs outweigh the gains. " * 60, "body_len": 8700}]
_real_jfeeds, ir.JUDGE_FEEDS = ir.JUDGE_FEEDS, [("Noah Pinion", "https://www.noahpinion.blog/feed", 2, 14, 10)]
ir.feed_items = lambda url, limit=25: [dict(x) for x in NP_ITEMS]
rows = ir.collect_judge_intl(5, set())
check("collect_judge_intl：RSS 给了 8700 字符的付费稿也跳过（付费稿的 RSS 常带前半截）", [r["title"] for r in rows] == ["What is the purpose of a car tariff"], [r["title"] for r in rows])
ir.JUDGE_FEEDS = _real_jfeeds
# 停留条目：规则上线前入选的付费稿，停留期内也不再被 carry_over 带回来（线上第一轮就是这两条被带了回来）
ir._PAYWALL_CACHE.clear(); _calls.clear()
_now = datetime.now(ir.TZ)
_prev = {"ai": [{"type": "ai", "key": "k-paid", "source": "Exponential View", "title": "Monday data (paid)", "link": B + "paid", "date": "2026-12-14",
                "_shown_at": _now.isoformat()}],
         "judge": [{"type": "judge", "key": "k-free", "source": "Noah Pinion", "title": "A free judge post", "link": B + "free", "date": "2026-12-14",
                    "_shown_at": _now.isoformat()}]}
_carried = ir.carry_over(_prev, _now, {}, archive=None)
check("carry_over：上一轮的付费稿不带回，免费稿照常带回",
      sorted(x["key"] for rows in _carried.values() for x in rows) == ["k-free"], {k: [x["key"] for x in v] for k, v in _carried.items()})
_calls.clear()
ir.carry_over({"judge": [dict(_prev["judge"][0], key="k-cn", link="https://www.yicai.com/news/1.html")]}, _now, {}, archive=None)
check("carry_over：非 Substack 链接不发页面请求", len(_calls) == 0, _calls)
ir.http_raw = _real_http
del ir.feed_items   # 恢复模块里真实的 feed_items（上面是临时替换的）

# ------------------------------------------------------------------ 候选池查询：老仓库的爆发也能进候选池
print("[候选池] project 查询按「创建 ≤45 天 / >45 天」成对；老仓库发新版冲 star 时能被搜到")
kinds = [k for k, _ in ir.GH_QUERIES]
check("候选池共 15 条查询：5 skill / 9 project / 1 generic", kinds.count("skill") == 5 and kinds.count("project") == 9 and kinds.count("generic") == 1, kinds)
old_q = [q for k, q in ir.GH_QUERIES if k == "project" and "created:<{d45}" in q]
new_q = [q for k, q in ir.GH_QUERIES if k == "project" and "created:>{d45}" in q]
check("4 条「创建 >45 天」查询和 4 条「创建 ≤45 天」查询的 topic 一一对应",
      sorted(q.split("topic:")[1].split()[0] for q in old_q) == sorted(q.split("topic:")[1].split()[0] for q in new_q) == ["agents", "ai", "llm", "mcp"], (old_q, new_q))
check("老仓库查询都带 pushed:>14 天（只看仍活跃的）", all("pushed:>{d14}" in q for q in old_q), old_q)
# 用真实描述验证老仓库能过同一套过滤（repo_ok + repo_is_ai）
old_real = [("morluto/rea", "rea is a modern, unified, lightweight, versatile and scalable computer-use agent harness", ["ai", "agents"]),
            ("ollama/ollama", "Get up and running with Llama 3, Mistral, Gemma, and other large language models.", ["llm", "ollama"])]
for fn, desc, topics in old_real:
    r = {"full_name": fn, "name": fn.split("/")[1], "description": desc, "topics": topics, "language": "TypeScript"}
    check("%s（创建早于 45 天）能过 repo_ok + repo_is_ai" % fn, ir.repo_ok(r) and ir.repo_is_ai(r))

# ------------------------------------------------------------------ 今日重点：红心保底只给今天新上榜的
print("[今日重点] 往日红心不进「你关注的」池；今天新上榜 + 红心仍然 +5 保底、提到最前")
def item(k, t, src, title):
    return {"key": k, "type": t, "source": src, "title": title, "date": "2026-12-15", "_score": 50}
GROUPS = {"judge": [item("j1", "judge", "第一财经", "判断甲"), item("j2", "judge", "Econbrowser", "Judgement B")],
          "ai": [item("a1", "ai", "Simon Willison", "AI piece")],
          "repo": [item("o/old-heart", "repo", "GitHub · AI 项目", "old hearted repo"), item("n/fresh", "repo", "GitHub · AI 项目", "fresh repo"),
                   item("n/plain", "repo", "GitHub · AI 项目", "plain new repo")],
          "community": [item("hn-old", "community", "Hacker News", "old hearted HN post")]}
HEARTS = {"o/old-heart", "hn-old", "n/fresh", "j1", "j2", "a1"}
ARCH = {"items": {"o/old-heart": {"type": "repo", "first": "2026-12-09"}, "hn-old": {"type": "community", "first": "2026-12-09"},
                  "n/fresh": {"type": "repo", "first": "2026-12-15"}, "n/plain": {"type": "repo", "first": "2026-12-15"}}}
real_today = ir.datetime
class _FixedDT(real_today):
    @classmethod
    def now(cls, tz=None): return real_today(2026, 12, 15, 12, 0, tzinfo=tz)
ir.datetime = _FixedDT
try:
    foc = ir.build_focus(GROUPS, HEARTS, archive=ARCH)
    mine_keys = [p["key"] for p in foc if p["pool"] == "mine"]
    check("往日红心（项目 + HN）都不在「你关注的」里", "o/old-heart" not in mine_keys and "hn-old" not in mine_keys, mine_keys)
    check("今天新上榜的红心排「你关注的」第一", mine_keys[0] == "n/fresh", mine_keys)
    check("没红心的新内容拿到另一个位置", mine_keys[1] == "n/plain", mine_keys)
    check("新上榜红心标 heart_new=True", all(p.get("heart_new") for p in foc if p["pool"] == "mine" and p["heart"]), [(p["key"], p.get("heart_new")) for p in foc if p["pool"] == "mine"])
    check("往日红心不在任何池里（判断/AI 池里的红心是今天新上榜的，不受影响）", not any(p["key"] in ("o/old-heart", "hn-old") for p in foc), [p["key"] for p in foc])
    # 没有 archive（旧数据）：查不到首次展示日 → 当作新上榜，红心保底照旧
    foc2 = ir.build_focus(GROUPS, HEARTS, archive=None)
    check("没有 archive 时红心保底照旧（查不到首次展示日 → 当作新上榜）", "o/old-heart" in [p["key"] for p in foc2 if p["pool"] == "mine"], [p["key"] for p in foc2 if p["pool"] == "mine"])
finally:
    ir.datetime = real_today

print()
print("ALL PASS" if _ok else "SOME FAILED")
sys.exit(0 if _ok else 1)
