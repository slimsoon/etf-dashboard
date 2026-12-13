#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用当前 rps_history.json 快照重跑两个 replay 缓存, 消除缓存与快照不同步。
备份原缓存到 _backup_replay_YYYYMMDD_HHMMSS/ 后落盘。不改数据源/快照/看板HTML。
"""
import os, sys, json, shutil, datetime
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import engine_v2 as ev

DATA = os.path.join(BASE, 'data')
CODES = json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8'))
NAMES = json.load(open(os.path.join(DATA, 'etf_names_verified.json'), encoding='utf-8'))
snaps = json.load(open(os.path.join(DATA, 'rps_history.json'), encoding='utf-8'))
print(f'[snaps] {len(snaps)}天 {snaps[0]["date"]}->{snaps[-1]["date"]}', flush=True)

td = ev.precompute_trend(snaps)
eqw = ev.build_eqweight(snaps)

# 备份
stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
bak = os.path.join(BASE, f'_backup_replay_{stamp}')
os.makedirs(bak, exist_ok=True)
targets = [('replay_cache.json', 0, 15.0),
           ('replay_gap_cache.json', ev.GAP_LIMIT, 15.0)]
for fname, _, _ in targets:
    p = os.path.join(DATA, fname)
    if os.path.exists(p):
        shutil.copy2(p, os.path.join(bak, fname))
print(f'[backup] {bak}', flush=True)

for fname, gap, r10 in targets:
    rp = ev.build_replay(snaps, NAMES, CODES, gap_limit=gap, trend_data=td,
                         run10_limit=r10, save=False)
    rp['eqWeight'] = eqw['curve']
    p = os.path.join(DATA, fname)
    old = json.load(open(p, encoding='utf-8'))
    json.dump(rp, open(p, 'w', encoding='utf-8'), ensure_ascii=False)
    print(f'[{fname}] {old["cumulative"]}%/{old["rounds"]}轮 -> {rp["cumulative"]}%/{rp["rounds"]}轮 | '
          f'回撤{old["maxDrawdown"]}->{rp["maxDrawdown"]} | run10拦截{rp.get("run10BlockedCount")}次', flush=True)
print('[done]', flush=True)
