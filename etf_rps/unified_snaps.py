#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""看板 + 实盘信号判定共用的【同源截面 + 趋势分】单一真相源。

2026-12-15 建立。背景：历史日报归档曾读 engine_v2 的 rps_history.json
(旧池/滞后), 实时区读 kline_cache(113池/最新), 同一只票算出两套趋势分
(512690 归档缺位 vs 实时902.0)。修复后归档已改用 kline_cache 同源截面,
但实盘信号判定 rotation_live_signal.py 仍读 EV.load_snapshots()(旧池)。
本模块把「同源截面构建」与「统一趋势分算法」集中到一处, 两边只调用它,
从根上保证单一数据源, 杜绝再次分歧。

算法口径(与 build_rps.py 2026-12-15 已上线版本完全一致):
- 截面: kline_cache + codes(113只) 按交易日轴逐日切片, RPS 用收益率横截面分位
- rps 键为字符串('20'/'60'...), 与下游 .get('20') 用法一致
- 趋势分 = RPS20 × 连续强势天数 + RPS20 × 连续前10天数 × 0.5
- 连续强势/前10: 历史从 si-1 往前数, 当日 si 单独判断是否+1
  (不是把当日算进循环; 当日掉出前10时不重置历史连续, 如512690当日rank12仍保留t10=6)
"""
import os
from collections import Counter

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
CODES_JSON = os.path.join(DATA, 'codes.json')
KLINE_CACHE = os.path.join(DATA, 'kline_cache.json')
PERIODS = [3, 5, 10, 20, 50, 60, 120, 250]


def build_snapshots(klines=None, codes=None):
    """看板同源逐日RPS截面: kline_cache + codes 逐日切片, 正序(旧->新)。
    返回 [{date, rps:{code:{str(p):rps}}, px, ma20, high, open}]。"""
    import json
    if codes is None:
        codes = json.load(open(CODES_JSON, encoding='utf-8'))
    if klines is None:
        klines = json.load(open(KLINE_CACHE, encoding='utf-8'))
    cnt = Counter()
    for c in codes:
        for b in klines.get(c, []):
            cnt[b['d']] += 1
    dates = sorted(d for d, n in cnt.items() if n >= len(codes) * 0.6)
    bars = {c: {b['d']: b for b in klines.get(c, [])} for c in codes}
    close = {c: [bars[c].get(d, {}).get('c') for d in dates] for c in codes}
    snaps = []
    for di, d in enumerate(dates):
        rets = {c: {} for c in codes}
        for c in codes:
            cur = close[c][di]
            if cur is None:
                continue
            for p in PERIODS:
                if di - p >= 0 and close[c][di - p]:
                    rets[c][p] = (cur / close[c][di - p] - 1) * 100
        rps = {c: {} for c in codes}
        for p in PERIODS:
            valid = [(c, rets[c][p]) for c in codes if p in rets[c]]
            valid.sort(key=lambda x: x[1], reverse=True)
            n = len(valid)
            for i, (c, _) in enumerate(valid):
                rps[c][str(p)] = round(100.0 * (n - 1 - i) / max(n - 1, 1), 1)
        px = {c: close[c][di] for c in codes if close[c][di] is not None}
        ma20 = {}
        for c in codes:
            if di >= 19:
                window = close[c][di - 19:di + 1]
                if all(x is not None for x in window):
                    ma20[c] = sum(window) / 20
        snaps.append({'date': d, 'rps': rps, 'px': px, 'ma20': ma20,
                      'high': {c: bars[c].get(d, {}).get('h', px.get(c, 0)) for c in codes if c in px},
                      'open': {c: bars[c].get(d, {}).get('o', px.get(c, 0)) for c in codes if c in px}})
    return snaps


def precompute_trend(snapshots):
    """统一口径趋势分 + top5/top10/每日名次, 与 build_rps 归档段完全一致。
    返回 (top5, top10, order_by_day, trend)。trend[i][c] = 趋势分。"""
    top5, top10, order_by_day = [], [], []
    for snap in snapshots:
        order = sorted(snap['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)
        order_by_day.append(order)
        top5.append(set(c for c, _v in order[:5]))
        top10.append(set(c for c, _v in order[:10]))
    day_rank = [{c: i + 1 for i, (c, _v) in enumerate(order)} for order in order_by_day]
    trend = []
    for i, snap in enumerate(snapshots):
        td = {}
        for c, rv in snap['rps'].items():
            r20 = rv.get('20', 0)
            # 历史从 i-1 往前, 当日单独判断(2026-12-15 统一口径)
            st = 0
            for j in range(i - 1, -1, -1):
                if snapshots[j]['rps'].get(c, {}).get('20', 0) >= 90:
                    st += 1
                else:
                    break
            t10 = 0
            for j in range(i - 1, -1, -1):
                if day_rank[j].get(c, 999) <= 10:
                    t10 += 1
                else:
                    break
            if r20 >= 90:
                st += 1
            if day_rank[i].get(c, 999) <= 10:
                t10 += 1
            td[c] = round(r20 * st + r20 * t10 * 0.5, 1)
        trend.append(td)
    return top5, top10, order_by_day, trend
