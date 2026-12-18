#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一路径：程序资源（只读）与用户数据（可写）分开。

  * 开发态：两者都在仓库目录
  * 打包态（PyInstaller）：资源在 _MEIPASS；用户数据在 exe 同目录的 data/

用户数据目录也可用环境变量 IR_DATA 覆盖。
"""
import os, sys

def _frozen() -> bool:
    return getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")

# 程序资源：web/、种子数据（首启时复制到用户目录）
if _frozen():
    RES = sys._MEIPASS
else:
    RES = os.path.dirname(os.path.abspath(__file__))

# 用户数据：state.json / star_snapshot.json / enrich_cache.json / output/
_env = os.environ.get("IR_DATA", "").strip()
if _env:
    DATA = os.path.abspath(_env)
elif _frozen():
    DATA = os.path.join(os.path.dirname(sys.executable), "data")
else:
    DATA = RES

os.makedirs(DATA, exist_ok=True)
OUT = os.path.join(DATA, "output")
STATE = os.path.join(DATA, "state.json")
SNAP = os.path.join(DATA, "star_snapshot.json")
ENRICH = os.path.join(DATA, "enrich_cache.json")
ARCHIVE = os.path.join(DATA, "archive.json")   # 往期归档：所有曾入选的条目，按首次展示日
os.makedirs(OUT, exist_ok=True)

def seed(name: str) -> str:
    """种子文件路径（打包后在 _MEIPASS/seed/，开发态在仓库目录）。不存在返回空串。"""
    cands = [os.path.join(RES, "seed", name)] if _frozen() else [os.path.join(RES, name)]
    for c in cands:
        if os.path.isfile(c): return c
    return ""
