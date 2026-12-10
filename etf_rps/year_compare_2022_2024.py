#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2022/2023/2024 分年对比: 轮动策略 / 动量轮动 / 三大指数 / 等权基准。
统一口径: 每年收益 = 当年末净值 / 上年末净值 - 1; 2022年用回测首日净值(1.0)作基数,
指数2022起点取2022-01-04收盘(对齐策略首日), 其余年份指数用上年末收盘。
不写任何现役文件。"""
import os, sys, json, struct, copy

ROOT = os.path.dirname(os.path.abspath(__file__))
MOM = os.path.normpath(os.path.join(ROOT, '..', 'etf_momentum_rotation'))
HIST = os.path.join(MOM, 'results_hist')
TDX = 'D:/soft/zd_gfzq_new/vipdoc'

# ---------- 1. 指数年度收益(统一口径) ----------
def read_idx(mkt, code):
    p = f'{TDX}/{mkt}/lday/{mkt}{code}.day'; out = {}
    with open(p, 'rb') as f:
        while True:
            b = f.read(32)
            if len(b) < 32: break
            d, o, h, l, c, amt, v, r = struct.unpack('<IiiiifII', b)
            out[f'{d//10000:04d}-{d//100%100:02d}-{d%100:02d}'] = c/100
    return out

def year_end(s, y):
    ds = sorted(d for d in s if d.startswith(y))
    return ds[-1], s[ds[-1]]

idx_series = {'上证指数': read_idx('sh','000001'), '沪深300': read_idx('sh','000300'),
              '创业板指': read_idx('sz','399006')}
YEARS = ['2022','2023','2024']
idx_ret = {}
for name, s in idx_series.items():
    base = s['2022-01-04']            # 对齐策略回测首日
    r = {}
    for y in YEARS:
        d_end, v_end = year_end(s, y)
        r[y] = round((v_end/base - 1)*100, 2)
        base = v_end
    idx_ret[name] = r
    nd, nv = year_end(s,'2024')
    idx_ret[name]['三年累计'] = round((nv/idx_series[name]['2022-01-04']-1)*100, 2)
print('[指数]')
for k,v in idx_ret.items(): print(' ',k,v)

# ---------- 2. 轮动策略净值曲线(复用隔离脚本, 重定向路径) ----------
sys.path.insert(0, ROOT)
import engine_v2 as ev
ev.HIST_RPS = os.path.join(HIST, 'rps_snapshot_2022_2024.json')
ev.REPLAY_CACHE = os.path.join(HIST, 'replay_rot_2022_2024.json')
ev.REPLAY_GAP_CACHE = os.path.join(HIST, 'replay_rot_gap_2022_2024.json')
ev.NAV_CACHE = os.path.join(HIST, '_no_nav.json'); ev._NAV = {}
kl = json.load(open(os.path.join(HIST,'kline_tdx_2022_2024.json'), encoding='utf-8'))
codes = sorted(kl.keys())
names = {r['code']:r['tencent'] for r in json.load(open(os.path.join(ROOT,'data','etf_names_verified.json'),encoding='utf-8'))['rows']}
snaps = json.load(open(ev.HIST_RPS, encoding='utf-8'))  # 复用已生成快照
td = ev.precompute_trend(snaps)
rot_base = ev.build_replay(snaps, names, codes, gap_limit=0, save=False, trend_data=td)
rot_gap = ev.build_replay(snaps, names, codes, gap_limit=ev.GAP_LIMIT, save=False, trend_data=td)

def unified_year(curve):
    ye = {}
    for p in curve:
        ye[p['date'][:4]] = p['eq']
    prev = 1.0; out = {}
    for y in YEARS:
        out[y] = round((ye[y]/prev - 1)*100, 2); prev = ye[y]
    out['三年累计'] = round((ye['2024']/1.0 - 1)*100, 2)
    return out

rot_y = unified_year(rot_base['curve'])
rot_gap_y = unified_year(rot_gap['curve'])
print('[轮动基准]', rot_y)
print('[轮动高开]', rot_gap_y)

# ---------- 3. 动量轮动净值曲线(4%现役参数) ----------
sys.path.insert(0, os.path.join(MOM,'src'))
sys.path.insert(0, os.path.join(MOM,'tests'))
from common import load_config
from backtest_engine import BacktestEngine
from compare_dd_newbase import DdSignal
cfg = copy.deepcopy(load_config())
cfg['data']['source_file'] = os.path.join(HIST,'kline_tdx_2022_2024.json')
cfg['data']['start_date'] = '2022-01-04'; cfg['data']['end_date'] = '2024-12-31'
cfg['premium_filter']['enabled'] = False
dd = 0.04
bt = BacktestEngine(cfg)
se = DdSignal(cfg, bt.dm, dd); se.pf = None; bt.se = se
BacktestEngine._write_csv = lambda self: None
bt.run()
mcurve = [{'date':x['date'], 'eq':x['equity']/bt.daily_positions[0]['equity']} for x in bt.daily_positions]
mom_y = unified_year(mcurve)
print('[动量4%]', mom_y)

# ---------- 4. 等权基准(复用verify口径) ----------
eq = 1.0; eq_ye = {}
for i, s in enumerate(snaps[1:], 1):
    rs = []
    for c in s['rps']:
        pv = snaps[i-1]['px'].get(c); cu = s['px'].get(c)
        if pv and cu and pv>0: rs.append(cu/pv-1)
    if rs: eq *= (1+sum(rs)/len(rs))
    eq_ye[s['date'][:4]] = eq
prev=1.0; ew={}
for y in YEARS:
    ew[y]=round((eq_ye[y]/prev-1)*100,2); prev=eq_ye[y]
ew['三年累计']=round((eq_ye['2024']-1)*100,2)
print('[等权]', ew)

out = {'口径':'每年=当年末净值/上年末净值-1;2022基数=回测首日2022-01-04(净值1.0/指数当日收盘);'
               '指数取自通达信sh000001/sh000300/sz399006;无溢价过滤;动态池',
       '指数':idx_ret,'轮动基准':rot_y,'轮动高开':rot_gap_y,'动量4%':mom_y,'等权':ew}
json.dump(out, open(os.path.join(HIST,'year_compare_2022_2024.json'),'w',encoding='utf-8'),
          ensure_ascii=False, indent=1)
print('[saved]', os.path.join(HIST,'year_compare_2022_2024.json'))
