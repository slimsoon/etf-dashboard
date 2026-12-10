#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""核验轮动策略2022-2024正收益来源 + 等权基准对照 + 统一分年度口径。"""
import os, sys, json, math

ROOT = os.path.dirname(os.path.abspath(__file__))
MOM = os.path.normpath(os.path.join(ROOT, '..', 'etf_momentum_rotation'))
HIST = os.path.join(MOM, 'results_hist')
KL_PATH = os.path.join(HIST, 'kline_tdx_2022_2024.json')
sys.path.insert(0, ROOT)
import engine_v2 as ev

ev.HIST_RPS = os.path.join(HIST, 'rps_snapshot_2022_2024.json')
ev.REPLAY_CACHE = os.path.join(HIST, 'replay_rot_2022_2024.json')
ev.REPLAY_GAP_CACHE = os.path.join(HIST, 'replay_rot_gap_2022_2024.json')
ev.NAV_CACHE = os.path.join(HIST, '_no_nav.json')
ev._NAV = {}

kl = json.load(open(KL_PATH, encoding='utf-8'))
codes = sorted(kl.keys())
names_raw = json.load(open(os.path.join(ROOT, 'data', 'etf_names_verified.json'), encoding='utf-8'))
names = {r['code']: r['tencent'] for r in names_raw['rows']}

_argv = sys.argv[:]
sys.argv = [sys.argv[0], '--start=2022-01-01', '--days=1000']
try:
    snaps = ev.calc_daily_rps(kl, codes)
finally:
    sys.argv = _argv
td = ev.precompute_trend(snaps)
base = ev.build_replay(snaps, names, codes, gap_limit=0, save=False, trend_data=td)

# ---- 1. 收益来源：逐笔复利 vs 回测净值 ----
trades = base['trades']  # 已按时间倒序
closed = [t for t in trades if t.get('status') == '已结束' and t.get('ret') is not None]
for t in closed:
    t['_ret'] = float(t['ret'])
rets = sorted([(t['_ret'], t['code'], t.get('sigDate') or t.get('buy'), t.get('buy'), t.get('end')) for t in closed])
compound = 1.0
for t in closed:
    compound *= (1 + t['_ret']/100)
print(f'[收益核对] 已平仓{len(closed)}笔  逐笔复利{(compound-1)*100:.2f}%  '
      f'回测净值{(base["curve"][-1]["eq"]-1)*100:.2f}%')
print('[最大盈利5笔]', [(round(r,1),c,b,e) for r,c,_,b,e in rets[-5:]])
print('[最大亏损5笔]', [(round(r,1),c,b,e) for r,c,_,b,e in rets[:5]])
print('[收益分布] 盈利笔',sum(1 for r,*_ in rets if r>0),'亏损笔',sum(1 for r,*_ in rets if r<=0),
      '最大单笔',round(max(r for r,*_ in rets),1),'最小单笔',round(min(r for r,*_ in rets),1))

# ---- 2. 等权基准(当日全体有效ETF等权) ----
eq = 1.0; eq_curve = []
byyear = {}
for i, s in enumerate(snaps[1:], 1):
    day_ret = []
    for c, rv in s['rps'].items():
        prev = snaps[i-1]['px'].get(c); cur = s['px'].get(c)
        if prev and cur and prev > 0:
            day_ret.append(cur/prev - 1)
    if day_ret:
        eq *= (1 + sum(day_ret)/len(day_ret))
    eq_curve.append((s['date'], eq))
    byyear[s['date'][:4]] = eq
peak = 1.0; mdd = 0.0
for d, e in eq_curve:
    peak = max(peak, e); mdd = min(mdd, e/peak - 1)
print(f'[等权基准] 累计{(eq-1)*100:.2f}%  回撤{mdd*100:.2f}%')
prev = 1.0; yr = {}
for y in sorted(byyear):
    yr[y] = round((byyear[y]/prev - 1)*100, 2); prev = byyear[y]
print('  分年', yr)

# ---- 3. 统一分年度口径(年末/上年末) 动量 vs 轮动 ----
mom = json.load(open(os.path.join(HIST, 'backtest_2022_2024.json'), encoding='utf-8'))
rot_yr = base and {}
# 轮动年末净值
rot_ye = {}
for p in base['curve']:
    rot_ye[p['date'][:4]] = p['eq']
rprev = 1.0; rot_unified = {}
for y in sorted(rot_ye):
    rot_unified[y] = round((rot_ye[y]/rprev - 1)*100, 2); rprev = rot_ye[y]
print('[统一分年度]（年末/上年末口径）')
for tag, key in [('动量4%','4%'),('动量6%','6%')]:
    print(f'  {tag}: {mom[key]["yr"]}')
print(f'  轮动基准: {rot_unified}')
