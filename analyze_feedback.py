#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分析你的红心/点击：你到底在看什么、哪些来源在产出你关心的东西、哪些从没被点过。

用法：python analyze_feedback.py            # 读 output/feedback.json + output/data.json + state.json.anchors
输出：终端摘要 + output/feedback_report.json（供我（助手）读，调整来源与权重）
"""
import json, os, sys, time, importlib.util
from collections import Counter

BASE = os.path.dirname(os.path.abspath(__file__))  # 仅用于定位 info_radar.py
OUT = os.path.join(BASE, "output")
spec = importlib.util.spec_from_file_location("ir", os.path.join(BASE, "info_radar.py"))
ir = importlib.util.module_from_spec(spec); spec.loader.exec_module(ir)

def load(p, d):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return d

def main():
    sys.stdout.reconfigure(encoding="utf-8")
    fb = load(os.path.join(OUT, "feedback.json"), {"clicks": {}, "hearts": [], "log": []})
    data = load(os.path.join(OUT, "data.json"), {"groups": {}})
    st = load(os.path.join(BASE, "state.json"), {})
    idx = {r["key"]: r for rows in data.get("groups", {}).values() for r in rows}
    # 红心/点击的条目可能已滚出页面：用 anchors 里保存的文本补
    anchors = st.get("anchors", {})
    hearts, clicks = fb.get("hearts", []), fb.get("clicks", {})
    log = fb.get("log", [])
    # 时间序列：按天统计活动
    by_day = Counter(time.strftime("%Y-%m-%d", time.localtime(e["ts"])) for e in log if e.get("kind") in ("click", "heart"))
    # 最近 14 天的点击 key（从 log 取，带时间）
    recent = [e for e in log if e.get("kind") == "click"][-40:]
    print("=== 反馈总览 ===")
    print(f"红心 {len(hearts)}  点击条目 {len(clicks)}  事件 {len(log)}  锚点 {len(anchors)}")
    print("活跃日期:", ", ".join(f"{d}({n})" for d, n in sorted(by_day.items())[-10:]) or "无")
    print()
    print("=== 红心（你明确关注的） ===")
    for k in hearts:
        r = idx.get(k)
        if r:
            t = r.get("title_zh") or (r.get("summary") or {}).get("title_zh") or r["title"]
            print(f"  [{r['type']}/{r['source']}] {t[:70]}")
        else:
            print(f"  [已滚出页面] {k[:70]}  锚点: {(anchors.get(k) or '')[:60]}")
    print()
    print("=== 点击（按次数） ===")
    for k, n in sorted(clicks.items(), key=lambda kv: -kv[1])[:20]:
        r = idx.get(k)
        t = (r.get("title_zh") or r["title"])[:60] if r else "(已滚出页面)"
        src = f"{r['type']}/{r['source']}" if r else "?"
        print(f"  {n}×  [{src}] {t}")
    print()
    # 来源效率：每个来源展示多少 / 被点多少
    shown = Counter(r["source"] for rows in data.get("groups", {}).values() for r in rows)
    clicked_src = Counter(idx[k]["source"] for k in clicks if k in idx)
    hearted_src = Counter(idx[k]["source"] for k in hearts if k in idx)
    print("=== 来源效率（当前页面：展示 / 被点击 / 被红心） ===")
    for src, n in shown.most_common():
        print(f"  {src:28s} 展示 {n:2d}  点击 {clicked_src[src]:2d}  红心 {hearted_src[src]:2d}")
    # 主题分布：按 type
    print()
    print("=== 按栏目 ===")
    for tp in ("repo", "community", "ai", "policy", "judge"):
        s = sum(1 for rows in data.get("groups", {}).values() for r in rows if r["type"] == tp)
        c = sum(1 for k in clicks if k in idx and idx[k]["type"] == tp)
        h = sum(1 for k in hearts if k in idx and idx[k]["type"] == tp)
        print(f"  {tp:10s} 展示 {s:2d}  点击 {c:2d}  红心 {h:2d}")
    # 概念标签：用社区线的标签器给红心/点击文本打标
    tag_h, tag_c = Counter(), Counter()
    for k in hearts:
        r = idx.get(k)
        if r and r.get("type") != "policy":
            for t in ir.concept_tags(ir.anchor_text(r)): tag_h[t] += 1
    for k in clicks:
        r = idx.get(k)
        if r and r.get("type") != "policy":
            for t in ir.concept_tags(ir.anchor_text(r)): tag_c[t] += 1
    print()
    print("=== 概念标签（红心 / 点击） ===")
    for t in sorted(set(tag_h) | set(tag_c), key=lambda t: -(tag_h[t] * 3 + tag_c[t])):
        print(f"  {t:14s} 红心 {tag_h[t]:2d}  点击 {tag_c[t]:2d}")
    rep = {"generated": int(time.time()), "hearts": len(hearts), "clicks": len(clicks), "log": len(log),
           "heart_keys": hearts, "click_counts": clicks,
           "heart_items": [{"key": k, "type": idx[k]["type"], "source": idx[k]["source"],
                            "title": idx[k].get("title_zh") or (idx[k].get("summary") or {}).get("title_zh") or idx[k]["title"],
                            "link": idx[k]["link"]} for k in hearts if k in idx],
           "heart_anchors_missing": [k for k in hearts if k not in idx],
           "tags_heart": tag_h, "tags_click": tag_c,
           "source_shown": shown, "source_clicked": clicked_src, "source_hearted": hearted_src,
           "active_days": by_day}
    json.dump(rep, open(os.path.join(OUT, "feedback_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n已写 output/feedback_report.json")

if __name__ == "__main__":
    main()
