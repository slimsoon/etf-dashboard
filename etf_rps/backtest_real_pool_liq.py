#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实池+流动性过滤(20日均额>=3000万) vs 幸存者池 vs 真实池无过滤: 三轮动对照。
验证轮动穿越牛熊到底靠策略还是靠精选池的流动性筛选。"""
import os, sys, json
from collections import Counter

ETF = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(ETF)
HIST = os.path.join(ROOT, 'etf_momentum_rotation', 'results_hist')
sys.path.insert(0, ETF)
import engine_v2 as ev
ev.NAV_CACHE = os.path.join(HIST, '_no_nav.json'); ev._NAV = {}

names = {r['code']: r['tencent'] for r in json.load(open(os.path.join(ETF, 'data', 'etf_names_verified.json'), encoding='utf-8'))['rows']}
YEARS = [str(y) for y in range(2015, 2027)]
THRESH = 3e7
WIN = 20


def build_snapshots(klines, cs, start='2015-01-01', min_n=5, liq=None):
    """liq: {code:{date:20日均成交额}}; 若给定, 当日成交额不足的标的该日不进截面。"""
    series = {}
    for c in cs:
        k = sorted(klines.get(c, []), key=lambda x: x['d'])
        if not k:
            continue
        series[c] = {'dates': [x['d'] for x in k], 'prices': [x['c'] for x in k],
                     'high': [x.get('h', x['c']) for x in k], 'open': [x.get('o', x['c']) for x in k],
                     'idx': {x['d']: i for i, x in enumerate(k)}}
    cnt = Counter()
    for c, s in series.items():
        cnt.update(s['dates'])
    dates = sorted(d for d, n in cnt.items() if n >= min_n and d >= start)
    snaps = []
    for date in dates:
        rets = {}; px = {}; hi = {}; op = {}; ma = {}
        for c, s in series.items():
            i = s['idx'].get(date)
            if i is None:
                continue
            if liq is not None and liq.get(c, {}).get(date, 0) < THRESH:
                continue
            p = s['prices']; curp = p[i]; px[c] = curp; hi[c] = s['high'][i]; op[c] = s['open'][i]
            r = {}
            for per in ev.RPS_PERIODS:
                if i > per and p[i - per] > 0:
                    r[per] = (curp / p[i - per] - 1) * 100
            if r:
                rets[c] = r
            if i >= 19:
                ma[c] = sum(p[i - 19:i + 1]) / 20
        rps = {}
        for per in ev.RPS_PERIODS:
            valid = [(c, v[per]) for c, v in rets.items() if per in v]
            valid.sort(key=lambda x: x[1], reverse=True)
            n = len(valid)
            for i, (c, _) in enumerate(valid):
                rps.setdefault(c, {})[str(per)] = round(100.0 * (n - 1 - i) / max(n - 1, 1), 1)
        snaps.append({'date': date, 'rps': rps, 'ma20': ma, 'px': px, 'high': hi, 'open': op})
    return snaps


def make_liq(klines):
    liq = {}
    for c, rows in klines.items():
        amt = [x['v'] * x['c'] for x in rows]
        s = {}
        for i in range(WIN - 1, len(rows)):
            s[rows[i]['d']] = sum(amt[i - WIN + 1:i + 1]) / WIN
        liq[c] = s
    return liq


def yearly(curve):
    ye = {}
    for p in curve:
        ye[p['date'][:4]] = p['eq']
    prev = 1.0; out = {}
    for y in YEARS:
        if y in ye:
            out[y] = round((ye[y] / prev - 1) * 100, 2); prev = ye[y]
        else:
            out[y] = None
    return out


def run(kl, liq=None):
    cs = sorted(kl.keys())
    snaps = build_snapshots(kl, cs, liq=liq)
    td = ev.precompute_trend(snaps)
    rot = ev.build_replay(snaps, names, cs, gap_limit=0, save=False, trend_data=td)
    return {'逐年': yearly(rot['curve']), '累计': rot['cumulative'], '回撤': rot['maxDrawdown'],
            '轮次': rot['rounds'], '胜率': rot['winRate'], '末年有效': len(snaps[-1]['rps'])}


res = {}
real = json.load(open(os.path.join(HIST, 'kline_real_pool.json'), encoding='utf-8'))
suv = json.load(open(os.path.join(HIST, 'kline_tdx_2015_2026.json'), encoding='utf-8'))
print('[1/3] 真实池无过滤...')
res['真实池无过滤'] = run(real)
print('[2/3] 真实池+流动性3000万...')
res['真实池+流动性'] = run(real, make_liq(real))
print('[3/3] 幸存者池...')
res['幸存者池'] = run(suv)

out = os.path.join(HIST, 'real_pool_liq_compare.json')
json.dump(res, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print('\n方案           累计%     回撤%   轮次  胜率%  末年有效')
for k, v in res.items():
    print(f'{k:<14}{v["累计"]:>9}{v["回撤"]:>9}{v["轮次"]:>6}{v["胜率"]:>7}{v["末年有效"]:>8}')
print('\n逐年(基准=轮动基准):')
print('年份  真实无过滤  真实+流动性  幸存者池')
for y in YEARS:
    a = res['真实池无过滤']['逐年'].get(y); b = res['真实池+流动性']['逐年'].get(y); c = res['幸存者池']['逐年'].get(y)
    if a is None or b is None or c is None:
        continue
    print(f'{y}  {a:>10}  {b:>12}  {c:>10}')
print('[saved]', out)
