# -*- coding: utf-8 -*-
"""隔离试算：轮动策略(RPS)买入时按历史单位净值过滤高溢价ETF，剔除后顺延下一名。
不改 engine_v2.py / replay_cache.json / 看板。
溢价率 = 信号日收盘价 / 信号日单位净值 - 1；净值缺失不过滤。
"""
import bisect
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)
from engine_v2 import precompute_trend, is_t0  # noqa: E402

SNAPS = json.load(open(os.path.join(DATA, 'rps_history.json'), encoding='utf-8'))
CODES = json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8'))
NAMES = {r['code']: r['tencent'] for r in
         json.load(open(os.path.join(DATA, 'etf_names_verified.json'),
                        encoding='utf-8'))['rows']}
NAV_RAW = json.load(open(os.path.join(DATA, 'nav_all.json'), encoding='utf-8'))
NAV = {c: (sorted(v.keys()), v) for c, v in NAV_RAW.items() if v}


def premium(code, date, px):
    if code not in NAV or not px:
        return None
    ds, vs = NAV[code]
    i = bisect.bisect_right(ds, date) - 1
    if i < 0:
        return None
    nav = vs[ds[i]]
    return (px / nav - 1) * 100 if nav > 0 else None


def replay(thr=None, trend_data=None):
    """复刻 engine_v2.build_replay，唯一差异=买入候选按趋势分排序后剔除溢价>thr者。"""
    if trend_data is None:
        trend_data = precompute_trend(SNAPS)
    top5, top10, order_by_day, trend = trend_data
    trades, switches, eq_curve = [], [], []
    holding, pending, equity = None, None, 1.0
    blocked = []
    for i, snap in enumerate(SNAPS):
        date, price, ma = snap['date'], snap['px'], snap['ma20']
        high = snap.get('high', {})
        prev_px = SNAPS[i - 1]['px'] if i > 0 else {}
        open_px = snap.get('open', {})
        # T+1 买入执行
        if pending and not holding:
            c = pending['code']
            px = open_px.get(c) or price.get(c)
            if px:
                gap_pct = (px / prev_px[c] - 1) * 100 if prev_px.get(c) else 0.0
                switches.append({'date': date, 'from': '现金', 'to': c,
                                 'name': NAMES.get(c, c), 'type': '买入股票ETF'})
                holding = {'code': c, 'name': NAMES.get(c, c), 'buy': date,
                           'buy_px': px, 'peak': max(px, high.get(c, px)),
                           'i': i, 't0': is_t0(c, NAMES.get(c, c)),
                           'status': '持有中', 'gapPct': round(gap_pct, 2)}
                holding.update(pending['sig'])
                # 实际买入时溢价（信号日口径）
                pp = premium(c, pending['sig']['sigDate'], price.get(c))
                holding['buyPremium'] = round(pp, 2) if pp is not None else None
            pending = None
        # 盯市
        day_eq = 0.0
        if holding:
            c, px = holding['code'], price.get(holding['code'])
            if px:
                base = holding.get('last_px', holding['buy_px'])
                if base > 0:
                    day_eq = px / base - 1
                    holding['last_px'] = px
        equity *= (1 + day_eq)
        # 卖出
        if holding:
            c = holding['code']
            cur_px, peak = price.get(c), holding['peak']
            hi = high.get(c, cur_px)
            if hi and hi > peak:
                holding['peak'] = peak = hi
            sell, reason = False, ''
            if holding.get('t0', False) or i > holding['i']:
                if cur_px and peak > 0 and (peak - cur_px) / peak >= 0.06:
                    sell, reason = True, '回撤6%'
                elif c in ma and cur_px and cur_px < ma[c]:
                    sell, reason = True, '跌破MA20'
            if sell:
                ret = (cur_px / holding['buy_px'] - 1) * 100
                holding.update({'end': date, 'sell_px': cur_px, 'ret': round(ret, 2),
                                'days': i - holding['i'], 'reason': reason,
                                'status': '已结束'})
                trades.append(holding)
                holding = None
                switches.append({'date': date, 'from': c, 'to': '现金',
                                 'name': NAMES.get(c, c), 'type': '卖出转现金',
                                 'reason': reason})
        # 买入信号：空仓时，合格候选按趋势分降序，溢价>thr剔除后顺延
        if not holding and not pending and i >= 2:
            qualified = []
            for c in CODES:
                rv = snap['rps'].get(c, {})
                if rv.get('20', 0) > 95 and rv.get('60', 0) > 80:
                    streak5 = 0
                    for j in range(i, -1, -1):
                        if c in top5[j]:
                            streak5 += 1
                        else:
                            break
                    if streak5 >= 3:
                        score = trend[i].get(c, 0)
                        qualified.append((c, score, streak5, rv))
            qualified.sort(key=lambda x: (-x[1], x[0]))
            chosen = None
            for c, score, streak5, rv in qualified:
                pp = premium(c, date, price.get(c))
                if thr is not None and pp is not None and pp > thr:
                    blocked.append({'date': date, 'code': c, 'premium': round(pp, 2),
                                    'score': round(score, 1)})
                    continue
                chosen = (c, score, streak5, rv)
                break
            if chosen:
                c, score, streak5, rv = chosen
                pending = {'code': c, 'sig': {
                    'sigDate': date, 'sigR20': rv.get('20', 0),
                    'sigR60': rv.get('60', 0), 'sigR5': rv.get('5', 0),
                    'sigStreak5': streak5, 'sigScore': round(score, 1),
                    'sigRule': '趋势分'}}
        eq_curve.append({'date': date, 'eq': round(equity, 4),
                         'pos': holding['code'] if holding else 'CASH'})
    closed = [t for t in trades if t['status'] == '已结束']
    rets = [t['ret'] for t in closed]
    peak_v, mdd = 1.0, 0.0
    for p in eq_curve:
        peak_v = max(peak_v, p['eq'])
        mdd = min(mdd, p['eq'] / peak_v - 1)
    return {
        'cumulative': round((equity - 1) * 100, 1), 'maxDrawdown': round(mdd * 100, 1),
        'rounds': len(closed), 'wins': sum(1 for r in rets if r > 0),
        'winRate': round(100 * sum(1 for r in rets if r > 0) / len(rets), 1) if rets else 0,
        'avgDays': round(sum(t['days'] for t in closed) / len(closed), 1) if closed else 0,
        'trades': trades, 'blocked': blocked, 'curve': eq_curve,
    }


def main():
    td = precompute_trend(SNAPS)
    base = replay(None, td)
    print('基准复刻: 累计%.1f%% 回撤%.1f%% 轮次%d 胜率%.1f%%' %
          (base['cumulative'], base['maxDrawdown'], base['rounds'], base['winRate']))
    print('replay_cache: 累计219.0%% 回撤-39.9%% 轮次71 胜率50.7%%')
    print('\n[基准买入溢价分布]')
    prems = [(t['buy'], t['code'], t.get('buyPremium')) for t in base['trades']]
    valid = [p for _, _, p in prems if p is not None]
    for thr in (2, 3, 5, 10, 20):
        n = sum(1 for p in valid if p > thr)
        print(f'  买入时溢价>{thr}%: {n}笔 / {len(valid)}笔有净值')
    top = sorted([x for x in prems if x[2] is not None],
                 key=lambda x: -x[2])[:15]
    print('  溢价最高的买入:')
    for buy, code, p in top:
        print(f'    {buy} {code} 溢价{p:+.1f}%')

    print('\n[过滤顺延对比]')
    print('%-14s %9s %9s %8s %8s %8s' %
          ('方案', '累计%', '回撤%', '轮次', '胜率%', '剔除'))
    rows = []
    for thr in (2, 3, 5, 10, 20):
        r = replay(thr, td)
        rows.append((thr, r))
        print('%-14s %9.1f %9.1f %8d %8.1f %8d' %
              (f'溢>{thr}%剔除', r['cumulative'], r['maxDrawdown'],
               r['rounds'], r['winRate'], len(r['blocked'])), flush=True)
    print('\n[相对基准]')
    for thr, r in rows:
        print('溢>%d%%: 累计%+.1f 回撤%+.1f 轮次%+d 胜率%+.1f' %
              (thr, r['cumulative'] - base['cumulative'],
               r['maxDrawdown'] - base['maxDrawdown'],
               r['rounds'] - base['rounds'], r['winRate'] - base['winRate']))
    out = os.path.join(DATA, 'rotation_premium_compare.json')
    json.dump({f'thr{thr}': r for thr, r in rows},
              open(out, 'w', encoding='utf-8'), ensure_ascii=False)
    print('\n明细已保存:', out)


if __name__ == '__main__':
    main()
