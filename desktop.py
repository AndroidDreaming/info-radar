#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Info Radar 桌面版启动器。

双击运行后：
  1. 把种子数据（翻译缓存、star 快照、首屏内容）释放到 exe 旁的 data/（只在首次或版本更新时）
  2. 找一个空闲端口，启动 serve.py（只监听 127.0.0.1，无需口令）
  3. 自动打开浏览器
  4. 后台线程定时采集：启动时若无 data.json 就先跑一次；之后每 12 小时
  5. 关掉这个窗口 = 退出

环境变量：IR_PORT（默认自动）、IR_NO_BROWSER=1（不自动开浏览器）、IR_DATA（数据目录）
"""
import json, os, shutil, socket, subprocess, sys, threading, time, webbrowser
from datetime import datetime
from pathlib import Path

for s in (sys.stdout, sys.stderr):
    try: s.reconfigure(encoding="utf-8")
    except Exception: pass

from paths import RES, DATA, OUT, seed

RES = Path(RES); DATA = Path(DATA); OUT = Path(OUT)
VERSION = "1.0.2"
SEED_FILES = ["enrich_cache.json", "star_snapshot.json", "state.json"]   # 可覆盖更新的种子
SEED_OUTPUT = ["data.json", "feed.xml", "report.md"]                      # 首屏内容

def log(msg): print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)

def release_seed():
    """首次运行或版本变化时，把种子数据放到 data/。用户已有的 state/快照不覆盖。"""
    marker = Path(DATA) / ".seeded_version"
    ver = marker.read_text(encoding="utf-8").strip() if marker.exists() else ""
    if ver == VERSION:
        return False
    n = 0
    for name in SEED_FILES:
        src = seed(name)
        dst = Path(DATA) / name
        if not src: continue
        # state.json / star_snapshot.json 是用户的运行数据：已存在就不覆盖
        if dst.exists() and name in ("state.json", "star_snapshot.json"):
            continue
        shutil.copy2(src, dst); n += 1
    for name in SEED_OUTPUT:
        src = seed(name)
        dst = OUT / name
        if src and not dst.exists():
            shutil.copy2(src, dst); n += 1
    marker.write_text(VERSION, encoding="utf-8")
    if n: log(f"释放种子文件 {n} 个")
    return n > 0

def free_port(start=8788, tries=20):
    """找一个真正空闲的端口。Windows 上 0.0.0.0 和 127.0.0.1 可以分别绑定，
    所以必须用 SO_EXCLUSIVEADDRUSE 探测，否则会和已在监听 0.0.0.0 的服务撞车。"""
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                s.bind(("0.0.0.0", p)); return p
            except OSError: continue
    return start

_COLLECT_LOCK = threading.Lock()

def run_collect():
    """跑一次采集。同一时间只允许一个采集在跑；失败不致命。"""
    if not _COLLECT_LOCK.acquire(blocking=False):
        log("已有采集在跑，跳过")
        return True
    try:
        sys.argv = ["info_radar.py"]
        if os.path.isdir(RES):
            os.chdir(RES)
        import importlib, importlib.util
        spec = importlib.util.spec_from_file_location("ir", os.path.join(RES, "info_radar.py")) if os.path.isfile(os.path.join(RES, "info_radar.py")) else None
        if spec:
            ir = importlib.util.module_from_spec(spec); spec.loader.exec_module(ir)
        else:
            import info_radar as ir
        ir.main()
        (DATA / ".last_collect").write_text(str(time.time()))
        return True
    except SystemExit as e:
        return e.code in (None, 0)
    except Exception as e:
        log(f"采集出错：{type(e).__name__}: {e}")
        return False
    finally:
        _COLLECT_LOCK.release()

def scheduler():
    """每 12 小时采集一次。"""
    while True:
        try:
            nxt = Path(DATA) / ".last_collect"
            last = float(nxt.read_text()) if nxt.exists() else 0
            if time.time() - last > 12 * 3600:
                log("开始采集（约 5–10 分钟）...")
                t0 = time.time()
                ok = run_collect()
                if ok:
                    log(f"采集完成，用时 {int(time.time() - t0)}s")
                else:
                    log("采集失败，1 小时后重试")
                    time.sleep(3600); continue
        except Exception as e:
            log(f"调度异常：{e}")
        time.sleep(600)

# 启动网络自检：并发探几个关键域名，告诉用户哪些源访问不了、影响什么
NET_CHECKS = [
    ("api.github.com",   "GitHub（项目与 Skill 栏目）"),
    ("hn.algolia.com",   "Hacker News（社区风向）"),
    ("www.qbitai.com",   "量子位（中文 AI）"),
    ("www.ft.com",       "FT（经济金融·国外）"),
    ("www.economist.com","Economist（经济金融·国外）"),
    ("www.yicai.com",    "第一财经（经济金融·国内）"),
    ("www.gov.cn",       "国务院（政策文件）"),
]

def net_check():
    import urllib.request, ssl
    from concurrent.futures import ThreadPoolExecutor
    def probe(host):
        """HTTP 4xx/5xx 也算可达（服务器回应了）；只有超时、拒绝连接、DNS 失败算不可达。"""
        try:
            req = urllib.request.Request(f"https://{host}/", method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=5): pass
            return host, True
        except urllib.error.HTTPError:
            return host, True
        except Exception:
            return host, False
    with ThreadPoolExecutor(max_workers=len(NET_CHECKS)) as ex:
        res = dict(ex.map(lambda hc: probe(hc[0]), NET_CHECKS))
    dead = [(h, label) for h, label in NET_CHECKS if not res.get(h, False)]
    if not dead:
        log("网络自检：全部来源可达 ✓")
        return
    log(f"网络自检：{len(dead)}/{len(NET_CHECKS)} 个来源不可达 —")
    for h, label in dead:
        log(f"    ✗ {h:22s} 影响：{label}")
    intl = any(h in ("www.ft.com", "www.economist.com", "api.github.com", "hn.algolia.com") for h, _ in dead)
    if intl:
        log("  这些站点在国内需要代理才能访问。程序会自动使用系统代理；")
        log("  如果没挂代理，相关栏目会少几条，其余栏目正常。不通的源会自动冷却 6 小时，不会拖慢采集。")

def lan_ip():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: s.connect(("8.8.8.8", 80)); return s.getsockname()[0]
    except Exception: return ""
    finally: s.close()

def main():
    lan = "--lan" in sys.argv
    port = int(os.environ.get("IR_PORT") or 0) or free_port()
    os.environ["IR_PORT"] = str(port)
    os.environ["IR_BIND"] = "0.0.0.0" if lan else "127.0.0.1"
    os.environ.pop("IR_PASSWORD", None)
    url = f"http://127.0.0.1:{port}/"

    print("=" * 56)
    print(f"  Info Radar 桌面版 {VERSION}")
    print(f"  数据目录：{DATA}")
    print(f"  地址：{url}")
    if lan:
        ip = lan_ip()
        print(f"  局域网：http://{ip}:{port}/  （同一 Wi-Fi 的手机可访问，无口令）")
    else:
        print("  仅本机可访问。要给手机访问，请用  InfoRadar.exe --lan")
    print("  关闭此窗口即退出")
    print("=" * 56)

    release_seed()
    need_first = not (OUT / "data.json").exists()
    if not need_first:
        threading.Thread(target=net_check, daemon=True).start()
    else:
        net_check()
    # 先把 Web 服务拉起来（首屏可以是种子内容），采集在后台跑
    threading.Thread(target=scheduler, daemon=True).start()
    if need_first:
        threading.Thread(target=run_collect, daemon=True).start()

    if os.environ.get("IR_NO_BROWSER") != "1":
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    # serve.py 在 import 时读 IR_PORT / IR_BIND / IR_PASSWORD，上面已设好环境变量
    import serve
    from serve import S, H
    bind = "0.0.0.0" if lan else "127.0.0.1"
    with S((bind, port), H) as srv:
        srv.serve_forever()

if __name__ == "__main__":
    main()
