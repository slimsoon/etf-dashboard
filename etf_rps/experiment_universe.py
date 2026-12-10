#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对照实验：剔除商品ETF / 海外股票ETF / 港股跨境ETF 后，轮动策略是否更好。
关键点：每个情景都在剔除后的池内【重算 RPS 截面和趋势分】，而不是只改买入名单。"""
import json, os, sys, collections

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)
from engine_v2 import precompute_trend, build_replay

CODES = json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8'))
KL = json.load(open(os.path.join(DATA, 'kline_long.json'), encoding='utf-8'))
SNAP0 = json.load(open(os.path.join(DATA, 'rps_history.json'), encoding='utf-8'))
NAMES_ROWS = json.load(open(os.path.join(DATA, 'etf_names_verified.json'), encoding='utf-8'))['rows']
NAMES = {r['code']: r['tencent'] for r in NAMES_ROWS}
PERIODS = [3, 5, 10, 20, 50, 60, 120, 250]

COMMODITY = {'501018', '159981', '159985', '518880'}
OVERSEAS = {'159502', '159518', '159529', '159687', '513400', '513800', '513880'}
HK = {c for c in CODES if any(k in NAMES.get(c, '') for k in ['港股', '恒生', '中概', '香港'])}


def rebuild_snapshots(codes):
    """沿用原日期轴与原价格/均线，只在剔除后的池内重算各周期 RPS 百分位。"""
    idx = {}
    for c in codes:
        kl = sorted(KL.get(c, []), key=lambda x: x['d'])
        if kl:
            idx[c] = ({x['d']: i for i, x in enumerate(kl)}, [x['c'] for x in kl])
    out = []
    for s in SNAP0:
        date = s['date']
        rets = {}
        for c in codes:
            if c not in idx:
                continue
            m, prices = idx[c]
            i = m.get(date)
            if i is None:
                continue
            r = {}
            for p in PERIODS:
                if i > p and prices[i - p] > 0:
                    r[str(p)] = (prices[i] / prices[i - p] - 1) * 100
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


def run(label, excluded):
    codes = [c for c in CODES if c not in excluded]
    snaps = rebuild_snapshots(codes)
    td = precompute_trend(snaps)
    r = build_replay(snaps, NAMES, codes, save=False, trend_data=td)
    trades = [t for t in r['trades'] if t.get('status') == '已结束']
    cnt = collections.Counter((t['code'], t['name']) for t in trades)
    res = {
        'label': label, 'pool': len(codes),
        'cumulative': r['cumulative'], 'cumulativeSafe': r['cumulativeSafe'],
        'maxDrawdown': r['maxDrawdown'], 'maxDrawdownSafe': r['maxDrawdownSafe'],
        'rounds': r['rounds'], 'winRate': r['winRate'], 'avgDays': r['avgDays'],
        'safeGain': r['safeGain'],
        'top': cnt.most_common(12),
    }
    return res, r


if __name__ == '__main__':
    scenarios = [
        ('基准(196只)', set()),
        ('剔除商品4只', COMMODITY),
        ('剔除海外股票7只', OVERSEAS),
        ('剔除商品+海外股票11只', COMMODITY | OVERSEAS),
        ('剔除商品+海外+港股跨境(仅A股)', COMMODITY | OVERSEAS | HK),
    ]
    out = []
    for label, ex in scenarios:
        res, r = run(label, ex)
        out.append(res)
        print(f"{label:32s} 池{res['pool']:3d} 累计{res['cumulative']:7.1f}% "
              f"避险{res['cumulativeSafe']:7.1f}% MDD{res['maxDrawdown']:6.1f}% "
              f"轮次{res['rounds']:3d} 胜率{res['winRate']:5.1f}% 均持{res['avgDays']:4.1f}天")
    json.dump(out, open(os.path.join(DATA, 'universe_compare.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print('\n分情景选中明细:')
    for res in out:
        print('\n' + res['label'])
        for (c, n), k in res['top']:
            print(f'  {c} {n}: {k}')
    print('\n港股跨境数量:', len(HK))
