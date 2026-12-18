#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把人工翻译 / 项目总结导入 enrich_cache.json（与 info_radar.py 的哈希规则一致）。

用法：python apply_translations.py translations.json
{
  "tr": [ {"src": "原文(标题或摘要，必须与 data.json 中完全一致)", "zh": "译文", "field": "title|desc"(可选)} ],
  "summary": [ {"key": "owner/repo", "title_zh": "", "desc_zh": "", "what": "", "can": "", "effect": ""} ]
}
"""
import json, os, sys, importlib.util
BASE = os.path.dirname(os.path.abspath(__file__))  # 仅用于定位 info_radar.py
spec = importlib.util.spec_from_file_location("ir", os.path.join(BASE, "info_radar.py"))
ir = importlib.util.module_from_spec(spec); spec.loader.exec_module(ir)

def apply_payload(payload):
    """接收 dict（含 tr / summary），写入 enrich_cache；返回 (n_title, n_desc, n_summary, unmatched_list)。"""
    if not isinstance(payload, dict): raise ValueError("payload must be a dict")
    enrich = ir.load_enrich()
    cur = ir.read_json(os.path.join(ir.OUT, "data.json"), {"groups": {}})
    flat = [x for rows in cur.get("groups", {}).values() for x in rows]
    titles = {x.get("title") for x in flat if x.get("title")}
    descs = {x.get("desc") for x in flat if x.get("desc")}
    n_t = n_d = 0; miss = []
    for t in payload.get("tr", []) or []:
        if not isinstance(t, dict): continue
        src, zh = (t.get("src") or "").strip(), (t.get("zh") or "").strip()
        if not src or not zh: continue
        fld = (t.get("field") or "").strip().lower()
        if fld in ("title", "desc"):
            pool = titles if fld == "title" else descs
            if src not in pool:
                # 显式指定 field 却在当前页面找不到原文 → 大概率是配错了条目，拒绝入库
                miss.append(f"[拒绝] 指定 field={fld} 但当前页面无此原文: " + src[:70])
                continue
            enrich["tr"][ir.hkey(fld[0], src)] = zh
            if fld == "title": n_t += 1
            else: n_d += 1
            continue
        in_t, in_d = src in titles, src in descs
        if in_t: enrich["tr"][ir.hkey("t", src)] = zh; n_t += 1
        if in_d: enrich["tr"][ir.hkey("d", src)] = zh; n_d += 1
        if not (in_t or in_d):
            # 原文不在当前页面里：按「像标题 / 像正文」自动归档，并如实报告
            k = "t" if len(src) <= 140 and "\n" not in src and " ‖ " not in src else "d"
            enrich["tr"][ir.hkey(k, src)] = zh
            if k == "t": n_t += 1
            else: n_d += 1
            miss.append("[已按" + k + "入库，但当前页面无此原文] " + src[:70])
    repos = {x["key"]: x for x in flat if x.get("type") == "repo"}
    n_s = 0
    for s in payload.get("summary", []) or []:
        if not isinstance(s, dict): continue
        x = repos.get(s.get("key"))
        if not x:
            miss.append("[skip] 当前 data.json 中无此仓库: " + str(s.get("key")))
            continue
        enrich["summary"][ir.hkey("s", x["key"], x.get("desc", ""))] = {
            "title_zh": s.get("title_zh", ""), "desc_zh": s.get("desc_zh", ""),
            "what": s.get("what", ""), "can": s.get("can", ""), "effect": s.get("effect", "")}
        n_s += 1
    ir.save_enrich(enrich)
    return n_t, n_d, n_s, miss

def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(BASE, "translations.json")
    payload = ir.read_json(path, {"tr": [], "summary": []})
    n_t, n_d, n_s, miss = apply_payload(payload)
    print(f"导入：标题译文 {n_t}，摘要译文 {n_d}，项目总结 {n_s}")
    for m in miss: print("  " + m)
    if n_t or n_d or n_s:
        print("页面重生成：" + ("✓" if ir.regenerate_outputs() else "✗ data.json 不存在"))

if __name__ == "__main__":
    main()
