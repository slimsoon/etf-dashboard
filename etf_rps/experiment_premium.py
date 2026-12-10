#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实验：高溢价ETF(513310)加入候选池的三种口径。
A 按市价RPS加入；B 按净值RPS(剔除溢价扰动)；C 市价RPS但高溢价日禁买。"""
import json, os, sys, statistics

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)
from engine_v2 import precompute_trend, build_replay, merge_klines, fetch_tencent, fetch_sina

CODES0 = json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8'))
KL0 = json.load(open(os.path.join(DATA, 'kline_long.json'), encoding='utf-8'))
SNAP0 = json.load(open(os.path.join(DATA, 'rps_history.json'), encoding='utf-8'))
NAMES = {r['code']: r['tencent'] for r in
         json.load(open(os.path.join(DATA, 'etf_names_verified.json'), encoding='utf-8'))['rows']}
CODES = CODES0 + ['513310']
NAMES['513310'] = '中韩半导体ETF华泰柏瑞'
KL = dict(KL0)
kl513 = merge_klines(fetch_tencent('513310'), fetch_sina('513310'))
KL['513310'] = kl513
NAV = {r['FSRQ']: float(r['DWJZ']) for r in json.load(open(os.path.join(DATA, 'nav_513310.json'), encoding='utf-8')) if r['DWJZ']}
PREM = {d: (c / n - 1) * 100 for d, c, n, _ in json.load(open(os.path.join(DATA, 'premium_513310.json'), encoding='utf-8'))}
PERIODS = [3, 5, 10, 20, 50, 60, 120, 250]

IDX = {}
for c in CODES:
    kl = sorted(KL.get(c, []), key=lambda x: x['d'])
    if kl:
        IDX[c] = ({x['d']: i for i, x in enumerate(kl)}, [x['c'] for x in kl])


def build_snapshots(mode=None, prem_limit=None):
    """mode='nav' 用净值收益算513310的RPS; prem_limit 时高溢价日将其RPS置0禁买"""
    out = []
    for si, s in enumerate(SNAP0):
        date = s['date']
        rets = {}
        for c in CODES:
            if c not in IDX:
                continue
            m, prices = IDX[c]
            i = m.get(date)
            if i is None:
                continue
            r = {}
            use_nav = (c == '513310' and mode == 'nav' and date in NAV)
            for p in PERIODS:
                if use_nav:
                    # 用净值序列算动量，避免溢价泡沫进入RPS
                    navs = sorted(NAV.items())
                    navd = [d for d, _ in navs]
                    navv = [v for _, v in navs]
                    try:
                        j = navd.index(date)
                    except ValueError:
                        j = -1
                    if j >= p and navv[j - p] > 0:
                        r[str(p)] = (navv[j] / navv[j - p] - 1) * 100
                elif i > p and prices[i - p] > 0:
                    r[str(p)] = (prices[i] / prices[i - p] - 1) * 100
            if r:
                rets[c] = r
        if prem_limit is not None and '513310' in rets and PREM.get(date, 0) > prem_limit:
            rets.pop('513310')
        rps = {}
        for p in PERIODS:
            k = str(p)
            valid = sorted(((c, v[k]) for c, v in rets.items() if k in v),
                           key=lambda x: x[1], reverse=True)
            n = len(valid)
            for i, (c, _) in enumerate(valid):
                rps.setdefault(c, {})[k] = round(100.0 * (n - 1 - i) / max(n - 1, 1), 1)
        out.append({'date': date, 'rps': rps, 'ma20': s['ma20'],
                    'px': s['px'], 'high': s.get('high', {}), 'open': s.get('open', {}),
                    '513310nav': NAV.get(date), '513310prem': PREM.get(date)})
    return out


def run(label, snaps, codes=CODES):
    td = precompute_trend(snaps)
    r = build_replay(snaps, NAMES, codes, save=False, trend_data=td)
    t513 = [t for t in r['trades'] if t['code'] == '513310']
    return {
        'label': label, 'cumulative': r['cumulative'], 'cumulativeSafe': r['cumulativeSafe'],
        'maxDrawdown': r['maxDrawdown'], 'rounds': r['rounds'], 'winRate': r['winRate'],
        'avgDays': r['avgDays'], 'n513': len(t513),
        'r513': [t['ret'] for t in t513],
        't513': [(t['buy'], t['end'], t['ret'], t['reason']) for t in t513],
    }


if __name__ == '__main__':
    res = []
    # 基准直接复用已有缓存，口径完全一致
    b = json.load(open(os.path.join(DATA, 'replay_cache.json'), encoding='utf-8'))
    res.append({'label': '基准196只(无513310)', 'cumulative': b['cumulative'],
                'cumulativeSafe': b['cumulativeSafe'], 'maxDrawdown': b['maxDrawdown'],
                'rounds': b['rounds'], 'winRate': b['winRate'], 'avgDays': b['avgDays'],
                'n513': 0, 'r513': [], 't513': []})
    configs = [
        ('加入513310·市价RPS', None, None),
        ('加入513310·净值RPS', 'nav', None),
        ('加入513310·溢价>3%禁买', None, 3),
        ('加入513310·溢价>5%禁买', None, 5),
        ('加入513310·溢价>10%禁买', None, 10),
    ]
    for label, mode, lim in configs:
        rr = run(label, build_snapshots(mode, lim))
        res.append(rr)
        print(f"{label:26s} 累计{rr['cumulative']:7.1f}% MDD{rr['maxDrawdown']:6.1f}% "
              f"轮次{rr['rounds']:3d} 胜率{rr['winRate']:5.1f}% 513310选中{rr['n513']:2d}笔")
    print(f"{'基准196只(无513310)':26s} 累计{res[0]['cumulative']:7.1f}% MDD{res[0]['maxDrawdown']:6.1f}% "
          f"轮次{res[0]['rounds']:3d} 胜率{res[0]['winRate']:5.1f}%")
    for rr in res:
        if rr['n513']:
            print('\n' + rr['label'], '513310明细:', rr['t513'])
    json.dump(res, open(os.path.join(DATA, 'premium_compare.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
