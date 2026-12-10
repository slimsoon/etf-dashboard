#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
诊断: 原站 +186.9% vs 本地 +81.4% 的差异归因实验

控制变量逐项测试 (全部用同一份 rps_history.json 截面, 同买入规则):
  A. 基准(本地口径): 回撤基准=日内最高价, 逐日盯市净值
  B. 回撤基准=收盘最高价 (避免盘中插针洗出)
  C. 净值口径=每笔连乘, 空仓期不计 (原站口径)
  D. B+C 组合
  E. 池子缩到原站178只相关 (用RPS60可用性筛选, 近似)

买入价统一用 T+1 开盘价; 另有 closing 对照组。
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from engine_v2 import load_snapshots, is_t0, DATA, CODES_JSON, HIST_RPS, LONG_CACHE

snaps = load_snapshots()
names = {}
try:
    import urllib.request
    # 名称从 rps_history 无, 用缓存 codes + kline 反推; 名称不影响规则, 只影响 T+0 判定
    # 读 names 从已存在的 portfolio_cache / replay trades
    r = json.load(open(os.path.join(DATA, 'replay_cache.json'), encoding='utf-8'))
    for t in r['trades']:
        names[t['code']] = t['name']
except Exception:
    pass
codes = json.load(open(CODES_JSON, encoding='utf-8'))

# 每日 top5
top5 = []
for s in snaps:
    order = sorted(s['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)[:5]
    top5.append(set(c for c, _ in order))


def run(peak_mode='high', buy_price='open', gap_limit=0, universe=None):
    """peak_mode: high=日内高(本地默认) / close=收盘高;
       buy_price: open=T+1开盘 / close=T+1收盘;
       universe: None=全池 / set 限定"""
    ucodes = [c for c in codes if universe is None or c in universe]
    trades = []
    holding = None
    pending = None
    equity = 1.0
    curve = []
    for i, s in enumerate(snaps):
        px = s['px']; high = s.get('high', {}); op = s.get('open', {})
        prev_px = snaps[i-1]['px'] if i > 0 else {}
        if pending and not holding:
            c = pending['code']
            if buy_price == 'open':
                bpx = op.get(c) or px.get(c)
            else:
                bpx = px.get(c)
            if bpx:
                pc = prev_px.get(c)
                gap = (bpx/pc-1)*100 if pc and bpx else 0
                if not (gap_limit and gap > gap_limit):
                    peak0 = high.get(c, bpx) if peak_mode == 'high' else bpx
                    holding = {'code': c, 'buy': s['date'], 'buy_px': bpx,
                               'peak': max(bpx, peak0), 'i': i,
                               't0': is_t0(c, names.get(c, c)), 'status': '持有中'}
            pending = None
        # 盯市
        day = 0.0
        if holding:
            c = holding['code']; p = px.get(c)
            if p:
                base = holding.get('last', holding['buy_px'])
                if base > 0: day = p/base - 1
                holding['last'] = p
        equity *= (1+day)
        # 卖出
        if holding:
            c = holding['code']; p = px.get(c)
            hi = high.get(c, p) if peak_mode=='high' else p
            if hi and hi > holding['peak']: holding['peak'] = hi
            can = holding['t0'] or i > holding['i']
            reason = ''
            if can and p:
                if holding['peak'] > 0 and (holding['peak']-p)/holding['peak'] >= 0.06:
                    reason = '回撤6%'
                elif c in s['ma20'] and p < s['ma20'][c]:
                    reason = '跌破MA20'
            if reason:
                holding.update({'end': s['date'], 'ret': round((p/holding['buy_px']-1)*100,2),
                                'days': i-holding['i'], 'reason': reason, 'status':'已结束'})
                trades.append(holding); holding = None
        # 买入信号
        if not holding and not pending and i >= 2:
            cand = None
            for c in ucodes:
                rv = s['rps'].get(c, {})
                if rv.get('20',0) > 95 and rv.get('60',0) > 80:
                    st = 0
                    for j in range(i,-1,-1):
                        if c in top5[j]: st += 1
                        else: break
                    if st >= 3:
                        score = rv.get('20',0)+rv.get('60',0)+rv.get('5',0)
                        if cand is None or score > cand[1]: cand = (c,score)
            if cand: pending = {'code': cand[0]}
        curve.append(equity)
    # 连乘收益(原站口径)
    eqmul = 1.0
    for t in trades: eqmul *= 1+t['ret']/100
    closed = [t for t in trades if t['status']=='已结束']
    days = [t['days'] for t in closed]
    wins = sum(1 for t in closed if t['ret']>0)
    big = sum(1 for t in closed if t['ret']>=20)
    return {
        'trade_eq': round((eqmul-1)*100,1),
        'daily_eq': round((equity-1)*100,1),
        'rounds': len(closed),
        'avgDays': round(sum(days)/len(days),1) if days else 0,
        'winRate': round(wins/len(closed)*100,1) if closed else 0,
        'bigWins': big,
        'best': max([t['ret'] for t in closed], default=0),
        'worst': min([t['ret'] for t in closed], default=0),
        'trades': closed,
    }

experiments = [
    ('A 本地基准(日内高/开盘买/逐日)', dict(peak_mode='high', buy_price='open')),
    ('B 改收盘高作回撤基准', dict(peak_mode='close', buy_price='open')),
    ('C 改T+1收盘买', dict(peak_mode='high', buy_price='close')),
    ('D 收盘高+收盘买', dict(peak_mode='close', buy_price='close')),
    ('E 收盘高+开盘买+高开1%过滤', dict(peak_mode='close', buy_price='open', gap_limit=1.0)),
]
print('=== 差异归因实验 (同截面/同买入信号规则) ===')
print(f'截面 {len(snaps)} 天, 池 {len(codes)} 只')
print(f"{'实验':<34}{'连乘收益':>10}{'逐日收益':>10}{'轮次':>6}{'均持仓':>8}{'胜率':>8}{'大赢家':>8}{'最好':>8}{'最差':>8}")
results = {}
for label, kwargs in experiments:
    r = run(**kwargs)
    results[label] = r
    print(f"{label:<34}{r['trade_eq']:>9}%{r['daily_eq']:>9}%{r['rounds']:>6}{r['avgDays']:>8}{r['winRate']:>7}%{r['bigWins']:>8}{r['best']:>7}%{r['worst']:>7}%")

out = {k: {kk: vv for kk, vv in v.items() if kk != 'trades'} for k, v in results.items()}
json.dump(out, open(os.path.join(DATA, 'experiment_gap_result.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
print('\n[done] data/experiment_gap_result.json')
