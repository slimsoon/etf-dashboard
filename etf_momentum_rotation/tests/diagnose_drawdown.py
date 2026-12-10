# -*- coding: utf-8 -*-
"""诊断动量轮动近期(近1月/近1季)表现差的根因。
只读基准结果CSV，不修改任何产物。
1) 滚动窗口收益(近5/10/20/40/60/120交易日) + 同期ETF池等权基准
2) 最大回撤区间定位 + 区间内持仓
3) 逐笔亏损交易归因(买入日/卖出日/标的/盈亏/原因)
"""
import os, csv
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES = os.path.join(ROOT, 'results')
RPS = os.path.join(os.path.dirname(ROOT), 'etf_rps', 'data')


def load_pos():
    rows = []
    with open(os.path.join(RES, 'daily_positions.csv'), encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            rows.append({'date': r['date'], 'state': r['state'], 'code': r['code'],
                         'equity': float(r['equity'])})
    return rows


def load_eqweight():
    p = os.path.join(RPS, 'eqweight_cache.json')
    if not os.path.exists(p):
        return {}
    import json
    d = json.load(open(p, encoding='utf-8'))
    # eqweight_cache 结构探测
    if isinstance(d, list):
        return {x['d']: x['eq'] for x in d if isinstance(x, dict) and 'd' in x}
    if isinstance(d, dict):
        for k in ('curve', 'equity', 'data'):
            if k in d and isinstance(d[k], list):
                return {x.get('d') or x.get('date'): x.get('eq') for x in d[k]}
    return {}


def rolling(pos, eqw):
    print('=' * 90)
    print('滚动窗口收益（动量轮动 vs ETF池等权基准）')
    print('-' * 90)
    eq = [p['equity'] for p in pos]
    dates = [p['date'] for p in pos]
    print('%-8s %14s %14s %12s' % ('窗口', '动量轮动%', '等权基准%', '超额%'))
    for n in (5, 10, 20, 40, 60, 120):
        if len(eq) <= n:
            continue
        a = (eq[-1] / eq[-1 - n] - 1) * 100
        d0, d1 = dates[-1 - n], dates[-1]
        b = None
        if d0 in eqw and d1 in eqw and eqw[d0]:
            b = (eqw[d1] / eqw[d0] - 1) * 100
        bs = f'{b:14.2f}' if b is not None else '           n/a'
        xs = f'{a-b:+12.2f}' if b is not None else '         n/a'
        print('%-8s %14.2f %s %s  (%s→%s)' % (f'{n}日', a, bs, xs, d0, d1))

    # 自然月份收益
    print('\n' + '-' * 90)
    print('近6个自然月收益（动量轮动 vs 等权）')
    bym = {}
    for p in pos:
        m = p['date'][:7]
        bym.setdefault(m, []).append(p['equity'])
    months = sorted(bym)[-6:]
    print('%-10s %12s %12s %10s' % ('月份', '动量轮动%', '等权基准%', '超额%'))
    for m in months:
        a = (bym[m][-1] / bym[m][0] - 1) * 100
        mdates = sorted(d for d in eqw if d.startswith(m))
        b = None
        if len(mdates) >= 2 and eqw[mdates[0]]:
            b = (eqw[mdates[-1]] / eqw[mdates[0]] - 1) * 100
        bs = f'{b:12.2f}' if b is not None else '         n/a'
        xs = f'{a-b:+10.2f}' if b is not None else '       n/a'
        print('%-10s %12.2f %s %s' % (m, a, bs, xs))


def max_drawdown(pos):
    print('\n' + '=' * 90)
    print('最大回撤区间与持仓')
    print('-' * 90)
    eq = [p['equity'] for p in pos]
    peak = eq[0]
    peak_i = 0
    mdd, mdd_s, mdd_e, mdd_peak_i = 0, 0, 0, 0
    for i, v in enumerate(eq):
        if v > peak:
            peak, peak_i = v, i
        dd = v / peak - 1
        if dd < mdd:
            mdd, mdd_s, mdd_e, mdd_peak_i = dd, peak_i, i, peak_i
    print('最大回撤 %.2f%%: %s(峰值%.0f) → %s(谷值%.0f), 历时%d交易日' %
          (mdd * 100, pos[mdd_peak_i]['date'], eq[mdd_peak_i],
           pos[mdd_e]['date'], eq[mdd_e], mdd_e - mdd_peak_i))
    # 区间持仓分布
    seg = pos[mdd_peak_i:mdd_e + 1]
    from collections import Counter
    c = Counter((p['code'] or 'CASH') for p in seg)
    print('区间持仓分布(交易日):', dict(c.most_common(10)))

    # 近60日内的次级回撤
    recent = pos[-60:]
    req = [p['equity'] for p in recent]
    pk, pk_i, sd, se, pi = req[0], 0, 0, 0, 0
    for i, v in enumerate(req):
        if v > pk: pk, pk_i = v, i
        dd = v / pk - 1
        if dd < sd: sd, se, pi = dd, pk_i, i
    print('近60日最大回撤 %.2f%%: %s → %s' %
          (sd * 100, recent[pi]['date'], recent[se]['date']))


def losing_trades(pos):
    print('\n' + '=' * 90)
    print('逐笔持仓亏损（按买入→卖出配对，取负收益段）')
    print('-' * 90)
    # 从daily_positions按code变化切段
    segs = []
    cur = None
    for p in pos:
        if p['code'] != (cur['code'] if cur else None):
            if cur: segs.append(cur)
            cur = {'code': p['code'], 'start': p['date'], 'eq0': p['equity'],
                   'end': p['date'], 'eq1': p['equity']}
        else:
            cur['end'] = p['date']
            cur['eq1'] = p['equity']
    if cur: segs.append(cur)
    loss = []
    for s in segs:
        if s['code'] and s['eq0']:
            r = (s['eq1'] / s['eq0'] - 1) * 100
            if r < 0:
                loss.append((r, s))
    loss.sort()
    for r, s in loss[:12]:
        print('  %-8s %s→%s  %+7.2f%%' % (s['code'], s['start'], s['end'], r))
    print('  亏损段合计 %d / 总段 %d' % (len(loss), len([s for s in segs if s['code']])))


def main():
    pos = load_pos()
    eqw = load_eqweight()
    print('动量轮动快照 %d 交易日: %s → %s' % (len(pos), pos[0]['date'], pos[-1]['date']))
    print('等权基准 %d 交易日' % len(eqw))
    rolling(pos, eqw)
    max_drawdown(pos)
    losing_trades(pos)


if __name__ == '__main__':
    main()
