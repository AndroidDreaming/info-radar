# -*- coding: utf-8 -*-
"""打包 Info Radar 桌面版（Windows）。

用法：python build.py
产物：dist/InfoRadar/ 整个文件夹（发给对方，双击 InfoRadar.exe 即可）
"""
import json, os, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
SEED = ROOT / "build-seed"
NAME = "InfoRadar"

def merge_json_into(dst_name, src_path, keys):
    """把本机最新数据合并进种子文件（本机为准，保留种子里已有的其他键）。"""
    dst = SEED / dst_name
    d = json.loads(dst.read_text(encoding="utf-8")) if dst.exists() else {}
    s = json.loads(Path(src_path).read_text(encoding="utf-8")) if Path(src_path).exists() else {}
    for k in keys:
        if k in s: d[k] = s[k]
    dst.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return d

def prepare_seed():
    SEED.mkdir(exist_ok=True)
    # 翻译缓存：本机最新为准（别人拿到的包第一天就少「待翻译」）
    e = merge_json_into("enrich_cache.json", ROOT / "enrich_cache.json", ["tr", "summary"])
    # star 快照：本机最新为准（GitHub 栏目第一天的基线就准）
    merge_json_into("star_snapshot.json", ROOT / "star_snapshot.json", ["_hist"])
    # state：只给 tracked 列表，不带走本机的 anchors / shown / seen
    st = json.loads((ROOT / "state.json").read_text(encoding="utf-8"))
    (SEED / "state.json").write_text(json.dumps({"tracked": st.get("tracked", []), "seen": {}, "shown": {}, "anchors": {}}, ensure_ascii=False, indent=1), encoding="utf-8")
    # 首屏内容：本机当前的 output
    for f in ("data.json", "feed.xml", "report.md"):
        src = ROOT / "output" / f
        if src.exists(): shutil.copy2(src, SEED / f)
    if not (SEED / "icon.png").exists():
        shutil.copy2(ROOT / "web" / "icons" / "favicon.png", SEED / "icon.png")
    print(f"种子：译文 {len(e.get('tr', {}))} 条，项目总结 {len(e.get('summary', {}))} 个，追踪仓库 {len(st.get('tracked', []))} 个")

for s in (sys.stdout, sys.stderr):
    try: s.reconfigure(encoding="utf-8")
    except Exception: pass

prepare_seed()

# 清理旧产物
for d in (DIST, BUILD):
    if d.exists(): shutil.rmtree(d, ignore_errors=True)

sep = ";" if os.name == "nt" else ":"
cmd = [
    sys.executable, "-m", "PyInstaller",
    "--noconfirm", "--clean",
    "--name", NAME,
    "--onedir", "--console",
    "--icon", str(ROOT / "web" / "icons" / "favicon.png"),
    "--add-data", f"{ROOT / 'web'}{sep}web",
    "--add-data", f"{ROOT / 'build-seed'}{sep}seed",
    "--hidden-import", "paths",
    "--hidden-import", "info_radar",
    "--hidden-import", "serve",
    "--collect-submodules", "importlib.util",
    str(ROOT / "desktop.py"),
]
print(" ".join(cmd))
r = subprocess.run(cmd, cwd=ROOT)
if r.returncode != 0:
    sys.exit(r.returncode)

# 附带一份说明
readme = DIST / NAME / "使用说明.txt"
readme.write_text("""Info Radar 桌面版
================

怎么用
  1. 双击 InfoRadar.exe
  2. 会弹出一个黑色窗口（这是程序本体，不要关），然后浏览器自动打开
  3. 关掉黑色窗口 = 退出程序

数据在哪
  都在这个文件夹的 data\\ 里。换电脑时把 data\\ 一起拷走就行。

第一次打开
  自带了一份内容，可以直接看。程序会在后台开始采集，5–10 分钟后刷新页面就是最新的。
  GitHub 栏目的「24 小时 star 涨幅」需要攒一天数据才准确，第一天显示「约 N 小时」。

网络
  需要能访问 GitHub、Hacker News 和各新闻源。国内网络如果访问 GitHub 慢，采集时间会长一些。
  如果电脑设了系统代理，程序会自动使用。

手机访问（可选）
  默认只有这台电脑能打开。想让同一 Wi-Fi 下的手机也能看：
  在这个文件夹的地址栏输入 cmd 回车，然后执行   InfoRadar.exe --lan
  窗口里会显示局域网地址，手机浏览器打开即可。注意：没有口令，同一 Wi-Fi 的人都能看。

端口
  默认 8788，被占用时自动往后找。
""", encoding="utf-8")
print(f"\n完成：{DIST / NAME}\\")
print("把这个文件夹整个压缩发给别人即可。")
