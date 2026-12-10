#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断实验: 候选选择规则对轮动策略收益的影响

同一份截面数据、同一套买卖规则, 只改「符合条件有多只时选哪只」的排序公式:
  A 本地现状 = RPS20 + RPS60 + RPS5
  B 原站趋势分 = RPS20 * streak(R20>=90连续天数) + RPS20 * top10streak * 0.5
  C 趋势分 + 高开1%过滤
  D 纯 RPS20 最高

注意: 趋势分版并未抓到 515880 在 2025-07-02 那笔 +66.6% 的行情;
收益差异来自整体选股质量提升, 不是某一笔大赢家.
输出 data/selection_compare.json 供 dashboard 展示.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from engine_v2 import load_snapshots, is_t0, DATA, CODES_JSON

S = load_snapshots()
codes = json.load(open(CODES_JSON, encoding='utf-8'))
names = {}
try:
    r = json.load(open(os.path.join(DATA, 'replay_cache.json'), encoding='utf-8'))
    for t in r['trades']: names[t['code']] = t['name']
except Exception: pass

# 预计算每日 top5 / 排名 / streak / top10streak / 趋势分
top5 = []
trend = []   # 每日 code -> 趋势分
for i, s in enumerate(S):
    order = sorted(s['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)
    top5.append(set(c for c, _ in order[:5]))
    rank = {c: j + 1 for j, (c, _) in enumerate(order)}
    td = {}
    for c, rv in s['rps'].items():
        r20 = rv.get('20', 0)
        st = 0
        for j in range(i, -1, -1):
            if S[j]['rps'].get(c, {}).get('20', 0) >= 90: st += 1
            else: break
        t10 = 0
        for j in range(i, -1, -1):
            o = sorted(S[j]['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)
            rk = next((k + 1 for k, (cc, _) in enumerate(o) if cc == c), 999)
            if rk <= 10: t10 += 1
            else: break
        td[c] = round(r20 * st + r20 * t10 * 0.5, 1)
    trend.append(td)


def run(mode='score', gap_limit=0):
    trades = []; holding = None; pending = None; equity = 1.0
    for i, s in enumerate(S):
        px = s['px']; hi = s.get('high', {}); op = s.get('open', {})
        prev = S[i-1]['px'] if i > 0 else {}
        if pending and not holding:
            c = pending['code']; bpx = op.get(c) or px.get(c)
            if bpx:
                g = (bpx/prev.get(c, bpx)-1)*100 if prev.get(c) else 0
                if not (gap_limit and g > gap_limit):
                    holding = {'code': c, 'buy': s['date'], 'buy_px': bpx,
                               'peak': max(bpx, hi.get(c, bpx)), 'i': i,
                               't0': is_t0(c, names.get(c, c)), 'status': '持有中'}
            pending = None
        day = 0.0
        if holding:
            p = px.get(holding['code'])
            if p:
                base = holding.get('last', holding['buy_px'])
                if base > 0: day = p/base - 1
                holding['last'] = p
        equity *= (1+day)
        if holding:
            c = holding['code']; p = px.get(c)
            h = hi.get(c, p)
            if h and h > holding['peak']: holding['peak'] = h
            can = holding['t0'] or i > holding['i']
            reason = ''
            if can and p:
                if holding['peak'] > 0 and (holding['peak']-p)/holding['peak'] >= 0.06: reason = '回撤6%'
                elif c in s['ma20'] and p < s['ma20'][c]: reason = '跌破MA20'
            if reason:
                holding.update({'end': s['date'], 'ret': round((p/holding['buy_px']-1)*100, 2),
                                'days': i-holding['i'], 'reason': reason, 'status': '已结束'})
                trades.append(holding); holding = None
        if not holding and not pending and i >= 2:
            cand = None
            for c in codes:
                rv = s['rps'].get(c, {})
                if rv.get('20', 0) > 95 and rv.get('60', 0) > 80:
                    st = 0
                    for j in range(i, -1, -1):
                        if c in top5[j]: st += 1
                        else: break
                    if st >= 3:
                        if mode == 'score': sc = rv.get('20', 0)+rv.get('60', 0)+rv.get('5', 0)
                        elif mode == 'trend': sc = trend[i].get(c, 0)
                        elif mode == 'rps20': sc = rv.get('20', 0)
                        if cand is None or sc > cand[1]: cand = (c, sc)
            if cand: pending = {'code': cand[0]}
    eqmul = 1.0
    for t in trades: eqmul *= 1+t['ret']/100
    closed = [t for t in trades if t['status']=='已结束']
    ds = [t['days'] for t in closed]
    return {
        'trade_eq': round((eqmul-1)*100, 1), 'daily_eq': round((equity-1)*100, 1),
        'rounds': len(closed), 'avgDays': round(sum(ds)/len(ds), 1) if ds else 0,
        'wins': sum(1 for t in closed if t['ret']>0),
        'big': sorted([t['ret'] for t in closed], reverse=True)[:5],
        'trades': closed,
    }

CASES = [
    ('A 旧规则(R20+R60+R5)', 'score', 0, '旧规则', 'RPS20 + RPS60 + RPS5 求和，偏好各周期都高的标的'),
    ('B 原站趋势分', 'trend', 0, '当前主策略', 'RPS20×连续强势天数 + RPS20×连续前10天数×0.5，偏好强势持续最久的标的'),
    ('C 趋势分+高开1%过滤', 'trend', 1.0, '不推荐', '在趋势分基础上叠加高开>1%不买，会砍掉部分强势启动日'),
    ('D 纯R20最高', 'rps20', 0, '参考', '只按 RPS20 最高选，忽略持续性与其它周期'),
]

print('=== 候选选择规则实验 ===')
print(f"{'模式':<28}{'连乘':>9}{'逐日':>9}{'轮次':>6}{'均持仓':>8}{'胜':>5}  前5大赢家")
out = []
for label, mode, gl, tag, desc in CASES:
    r = run(mode, gl)
    print(f"{label:<28}{r['trade_eq']:>8}%{r['daily_eq']:>8}%{r['rounds']:>6}{r['avgDays']:>8}{r['wins']:>5}  {r['big']}")
    if mode == 'trend':
        print('   B是否抓到515880 7-02:', any(t['code']=='515880' and t['buy']=='2025-07-02' for t in r['trades']))
    # 大赢家明细(代码/名称/买入日/收益/天数)
    bigs = sorted(r['trades'], key=lambda t: -t['ret'])[:5]
    out.append({
        'label': label, 'mode': mode, 'gapLimit': gl, 'tag': tag, 'desc': desc,
        'tradeEq': r['trade_eq'], 'dailyEq': r['daily_eq'],
        'rounds': r['rounds'], 'avgDays': r['avgDays'],
        'wins': r['wins'], 'winRate': round(r['wins']/r['rounds']*100, 1) if r['rounds'] else 0,
        'big': [round(x, 2) for x in r['big']],
        'bigTrades': [{'code': t['code'], 'name': names.get(t['code'], t['code']),
                       'buy': t['buy'], 'ret': t['ret'], 'days': t['days']}
                      for t in bigs],
    })

meta = {
    'start': S[0]['date'], 'end': S[-1]['date'], 'sections': len(S), 'pool': len(codes),
    'buyRule': 'RPS20>95 且 RPS60>80 且 RPS20连续3日进前5；T+1开盘买入',
    'sellRule': '持仓期最高价回撤6% 或 跌破MA20；T+1禁卖(T+0除外)',
    'trendFormula': '趋势分 = RPS20 × 连续(RPS20≥90)天数 + RPS20 × 连续前10天数 × 0.5',
    'netValueNote': '连乘=每笔收益连乘、空仓不计；逐日=逐日盯市含空仓日。原站采用连乘口径。',
    'caveat': '趋势分版约75轮、原站41轮，买卖时点仍有细节差异；收益为历史回测，非未来承诺。最大回撤未纳入本对比。',
    'debunked': '趋势分版并未抓到 2025-07-02 的 515880(+66.6%)；差异来自整体选股质量，非单笔神操作。',
}
json.dump({'meta': meta, 'cases': out},
          open(os.path.join(DATA, 'selection_compare.json'), 'w', encoding='utf-8'),
          ensure_ascii=False, indent=1)
print('\nsaved data/selection_compare.json')
