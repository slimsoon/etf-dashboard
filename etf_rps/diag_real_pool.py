#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断真实池轮动亏损: 买入标的构成/代码段/收益分布/成交额。"""
import os, sys, json, re
from collections import Counter

ETF = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(ETF)
HIST = os.path.join(ROOT, 'etf_momentum_rotation', 'results_hist')
TDX = 'D:/soft/zd_gfzq_new/vipdoc'
sys.path.insert(0, ETF)
import engine_v2 as ev
ev.NAV_CACHE = os.path.join(HIST, '_no_nav.json'); ev._NAV = {}

cur = set(json.load(open(os.path.join(ETF, 'data', 'codes.json'), encoding='utf-8')))
names = {r['code']: r['tencent'] for r in json.load(open(os.path.join(ETF, 'data', 'etf_names_verified.json'), encoding='utf-8'))['rows']}
kl = json.load(open(os.path.join(HIST, 'kline_real_pool.json'), encoding='utf-8'))
codes = sorted(kl.keys())

# 构建快照(与backtest_real_pool一致)
def build_snapshots(klines, cs, start='2015-01-01', min_n=5):
    series = {}
    for c in cs:
        k = sorted(klines.get(c, []), key=lambda x: x['d'])
        if not k:
            continue
        series[c] = {'prices': [x['c'] for x in k], 'high': [x.get('h', x['c']) for x in k],
                     'open': [x.get('o', x['c']) for x in k],
                     'idx': {x['d']: i for i, x in enumerate(k)}}
    cnt = Counter()
    for c, s in series.items():
        cnt.update(s['idx'].keys())
    dates = sorted(d for d, n in cnt.items() if n >= min_n and d >= start)
    snaps = []
    for date in dates:
        rets = {}; px = {}; hi = {}; op = {}; ma = {}
        for c, s in series.items():
            i = s['idx'].get(date)
            if i is None:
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

snaps = build_snapshots(kl, codes)
td = ev.precompute_trend(snaps)
rot = ev.build_replay(snaps, names, codes, gap_limit=0, save=False, trend_data=td)

trades = rot.get('trades', [])
# 配对买卖算收益
buys = {}
rets = []
for t in trades:
    if t.get('status') == '买入' or t.get('action') == 'buy':
        buys[t['code']] = t
    if t.get('ret') is not None:
        try:
            rv = float(str(t['ret']).replace('%', ''))
        except Exception:
            continue
        rets.append((rv, t['code'], t.get('name', names.get(t['code'], '')), t.get('sigDate') or t.get('buy'), t.get('reason')))

print('交易总数', len(trades), '有收益记录', len(rets))
print('买入标的代码段分布', Counter(c[:3] for _, c, *_ in rets))
print('买入标的是否现役池', Counter(c in cur for _, c, *_ in rets))

# 成交额诊断: 买入日v*close
def get_vol(code, date):
    for x in kl.get(code, []):
        if x['d'] == date:
            return x['v'] * x['c']
    return None
amt = []
for rv, c, nm, d, _ in rets:
    a = get_vol(c, str(d)[:10])
    if a is not None:
        amt.append((a, rv, c, nm))
print('\n买入日成交额<3000万的笔数', sum(1 for a, *_ in amt if a < 3e7), '/', len(amt))
print('成交额分位(万元)', [round(sorted(a for a, *_ in amt)[int(len(amt)*p)]/1e4) for p in (0.1,0.25,0.5,0.75,0.9)] if amt else [])

print('\n最亏15笔:')
for rv, c, nm, d, reason in sorted(rets)[:15]:
    print(f'  {rv:+.1f}% {c} {nm[:8]:<8} {d} | {str(reason)[:40]}')
print('\n最赚10笔:')
for rv, c, nm, d, reason in sorted(rets, reverse=True)[:10]:
    print(f'  {rv:+.1f}% {c} {nm[:8]:<8} {d} | {str(reason)[:40]}')
print('\n逐年买入标的(现役池外占比):')
for y in [str(x) for x in range(2015, 2027)]:
    yr = [(rv, c) for rv, c, nm, d, _ in rets if str(d).startswith(y)]
    if not yr:
        continue
    out = sum(1 for _, c in yr if c not in cur)
    print(f'  {y} {len(yr)}笔 现役池外{out}({out/len(yr)*100:.0f}%) 平均{sum(r for r,_ in yr)/len(yr):+.1f}%')
