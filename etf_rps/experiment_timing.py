# -*- coding: utf-8 -*-
"""买入时点对照实验: T+1开盘买 vs T日14:50尾盘买(收盘价近似)
其余规则完全沿用 engine_v2.build_replay, 不改动主引擎/缓存。
"""
import json, sys
sys.path.insert(0, '.')
from engine_v2 import load_snapshots, is_t0

snaps = load_snapshots()
codes = json.load(open('data/codes.json', encoding='utf-8'))

# 名称映射(从已有回测缓存取, 避免联网)
names = {}
for f in ['data/replay_cache.json', 'data/replay_gap_cache.json']:
    try:
        r = json.load(open(f, encoding='utf-8'))
        for t in r['trades']:
            names[t['code']] = t['name']
    except Exception:
        pass

top5 = []
for snap in snaps:
    order = sorted(snap['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)[:5]
    top5.append(set(c for c, _ in order))

SAFE = '511880'


def replay(mode='next_open', gap_limit=0, chase_limit=0):
    """mode: next_open=T日信号T+1开盘买 | same_close=T日信号当日14:50尾盘买"""
    trades, eq_curve, skipped = [], [], []
    holding, pending = None, None
    in_safe = False
    equity, equity_safe = 1.0, 1.0

    for i, snap in enumerate(snaps):
        date = snap['date']
        price, ma, high = snap['px'], snap['ma20'], snap.get('high', {})
        prev_px = snaps[i-1]['px'] if i > 0 else {}
        open_px = snap.get('open', {})

        # --- 买入: next_open 模式处理昨日 pending ---
        if mode == 'next_open' and pending and not holding:
            c = pending['code']
            px = open_px.get(c) or price.get(c)
            gap_pct = 0.0
            pc = prev_px.get(c)
            if px and pc:
                gap_pct = (px / pc - 1) * 100
            if gap_limit and gap_pct > gap_limit:
                skipped.append({'date': date, 'code': c, 'chg': round(gap_pct, 2)})
            elif px:
                holding = {'code': c, 'name': names.get(c, c), 'buy': date,
                           'buy_px': px, 'peak': max(px, high.get(c, px)),
                           'i': i, 't0': is_t0(c, names.get(c, c)), 'status': '持有中'}
                holding.update(pending['sig'])
                if in_safe:
                    in_safe = False
            pending = None

        # --- 盯市(先更新净值, 再判卖出) ---
        day_eq = day_eq_safe = 0.0
        if holding:
            c = holding['code']
            px = price.get(c)
            if px:
                base = holding.get('last_px', holding['buy_px'])
                if base > 0:
                    day_eq = px / base - 1
                    holding['last_px'] = px
                day_eq_safe = day_eq
        elif SAFE in prev_px and SAFE in price and prev_px[SAFE] > 0:
            day_eq_safe = price[SAFE] / prev_px[SAFE] - 1
        equity *= (1 + day_eq)
        equity_safe *= (1 + day_eq_safe)

        # --- 卖出检查(T+1约束) ---
        if holding:
            c = holding['code']
            cur_px = price.get(c)
            peak = holding['peak']
            hi = high.get(c, cur_px)
            if hi and hi > peak:
                holding['peak'] = peak = hi
            sell, reason = False, ''
            can_sell = holding.get('t0', False) or i > holding['i']
            if can_sell:
                if cur_px and peak > 0 and (peak - cur_px) / peak >= 0.06:
                    sell, reason = True, '回撤6%'
                elif c in ma and cur_px and cur_px < ma[c]:
                    sell, reason = True, '跌破MA20'
            if sell:
                ret = (cur_px / holding['buy_px'] - 1) * 100
                holding.update({'end': date, 'sell_px': cur_px, 'ret': round(ret, 2),
                                'days': i - holding['i'], 'reason': reason, 'status': '已结束'})
                trades.append(holding)
                holding = None
                in_safe = True

        # --- 买入信号 + same_close 即时成交 ---
        if not holding and not pending and i >= 2:
            cand = None
            for c in codes:
                rv = snap['rps'].get(c, {})
                if rv.get('20', 0) > 95 and rv.get('60', 0) > 80:
                    streak5 = 0
                    for j in range(i, -1, -1):
                        if c in top5[j]:
                            streak5 += 1
                        else:
                            break
                    if streak5 >= 3:
                        score = rv.get('20', 0) + rv.get('60', 0) + rv.get('5', 0)
                        if cand is None or score > cand[1]:
                            cand = (c, score, {
                                'sigDate': date, 'sigR20': rv.get('20', 0),
                                'sigR60': rv.get('60', 0), 'sigR5': rv.get('5', 0),
                                'sigStreak5': streak5, 'sigScore': round(score, 1)})
            if cand:
                if mode == 'next_open':
                    pending = {'code': cand[0], 'sig': cand[2]}
                else:
                    c = cand[0]
                    px = price.get(c)
                    pc = prev_px.get(c)
                    chg = (px / pc - 1) * 100 if px and pc else 0.0
                    if chase_limit and chg > chase_limit:
                        skipped.append({'date': date, 'code': c, 'chg': round(chg, 2)})
                    elif px:
                        # 尾盘买入: peak 初始=买入价(当日高点已过, 不能算持仓期峰值)
                        holding = {'code': c, 'name': names.get(c, c), 'buy': date,
                                   'buy_px': px, 'peak': px, 'i': i,
                                   't0': is_t0(c, names.get(c, c)), 'status': '持有中'}
                        holding.update(cand[2])
                        if in_safe:
                            in_safe = False

        eq_curve.append({'date': date, 'eq': round(equity, 4),
                         'eqSafe': round(equity_safe, 4),
                         'pos': holding['code'] if holding else SAFE})

    closed = [t for t in trades if t['status'] == '已结束']
    rets = [t['ret'] for t in closed]
    peak_v, mdd = 1.0, 0.0
    for p in eq_curve:
        peak_v = max(peak_v, p['eq'])
        mdd = min(mdd, p['eq'] / peak_v - 1)
    return {
        'cum': round((equity - 1) * 100, 1),
        'cumSafe': round((equity_safe - 1) * 100, 1),
        'mdd': round(mdd * 100, 1),
        'rounds': len(trades),
        'win': round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1) if rets else 0,
        'avgDays': round(sum(t['days'] for t in closed) / len(closed), 1) if closed else 0,
        'worst': round(min(rets), 1) if rets else 0,
        'trades': trades, 'eq_curve': eq_curve, 'skipped': skipped,
    }


def show(trades, code, prefix=''):
    hits = [(t['buy'], t['buy_px'], t.get('end'), t.get('sell_px'), t.get('ret'))
            for t in trades if t['code'] == code]
    for h in hits:
        print(f'  {prefix}{code} 买{h[0]}@{h[1]} 卖{h[2]}@{h[3]} {h[4]:+.1f}%')


print(f'{"方案":<28}{"累计":>8}{"避险":>8}{"MDD":>9}{"轮次":>6}{"胜率":>7}{"均持":>7}{"最差单笔":>9}')
print('-' * 84)
configs = [
    ('next_open', 0,   0,   '① T+1开盘买(原版)'),
    ('next_open', 1.0, 0,   '② T+1开盘买+高开>1%不买'),
    ('same_close', 0,  0,   '③ T日14:50尾盘买'),
    ('same_close', 0,  3.0, '④ 尾盘买+当日涨>3%不追'),
    ('same_close', 0,  5.0, '⑤ 尾盘买+当日涨>5%不追'),
]
results = {}
for mode, gap, chase, label in configs:
    r = replay(mode, gap, chase)
    results[label[0]] = r
    print(f'{label:<28}{r["cum"]:>7}%{r["cumSafe"]:>7}%{r["mdd"]:>8}%{r["rounds"]:>6}{r["win"]:>6}%{r["avgDays"]:>7}{r["worst"]:>8}%')

print()
print('=== 关键大亏单对比 ===')
for key in ['①③', '④']:
    pass
for code in ['159516', '516620', '501018']:
    print(f'[{code}]')
    for lab in ['①', '②', '③', '④', '⑤']:
        show(results[lab]['trades'], code, prefix=f'{lab} ')

print()
print('=== 尾盘买 vs 开盘买: 成交价差异分布(同标的同信号日) ===')
a = {t['sigDate']: t for t in results['①']['trades'] if t.get('sigDate')}
b = {t['sigDate']: t for t in results['③']['trades'] if t.get('sigDate')}
common = sorted(set(a) & set(b))
diffs = []
for d in common:
    ta, tb = a[d], b[d]
    if ta['code'] != tb['code']:
        continue
    # 开盘买价 vs 当日收盘买价
    open_buy = ta['buy_px']
    close_buy = tb['buy_px']
    diffs.append((d, ta['code'], open_buy, close_buy, (close_buy/open_buy - 1)*100,
                  ta.get('ret', 0), tb.get('ret', 0)))
print(f'同信号同标的笔数: {len(diffs)}')
if diffs:
    ds = [x[4] for x in diffs]
    print(f'收盘买相对开盘买: 平均{sum(ds)/len(ds):+.2f}%  中位{sorted(ds)[len(ds)//2]:+.2f}%  '
          f'更贵{sum(1 for x in ds if x>0)}笔/更便宜{sum(1 for x in ds if x<0)}笔')
    print('差异最大5笔:')
    for x in sorted(diffs, key=lambda y: abs(y[4]), reverse=True)[:5]:
        print(f'  {x[0]} {x[1]} 开盘{x[2]} 收盘{x[3]} 差{x[4]:+.2f}% | 开盘版{x[5]:+.1f}% 尾盘版{x[6]:+.1f}%')
