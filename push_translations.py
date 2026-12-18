#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本机 translations.json 推送到服务器（部署到服务器后使用）。

用法：
  python push_translations.py https://radar.example.com            # 口令从 IR_PASSWORD 环境变量读
  python push_translations.py https://radar.example.com --pw XXXX  # 或命令行给（会留在 shell 历史里，不推荐）
  python push_translations.py https://radar.example.com --file my.json

流程：POST /login 取 Cookie → POST /admin/translations（服务器导入并立即重生成页面）→ 退出登录。
"""
import argparse, http.cookiejar, json, os, sys, urllib.parse, urllib.request

def main():
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8")
        except Exception: pass
    ap = argparse.ArgumentParser()
    ap.add_argument("base", help="https://你的域名")
    ap.add_argument("--file", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "translations.json"))
    ap.add_argument("--pw", default=os.environ.get("IR_PASSWORD", ""))
    a = ap.parse_args()
    base = a.base.rstrip("/")
    if not a.pw:
        ap.error("需要口令：--pw 或环境变量 IR_PASSWORD")
    payload = json.load(open(a.file, encoding="utf-8"))
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    def post(path, data, ctype):
        r = urllib.request.Request(base + path, data=data, headers={"Content-Type": ctype})
        with op.open(r, timeout=120) as resp: return resp.status, resp.read()

    try:
        st, _ = post("/login", urllib.parse.urlencode({"pw": a.pw}).encode(), "application/x-www-form-urlencoded")
    except urllib.error.HTTPError as e:
        sys.exit(f"登录失败：HTTP {e.code}（口令错误或被限速）")
    try:
        st, body = post("/admin/translations", json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json")
    except urllib.error.HTTPError as e:
        sys.exit(f"推送失败：HTTP {e.code} {e.read().decode('utf-8', 'replace')[:200]}")
    res = json.loads(body.decode("utf-8"))
    print(f"服务器已导入：标题译文 {res.get('title')}，摘要译文 {res.get('desc')}，项目总结 {res.get('summary')}；页面重生成：{res.get('regenerated')}")
    for m in res.get("unmatched", []): print("  " + m)
    try:
        with op.open(urllib.request.Request(base + "/logout"), timeout=15): pass
    except Exception: pass

if __name__ == "__main__":
    main()
