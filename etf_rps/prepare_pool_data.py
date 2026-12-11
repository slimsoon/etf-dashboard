#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""换池数据准备：把新池缺失的 K 线/净值补进现役文件（用 engine_v2 原生方法，同源同口径）。
- K 线：新池中不在 kline_long.json 的代码，用 fetch_tencent+fetch_sina+merge_klines 抓取合并。
- 净值：nav_all.json 合并 nav_new.json。
不写 codes.json（那是 refresh_pool.py --apply 的职责）。
"""
import json, os, sys, time
BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)
import engine_v2 as E

audit = json.load(open(os.path.join(DATA, 'pool_rebuild_audit.json'), encoding='utf-8'))
new = audit['finalCodes']

# ---- K 线 ----
kl_path = os.path.join(DATA, 'kline_long.json')
kl = json.load(open(kl_path, encoding='utf-8'))
todo = [c for c in new if c not in kl or not kl[c] or len(kl[c]) < 250]
print(f'新池 {len(new)} 只，缺K线/不足250根 {len(todo)} 只: {todo}', flush=True)
for i, c in enumerate(todo, 1):
    try:
        tx = E.fetch_tencent(c, limit=700)
    except Exception as e:
        tx = []
        print(f'  {c} tencent FAIL {str(e)[:50]}', flush=True)
    try:
        sn = E.fetch_sina(c, datalen=700)
    except Exception as e:
        sn = []
        print(f'  {c} sina FAIL {str(e)[:50]}', flush=True)
    merged = E.merge_klines(tx, sn)
    if len(merged) >= 250:
        kl[c] = merged
        print(f'  {c} OK bars={len(merged)} {merged[0]["d"]}->{merged[-1]["d"]}', flush=True)
    else:
        print(f'  {c} MERGE FAIL tx={len(tx)} sina={len(sn)} merged={len(merged)}', flush=True)
    time.sleep(0.2)
json.dump(kl, open(kl_path, 'w', encoding='utf-8'), ensure_ascii=False)
print(f'kline_long.json 现有 {len(kl)} 只', flush=True)

# ---- 净值 ----
nav_path = os.path.join(DATA, 'nav_all.json')
nav = json.load(open(nav_path, encoding='utf-8'))
nav_new_path = os.path.join(DATA, 'nav_new.json')
if os.path.exists(nav_new_path):
    nav_new = json.load(open(nav_new_path, encoding='utf-8'))
    before = len([k for k, v in nav.items() if v])
    for c, v in nav_new.items():
        if v and not nav.get(c):
            nav[c] = v
    after = len([k for k, v in nav.items() if v])
    json.dump(nav, open(nav_path, 'w', encoding='utf-8'), ensure_ascii=False)
    print(f'nav_all.json 净值覆盖 {before} -> {after} 只 (+{after-before})', flush=True)

# 覆盖校验
missing_kl = [c for c in new if c not in kl or not kl[c]]
missing_nav = [c for c in new if not nav.get(c)]
print(f'\n换池后覆盖校验: 缺K线 {len(missing_kl)} {missing_kl} | 缺净值 {len(missing_nav)} {missing_nav}', flush=True)
