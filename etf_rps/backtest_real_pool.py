#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实池 vs 幸存者池: 同口径轮动策略逐年对比(隔离, 不动现役文件)。
真实池=通达信全部ETF代码段(剔511货币)1496只, 动态池按当天有数据自动处理。
幸存者池=现役精选138只。两者用完全相同快照/趋势/回放逻辑。"""
import os, sys, json, struct
from collections import Counter

ETF = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(ETF)
MOM = os.path.join(ROOT, 'etf_momentum_rotation')
HIST = os.path.join(MOM, 'results_hist')
TDX = 'D:/soft/zd_gfzq_new/vipdoc'
YEARS = [str(y) for y in range(2015, 2027)]

sys.path.insert(0, ETF)
import engine_v2 as ev
ev.NAV_CACHE = os.path.join(HIST, '_no_nav.json'); ev._NAV = {}
names = {r['code']: r['tencent'] for r in json.load(open(os.path.join(ETF, 'data', 'etf_names_verified.json'), encoding='utf-8'))['rows']}


def build_snapshots(klines, codes, start='2015-01-01', min_n=5):
    series = {}
    for c in codes:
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
        rets = {}; px_now = {}; high_now = {}; open_now = {}; ma20 = {}
        for c, s in series.items():
            i = s['idx'].get(date)
            if i is None:
                continue
            prices = s['prices']; cur = prices[i]
            px_now[c] = cur; high_now[c] = s['high'][i]; open_now[c] = s['open'][i]
            r = {}
            for p in ev.RPS_PERIODS:
                if i > p:
                    base = prices[i - p]
                    if base > 0:
                        r[p] = (cur / base - 1) * 100
            if r:
                rets[c] = r
            if i >= 19:
                ma20[c] = sum(prices[i - 19:i + 1]) / 20
        rps = {}
        for p in ev.RPS_PERIODS:
            valid = [(c, v[p]) for c, v in rets.items() if p in v]
            valid.sort(key=lambda x: x[1], reverse=True)
            n = len(valid)
            for i, (c, _) in enumerate(valid):
                rps.setdefault(c, {})[str(p)] = round(100.0 * (n - 1 - i) / max(n - 1, 1), 1)
        snaps.append({'date': date, 'rps': rps, 'ma20': ma20, 'px': px_now, 'high': high_now, 'open': open_now})
    return snaps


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


def read_idx(mkt, c):
    p = f'{TDX}/{mkt}/lday/{mkt}{c}.day'; out = {}
    with open(p, 'rb') as f:
        while True:
            b = f.read(32)
            if len(b) < 32:
                break
            d, o, h, l, cl, amt, v, r = struct.unpack('<IiiiifII', b)
            out[f'{d//10000:04d}-{d//100%100:02d}-{d%100:02d}'] = cl / 100
    return out


def idx_yearly():
    res = {}
    for nm, m, c in [('上证指数','sh','000001'), ('沪深300','sh','000300'), ('创业板指','sz','399006')]:
        s = read_idx(m, c); base = s.get('2015-01-05'); r = {}
        for y in YEARS:
            ds = sorted(d for d in s if d.startswith(y))
            v = s[ds[-1]]; r[y] = round((v / base - 1) * 100, 2); base = v
        res[nm] = r
    return res


def run_pool(kl_path, tag):
    kl = json.load(open(kl_path, encoding='utf-8'))
    codes = sorted(kl.keys())
    snaps = build_snapshots(kl, codes)
    print(f'[{tag}] 池{len(codes)}只 快照{len(snaps)}日 {snaps[0]["date"]}~{snaps[-1]["date"]} '
          f'首日有效{len(snaps[0]["rps"])}只 末年有效{len(snaps[-1]["rps"])}只')
    td = ev.precompute_trend(snaps)
    rot = ev.build_replay(snaps, names, codes, gap_limit=0, save=False, trend_data=td)
    rotg = ev.build_replay(snaps, names, codes, gap_limit=ev.GAP_LIMIT, save=False, trend_data=td)
    print(f'[{tag}] 基准 累计{rot["cumulative"]}% 回撤{rot["maxDrawdown"]}% 轮次{rot["rounds"]} 胜率{rot["winRate"]}%')
    print(f'[{tag}] 高开 累计{rotg["cumulative"]}% 回撤{rotg["maxDrawdown"]}% 轮次{rotg["rounds"]} 胜率{rotg["winRate"]}%')
    return {'基准': yearly(rot['curve']), '高开': yearly(rotg['curve']),
            '基准汇总': {'累计': rot['cumulative'], '回撤': rot['maxDrawdown'], '轮次': rot['rounds'], '胜率': rot['winRate']},
            '高开汇总': {'累计': rotg['cumulative'], '回撤': rotg['maxDrawdown'], '轮次': rotg['rounds'], '胜率': rotg['winRate']},
            '池规模': len(codes)}


res = {}
res['真实池'] = run_pool(os.path.join(HIST, 'kline_real_pool.json'), '真实池')
res['幸存者池'] = run_pool(os.path.join(HIST, 'kline_tdx_2015_2026.json'), '幸存者池')
res['指数'] = idx_yearly()

out = os.path.join(HIST, 'real_pool_compare.json')
json.dump(res, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print('\n[逐年对比 基准]')
print('年份   指数(沪深300)  真实池轮动  幸存池轮动   差(真实-幸存)')
for y in YEARS:
    a = res['真实池']['基准'].get(y); b = res['幸存者池']['基准'].get(y)
    if a is None or b is None:
        continue
    print(f'{y}  {res["指数"]["沪深300"][y]:>10}  {a:>10}  {b:>10}  {a-b:>+10.2f}')
print('[saved]', out)
