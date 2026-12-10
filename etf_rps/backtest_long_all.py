#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2015-2024 全历史逐年回放: 动量轮动 / 轮动策略(基准+高开) / 三大指数 / 等权。
- 动量轮动: 现役引擎, 4%回撤参数, 溢价关闭, 起点2015-01-05。
- 轮动策略: 自建RPS快照(逐日动态池; 交易日门槛降为当天>=5只有数据, 因早期池仅18只),
  再调用现役 precompute_trend + build_replay 保持选股/买卖口径一致。
- 逐年收益统一口径: 当年末净值/上年末净值-1; 2015基数=回测首日。
- 不写任何现役文件。
"""
import os, sys, json, struct, copy

ETF = os.path.dirname(os.path.abspath(__file__))                 # etf_rps
ROOT = os.path.dirname(ETF)                                      # 项目根
BASE = os.path.join(ROOT, 'etf_momentum_rotation')              # 动量工程
HIST = os.path.join(BASE, 'results_hist')
TAG = os.environ.get('HIST_TAG', '2015_2024')
KL = os.path.join(HIST, os.environ.get('HIST_KL', f'kline_tdx_{TAG}.json'))
TDX = 'D:/soft/zd_gfzq_new/vipdoc'
END_DATE = os.environ.get('HIST_END_DATE', '2024-12-31')
YEARS = [str(y) for y in range(2015, int(END_DATE[:4]) + 1)]

# ============ 1. 动量轮动(现役引擎) ============
sys.path.insert(0, os.path.join(BASE, 'src'))
sys.path.insert(0, os.path.join(BASE, 'tests'))
from common import load_config
from backtest_engine import BacktestEngine
from compare_dd_newbase import DdSignal
cfg = copy.deepcopy(load_config())
cfg['data']['source_file'] = KL
cfg['data']['start_date'] = '2015-01-05'
cfg['data']['end_date'] = END_DATE
cfg['premium_filter']['enabled'] = False
BacktestEngine._write_csv = lambda self: None
bt = BacktestEngine(cfg)
se = DdSignal(cfg, bt.dm, 0.04); se.pf = None; bt.se = se
bt.run()
base_eq0 = bt.daily_positions[0]['equity'] if bt.daily_positions else 1.0
mcurve = [{'date': x['date'], 'eq': x['equity']/base_eq0} for x in bt.daily_positions]
print(f'[动量] 曲线 {len(mcurve)}日 {mcurve[0]["date"]}~{mcurve[-1]["date"]} '
      f'累计{(mcurve[-1]["eq"]-1)*100:.2f}% 交易{len([t for t in bt.trades if t["result"]=="OK"])}笔')

# ============ 2. 轮动策略(自建快照) ============
sys.path.insert(0, ETF)
import engine_v2 as ev
ev.HIST_RPS = os.path.join(HIST, f'rps_snapshot_{TAG}.json')
ev.REPLAY_CACHE = os.path.join(HIST, f'replay_rot_{TAG}.json')
ev.REPLAY_GAP_CACHE = os.path.join(HIST, f'replay_rot_gap_{TAG}.json')
ev.NAV_CACHE = os.path.join(HIST, '_no_nav.json'); ev._NAV = {}
kl = json.load(open(KL, encoding='utf-8'))
codes = sorted(kl.keys())
names = {r['code']: r['tencent'] for r in json.load(open(os.path.join(ETF,'data','etf_names_verified.json'),encoding='utf-8'))['rows']}

def build_snapshots(klines, codes, start='2015-01-01'):
    from collections import Counter
    series = {}
    for c in codes:
        k = sorted(klines.get(c, []), key=lambda x: x['d'])
        if not k: continue
        series[c] = {'dates':[x['d'] for x in k], 'prices':[x['c'] for x in k],
                     'high':[x.get('h',x['c']) for x in k], 'open':[x.get('o',x['c']) for x in k],
                     'idx':{x['d']:i for i,x in enumerate(k)}}
    cnt = Counter()
    for c,s in series.items(): cnt.update(s['dates'])
    # 门槛: 当天至少5只有数据(早期池18只); 不用 len(codes)*0.6
    dates = sorted(d for d,n in cnt.items() if n>=5 and d>=start)
    snaps=[]
    from bisect import bisect_right
    for date in dates:
        rets={}; px_now={}; high_now={}; open_now={}; ma20={}
        for c,s in series.items():
            i=s['idx'].get(date)
            if i is None: continue
            prices=s['prices']; cur=prices[i]
            px_now[c]=cur; high_now[c]=s['high'][i]; open_now[c]=s['open'][i]
            r={}
            for p in ev.RPS_PERIODS:
                if i>p:
                    base=prices[i-p]
                    if base>0: r[p]=(cur/base-1)*100
            if r: rets[c]=r
            if i>=19: ma20[c]=sum(prices[i-19:i+1])/20
        rps={}
        for p in ev.RPS_PERIODS:
            valid=[(c,v[p]) for c,v in rets.items() if p in v]
            valid.sort(key=lambda x:x[1],reverse=True)
            n=len(valid)
            for i,(c,_) in enumerate(valid):
                rps.setdefault(c,{})[str(p)]=round(100.0*(n-1-i)/max(n-1,1),1)
        snaps.append({'date':date,'rps':rps,'ma20':ma20,'px':px_now,'high':high_now,'open':open_now})
    return snaps

snaps = build_snapshots(kl, codes)
print(f'[轮动] 快照 {len(snaps)}日 {snaps[0]["date"]}~{snaps[-1]["date"]} '
      f'首日有效{len(snaps[0]["rps"])}只 末年有效{len(snaps[-1]["rps"])}只')
td = ev.precompute_trend(snaps)
rot = ev.build_replay(snaps, names, codes, gap_limit=0, save=False, trend_data=td)
rotg = ev.build_replay(snaps, names, codes, gap_limit=ev.GAP_LIMIT, save=False, trend_data=td)
print(f'[轮动基准] 累计{rot["cumulative"]}% 回撤{rot["maxDrawdown"]}% 轮次{rot["rounds"]}')
print(f'[轮动高开] 累计{rotg["cumulative"]}% 回撤{rotg["maxDrawdown"]}% 轮次{rotg["rounds"]}')

# ============ 3. 逐年收益(统一口径) ============
def yearly(curve):
    ye = {}
    for p in curve: ye[p['date'][:4]] = p['eq']
    prev = 1.0; out = {}
    for y in YEARS:
        if y in ye:
            out[y] = round((ye[y]/prev-1)*100, 2); prev = ye[y]
        else:
            out[y] = None
    return out

ry = yearly(mcurve)
roty = yearly(rot['curve'])
rotgy = yearly(rotg['curve'])
print('[动量逐年]', ry)
print('[轮动逐年]', roty)
print('[高开逐年]', rotgy)

# ============ 4. 指数逐年 ============
def read_idx(mkt, c):
    p=f'{TDX}/{mkt}/lday/{mkt}{c}.day'; out={}
    with open(p,'rb') as f:
        while True:
            b=f.read(32)
            if len(b)<32: break
            d,o,h,l,cl,amt,v,r=struct.unpack('<IiiiifII',b)
            out[f'{d//10000:04d}-{d//100%100:02d}-{d%100:02d}']=cl/100
    return out
def yearend(s,y):
    ds=sorted(d for d in s if d.startswith(y)); return ds[-1],s[ds[-1]]
idx_ret={}
for nm,m,c in [('上证指数','sh','000001'),('沪深300','sh','000300'),('创业板指','sz','399006')]:
    s=read_idx(m,c); base=s.get('2015-01-05', yearend(s,'2015')[1]); r={}
    for y in YEARS:
        _,v=yearend(s,y); r[y]=round((v/base-1)*100,2); base=v
    idx_ret[nm]=r
    print(f'[指数 {nm}]', r)

# ============ 5. 等权(逐日动态池) ============
eq=1.0; eq_ye={}
for i in range(1,len(snaps)):
    rs=[]
    for c in snaps[i]['rps']:
        pv=snaps[i-1]['px'].get(c); cu=snaps[i]['px'].get(c)
        if pv and cu and pv>0: rs.append(cu/pv-1)
    if rs: eq*=(1+sum(rs)/len(rs))
    eq_ye[snaps[i]['date'][:4]]=eq
ew=yearly([{'date':d+'x','eq':v} for d,v in eq_ye.items()])
print('[等权逐年]', ew)

out={'口径':'逐年=当年末净值/上年末净值-1;2015基数=回测首日2015-01-05;动态池(每日仅当天有数据ETF);'
              '溢价关闭;fix_split复权;轮动交易日门槛=当天>=5只有数据(早期池小);'
              '动量4%回撤;夏普rf2%',
     '样本':{'ETF池':len(codes),'快照日':len(snaps),'区间':[snaps[0]['date'],snaps[-1]['date']]},
     '动量4%':ry,'轮动基准':roty,'轮动高开':rotgy,'指数':idx_ret,'等权':ew}
OUT_JSON = os.environ.get('HIST_OUT_JSON', os.path.join(HIST, 'long_all_yearly.json'))
json.dump(out, open(OUT_JSON, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print('[saved]', OUT_JSON)
