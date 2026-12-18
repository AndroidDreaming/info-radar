#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把服务器上的反馈数据拉回本机（红心 / 点击 / 已读 / 社区锚点），供本机迭代分析。

用法：
  python pull_feedback.py user@host                 # 默认远端目录 /opt/info-radar
  python pull_feedback.py user@host --remote /opt/info-radar --port 22

做什么：
  1. scp 拉取 远端 output/feedback.json、output/me.json、state.json 到本机 output/server/
  2. 把服务器的红心 + 点击合并进本机 output/feedback.json（服务器为准，本机补充）
  3. 把服务器 state.json 里的 anchors 合并进本机 state.json（社区线个性化不断档）
  4. 打印一份摘要：红心数、点击数、各设备同步状态
"""
import argparse, json, os, subprocess, sys, time

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "output")
SRV = os.path.join(OUT, "server")

def sh(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)
    if r.returncode != 0:
        raise RuntimeError(f"命令失败 {' '.join(cmd)}\n{r.stderr.strip()}")
    return r.stdout

def load(path, default):
    try: return json.load(open(path, encoding="utf-8"))
    except Exception: return default

def save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)

def main():
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8")
        except Exception: pass
    ap = argparse.ArgumentParser()
    ap.add_argument("host", help="user@host 或 host（使用默认 SSH 配置）")
    ap.add_argument("--remote", default="/opt/info-radar")
    ap.add_argument("--port", type=int, default=22)
    ap.add_argument("--dry", action="store_true", help="只拉取和打印，不合并进本机文件")
    a = ap.parse_args()
    os.makedirs(SRV, exist_ok=True)
    files = ["output/feedback.json", "output/me.json", "state.json"]
    common = ["-P", str(a.port)]
    for rel in files:
        dst = os.path.join(SRV, os.path.basename(rel))
        cmd = ["scp", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", *common, f"{a.host}:{a.remote}/{rel}", dst]
        try:
            sh(cmd); print(f"  拉取 {rel} ✓")
        except Exception as e:
            print(f"  拉取 {rel} ✗  {str(e).splitlines()[-1] if str(e) else e}")
    sf = load(os.path.join(SRV, "feedback.json"), {"clicks": {}, "hearts": []})
    sm = load(os.path.join(SRV, "me.json"), {})
    ss = load(os.path.join(SRV, "state.json"), {})
    lf_path = os.path.join(OUT, "feedback.json")
    lf = load(lf_path, {"clicks": {}, "hearts": []})
    if not isinstance(lf.get("clicks"), dict): lf["clicks"] = {}
    if not isinstance(lf.get("hearts"), list): lf["hearts"] = []
    print()
    print(f"服务器：红心 {len(sf.get('hearts', []))}，点击 {len(sf.get('clicks', {}))} 条目，设备 {len(sm)} 台，锚点 {len(ss.get('anchors', {}))} 段")
    for dev, d in sorted(sm.items(), key=lambda kv: -kv[1].get("updated", 0)):
        print(f"  {dev}: 红心 {len(d.get('hearts', []))} 已读 {len(d.get('read', []))}  更新 {time.strftime('%m-%d %H:%M', time.localtime(d.get('updated', 0)))}")
    # 合并（服务器为准，本机补充）
    hearts = list(dict.fromkeys(list(sf.get("hearts", [])) + list(lf.get("hearts", []))))
    clicks = dict(lf.get("clicks", {})); clicks.update(sf.get("clicks", {}))
    added_h = [h for h in hearts if h not in lf.get("hearts", [])]
    added_c = [k for k in clicks if k not in lf.get("clicks", {})]
    anchors = dict(lf.get("anchors", {})); anchors.update(ss.get("anchors", {}))
    print(f"合并后：红心 {len(hearts)}（新增 {len(added_h)}），点击 {len(clicks)} 条目（新增 {len(added_c)}），锚点 {len(anchors)} 段")
    if a.dry:
        print("(dry-run) 未写入本机文件"); return
    # 本机 state.json 合并 anchors
    st_path = os.path.join(BASE, "state.json")
    st = load(st_path, {"seen": {}, "shown": {}, "tracked": []})
    st.setdefault("anchors", {}).update(anchors)
    save(st_path, st)
    # 本机 feedback.json 合并
    lf["hearts"] = hearts; lf["clicks"] = clicks
    lf["server_synced"] = int(time.time())
    save(lf_path, lf)
    print("已写入本机 output/feedback.json 与 state.json")

if __name__ == "__main__":
    main()
