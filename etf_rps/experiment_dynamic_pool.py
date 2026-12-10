#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对照实验：固定池 vs 按活跃度动态换池。
活跃度=近20日成交额(收盘价×成交量)代理；换池时只用当时可得数据，避免未来函数。
注意：本实验只能在现有196只池内做“动态子集”近似，全市场新发ETF不在数据内。"""
import json, os, sys, statistics

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)
from engine_v2 import precompute_trend, build_replay

CODES = json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8'))
KL = json.load(open(os.path.join(DATA, 'kline_long.json'), encoding='utf-8'))
SNAP0 = json.load(open(os.path.join(DATA, 'rps_history.json'), encoding='utf-8'))
NAMES = {r['code']: r['tencent'] for r in
         json.load(open(os.path.join(DATA, 'etf_names_verified.json'), encoding='utf-8'))['rows']}
PERIODS = [3, 5, 10, 20, 50, 60, 120, 250]
SAFE = '511880'  # 货币ETF不参与活跃度排名，但永远保留以便空仓停泊

# 预索引
series = {}
for c in CODES:
    kl = sorted(KL.get(c, []), key=lambda x: x['d'])
    if kl:
        series[c] = {
            'idx': {x['d']: i for i, x in enumerate(kl)},
            'close': [x['c'] for x in kl],
            'amt': [x['c'] * x.get('v', 0) for x in kl],
        }
DATES = [s['date'] for s in SNAP0]


def activity_rank(date, lookback=20):
    """截至 date 的近 lookback 日平均成交额排名（仅用当日及以前数据）"""
    scores = []
    for c in CODES:
        if c == SAFE or c not in series:
            continue
        s = series[c]
        i = s['idx'].get(date)
        if i is None or i < lookback - 1:
            continue
        a = sum(s['amt'][i - lookback + 1:i + 1]) / lookback
        if a > 0:
            scores.append((c, a))
    scores.sort(key=lambda x: x[1], reverse=True)
    return [c for c, _ in scores]


def build_dynamic_snapshots(top_n, freq):
    """freq=20 每月换池; freq=1 每日换池。换池日按截至当日成交额排名，下一日生效。"""
    active = None
    out = []
    for di, date in enumerate(DATES):
        if active is None or (di % freq == 0):
            ranked = activity_rank(date)
            active = set(ranked[:top_n]) | {SAFE}
        s = SNAP0[di]
        rets = {}
        for c in active:
            if c not in series:
                continue
            se = series[c]
            i = se['idx'].get(date)
            if i is None:
                continue
            r = {}
            for p in PERIODS:
                if i > p and se['close'][i - p] > 0:
                    r[str(p)] = (se['close'][i] / se['close'][i - p] - 1) * 100
            if r:
                rets[c] = r
        rps = {}
        for p in PERIODS:
            k = str(p)
            valid = sorted(((c, v[k]) for c, v in rets.items() if k in v),
                           key=lambda x: x[1], reverse=True)
            n = len(valid)
            for i, (c, _) in enumerate(valid):
                rps.setdefault(c, {})[k] = round(100.0 * (n - 1 - i) / max(n - 1, 1), 1)
        out.append({'date': date, 'rps': rps, 'ma20': s['ma20'],
                    'px': s['px'], 'high': s.get('high', {}), 'open': s.get('open', {})})
    return out


def run(label, snaps):
    td = precompute_trend(snaps)
    r = build_replay(snaps, NAMES, CODES, save=False, trend_data=td)
    return {
        'label': label,
        'cumulative': r['cumulative'], 'cumulativeSafe': r['cumulativeSafe'],
        'maxDrawdown': r['maxDrawdown'], 'maxDrawdownSafe': r['maxDrawdownSafe'],
        'rounds': r['rounds'], 'winRate': r['winRate'], 'avgDays': r['avgDays'],
        'poolDates': sum(1 for s in snaps if len(s['rps']) > 0),
        'avgPool': round(statistics.mean(len(s['rps']) for s in snaps), 1),
    }


if __name__ == '__main__':
    out = []
    td0 = precompute_trend(SNAP0)
    r0 = build_replay(SNAP0, NAMES, CODES, save=False, trend_data=td0)
    out.append({'label': '固定196只(基准)', 'cumulative': r0['cumulative'],
                'cumulativeSafe': r0['cumulativeSafe'], 'maxDrawdown': r0['maxDrawdown'],
                'maxDrawdownSafe': r0['maxDrawdownSafe'], 'rounds': r0['rounds'],
                'winRate': r0['winRate'], 'avgDays': r0['avgDays'],
                'poolDates': len(SNAP0), 'avgPool': 196})
    for top_n, freq, label in [(100, 20, '动态Top100·每月换池'),
                               (150, 20, '动态Top150·每月换池'),
                               (100, 1, '动态Top100·每日换池')]:
        res = run(label, build_dynamic_snapshots(top_n, freq))
        out.append(res)
        print(f"{label:22s} 池均{res['avgPool']:5.1f} 累计{res['cumulative']:7.1f}% "
              f"避险{res['cumulativeSafe']:7.1f}% MDD{res['maxDrawdown']:6.1f}% "
              f"轮次{res['rounds']:3d} 胜率{res['winRate']:5.1f}%")
    print(f"{'固定196只(基准)':22s} 池均196.0 累计{r0['cumulative']:7.1f}% "
          f"避险{r0['cumulativeSafe']:7.1f}% MDD{r0['maxDrawdown']:6.1f}% "
          f"轮次{r0['rounds']:3d} 胜率{r0['winRate']:5.1f}%")
    json.dump(out, open(os.path.join(DATA, 'dynamic_pool_compare.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
