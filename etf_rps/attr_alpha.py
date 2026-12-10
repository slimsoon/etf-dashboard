#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""精选池(幸存者池)alpha归因: 隔离脚本, 不写任何现役文件。
拆解: 1池构成(上市年份/品类) 2交易标的贡献 3品类贡献 4熊市避险机制 5真实池对照。
口径与 backtest_real_pool.py 完全一致(基准 gap_limit=0, 溢价关闭)。"""
import os, sys, json, math
from collections import Counter, defaultdict

ETF = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(ETF)
MOM = os.path.join(ROOT, 'etf_momentum_rotation')
HIST = os.path.join(MOM, 'results_hist')
OUT = os.path.join(ETF, 'data', 'alpha_attribution.json')

sys.path.insert(0, ETF)
import engine_v2 as ev
ev.NAV_CACHE = os.path.join(HIST, '_no_nav.json'); ev._NAV = {}
ev.PREMIUM_THRESHOLD = 1e9   # 关闭溢价过滤, 对齐历史基准

rows = json.load(open(os.path.join(ETF, 'data', 'etf_names_verified.json'), encoding='utf-8'))['rows']
NAMES = {r['code']: (r.get('tencent') or r.get('name') or '') for r in rows}

WIDE = {'510050','510180','510300','510500','159901','159903','159915','159949',
        '512100','563300','515800','563360','510210','159781','588000','588220','588230'}
GOLD = {'518880','517520'}
COMMODITY = {'159985','159518','501018','159981'}
DIVIDEND_KW = ('红利','股息','低波','央企','国企')

def cat(code, name=''):
    name = name or NAMES.get(code, '')
    if code in GOLD: return '黄金'
    if code in COMMODITY: return '商品(豆粕/油气)'
    if code[:3] == '513' or code in {'159502','159529','159687','513400','513800','513880'}: return '跨境QDII'
    if any(k in name for k in DIVIDEND_KW): return '红利/低波'
    if code[:3] in ('588','589'): return '科创'
    if code in WIDE: return '宽基'
    if code[:3] in ('510','511','512','515','516','517','520','560','561','562','563','581','158','159'): return '行业主题'
    return '其他'

def build_snapshots(klines, codes, start='2015-01-01', min_n=5):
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
    dates = sorted(d for d,n in cnt.items() if n>=min_n and d>=start)
    snaps=[]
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
    return snaps, series

def analyze(kl_path, tag):
    kl = json.load(open(kl_path, encoding='utf-8'))
    codes = sorted(kl.keys())
    snaps, series = build_snapshots(kl, codes)
    td = ev.precompute_trend(snaps)
    rot = ev.build_replay(snaps, NAMES, codes, gap_limit=0, save=False, trend_data=td)
    trades = [t for t in rot['trades'] if t.get('status') == '已结束']
    # 上市年份分布(以首条K线)
    first_year = Counter()
    for c in codes:
        if series.get(c): first_year[series[c]['dates'][0][:4]] += 1
    # 每年初可交易只数
    year_alive = {}
    for y in range(2015, 2027):
        s = f'{y}-01-01'; e = f'{y}-12-31'
        n = sum(1 for c in codes if series.get(c) and series[c]['dates'][0] <= e and series[c]['dates'][-1] >= s)
        year_alive[str(y)] = n
    # 交易归因
    bycode = defaultdict(lambda: {'n':0,'wins':0,'logsum':0.0,'rets':[]})
    bycat = defaultdict(lambda: {'n':0,'wins':0,'logsum':0.0,'rets':[]})
    byyearcat = defaultdict(lambda: {'n':0,'logsum':0.0})
    for t in trades:
        r = t['ret']; lg = math.log(1 + r/100)
        c = t['code']; k = cat(c, NAMES.get(c,''))
        for bucket in (bycode[c], bycat[k]):
            bucket['n'] += 1
            bucket['wins'] += 1 if r > 0 else 0
            bucket['logsum'] += lg
            bucket['rets'].append(r)
        byyearcat[(t['buy'][:4], k)]['n'] += 1
        byyearcat[(t['buy'][:4], k)]['logsum'] += lg
    total_log = sum(math.log(1 + t['ret']/100) for t in trades)
    def pack(d):
        out = {}
        for k,v in d.items():
            out[k] = {'n':v['n'], 'winRate':round(v['wins']/v['n']*100,1) if v['n'] else 0,
                      'contrib':round(v['logsum']/total_log*100,1) if total_log else 0,
                      'avgRet':round(sum(v['rets'])/len(v['rets']),2) if v['rets'] else 0,
                      'cmpdX':round(math.exp(v['logsum']),2)}
        return out
    res = {
        'tag':tag, 'poolSize':len(codes), 'snapshots':len(snaps),
        'range':[snaps[0]['date'], snaps[-1]['date']],
        'cumulative':rot['cumulative'], 'maxDrawdown':rot['maxDrawdown'],
        'rounds':rot['rounds'], 'winRate':rot['winRate'],
        'firstYearDist':dict(sorted(first_year.items())),
        'yearAlive':year_alive,
        'byCat':pack(bycat),
        'byCode':dict(sorted(pack(bycode).items(), key=lambda kv:-kv[1]['contrib'])[:25]),
        'byYearCat':{f'{y}|{k}':{'n':v['n'],'contrib':round(v['logsum']/total_log*100,1) if total_log else 0}
                     for (y,k),v in sorted(byyearcat.items())},
        'trades2018':[{'code':t['code'],'name':NAMES.get(t['code'],''),'cat':cat(t['code'],NAMES.get(t['code'],'')),
                       'buy':t['buy'],'end':t['end'],'ret':t['ret'],'reason':t.get('reason','')}
                      for t in trades if t['buy'][:4]=='2018'],
        'allTrades':[{'code':t['code'],'name':NAMES.get(t['code'],''),'cat':cat(t['code'],NAMES.get(t['code'],'')),
                      'buy':t['buy'],'end':t['end'],'ret':t['ret']} for t in trades],
    }
    print(f'[{tag}] 池{len(codes)} 交易{len(trades)} 累计{rot["cumulative"]}% 回撤{rot["maxDrawdown"]}%')
    print(f'[{tag}] 品类贡献:', {k:v['contrib'] for k,v in sorted(res['byCat'].items(), key=lambda kv:-kv[1]['contrib'])})
    print(f'[{tag}] 2018交易:', res['trades2018'])
    return res

if __name__ == '__main__':
    out = {}
    out['精选池'] = analyze(os.path.join(HIST,'kline_tdx_2015_2026.json'), '精选池')
    out['真实池'] = analyze(os.path.join(HIST,'kline_real_pool.json'), '真实池')
    json.dump(out, open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[saved]', OUT)
