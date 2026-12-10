"""实验: MA20 卖出条件的"有效跌破"口径对比

主策略其他规则全部不变(趋势分选股/T+1开盘买/回撤6%日内高/单持仓/511880停泊)，
只改 MA20 卖出判定:
  A 当前: 收盘 < MA20 即卖
  B 连续2日收盘 < MA20
  C 连续3日收盘 < MA20
  D 收盘 < MA20*0.99 (跌破超1%)
  E 收盘 < MA20*0.98 (跌破超2%)
  F 收盘 < MA20 且 MA20 本身向下(收盘MA20 < 5日前MA20)
  G 取消MA20卖出(只保留回撤6%)
输出 data/ma20_compare.json
"""
import json, os, sys
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
from engine_v2 import load_snapshots, precompute_trend, is_t0, DATA, CODES_JSON

SAFE = '511880'
OUT = os.path.join(DATA, 'ma20_compare.json')
MODES = [
    ('A 当前(收盘破即卖)', 'current'),
    ('B 连续2日收盘破', 'c2'),
    ('C 连续3日收盘破', 'c3'),
    ('D 跌破超1%', 'pct1'),
    ('E 跌破超2%', 'pct2'),
    ('F 破MA20且均线向下', 'down'),
    ('G 取消MA20卖出', 'none'),
]


def load_names():
    names = {}
    p = os.path.join(DATA, 'replay_cache.json')
    if os.path.exists(p):
        for t in json.load(open(p, encoding='utf-8')).get('trades', []):
            names[t['code']] = t['name']
    return names


def run(snapshots, names, codes, mode, td):
    top5, _, _, trend = td
    holding = None
    pending = None
    trades = []
    eq = 1.0
    curve = []
    ma_series = {}  # code -> [ma20...] 用于判断均线方向

    # 预计算每日 MA20 方向(相对5日前)
    ma_dir = []
    for i, s in enumerate(snapshots):
        d = {}
        for c, v in s['ma20'].items():
            if i >= 5 and c in ma_series and len(ma_series[c]) > 5:
                d[c] = v < ma_series[c][-6]
            else:
                d[c] = False
        for c, v in s['ma20'].items():
            ma_series.setdefault(c, []).append(v)
        ma_dir.append(d)

    for i, snap in enumerate(snapshots):
        date = snap['date']
        price, ma = snap['px'], snap['ma20']
        high = snap.get('high', {})
        open_px = snap.get('open', {})
        prev_px = snapshots[i - 1]['px'] if i > 0 else {}

        # T+1 买入
        if pending and not holding:
            c = pending['code']
            px = open_px.get(c) or price.get(c)
            if px:
                holding = {'code': c, 'name': names.get(c, c), 'buy': date,
                           'buy_px': px, 'peak': max(px, high.get(c, px)),
                           'last_px': px, 'i': i, 't0': is_t0(c, names.get(c, c)),
                           'break_cnt': 0, 'status': '持有中'}
                holding.update(pending['sig'])
            pending = None

        # 盯市
        day_eq = 0.0
        if holding:
            px = price.get(holding['code'])
            if px and holding['last_px'] > 0:
                day_eq = px / holding['last_px'] - 1
                holding['last_px'] = px
        else:
            if SAFE in prev_px and SAFE in price and prev_px[SAFE] > 0:
                day_eq = price[SAFE] / prev_px[SAFE] - 1
        eq *= (1 + day_eq)

        # 卖出
        if holding:
            c = holding['code']
            cur = price.get(c)
            if cur:
                hi = high.get(c, cur)
                if hi and hi > holding['peak']:
                    holding['peak'] = hi
                can_sell = holding['t0'] or i > holding['i']
                reason = ''
                if can_sell:
                    if holding['peak'] > 0 and (holding['peak'] - cur) / holding['peak'] >= 0.06:
                        reason = '回撤6%'
                    else:
                        mv = ma.get(c)
                        below = bool(mv and cur < mv)
                        holding['break_cnt'] = (holding['break_cnt'] + 1) if below else 0
                        if mode == 'current' and below:
                            reason = '跌破MA20'
                        elif mode == 'c2' and holding['break_cnt'] >= 2:
                            reason = '跌破MA20(连2)'
                        elif mode == 'c3' and holding['break_cnt'] >= 3:
                            reason = '跌破MA20(连3)'
                        elif mode == 'pct1' and mv and cur < mv * 0.99:
                            reason = '跌破MA20超1%'
                        elif mode == 'pct2' and mv and cur < mv * 0.98:
                            reason = '跌破MA20超2%'
                        elif mode == 'down' and below and ma_dir[i].get(c, False):
                            reason = '跌破MA20+均线向下'
                        # mode=='none': 永不因MA20卖
                if reason:
                    ret = (cur / holding['buy_px'] - 1) * 100
                    holding.update({'end': date, 'sell_px': cur, 'ret': round(ret, 2),
                                    'days': i - holding['i'], 'reason': reason,
                                    'status': '已结束'})
                    trades.append(holding)
                    holding = None

        # 买入信号
        if not holding and not pending and i >= 2:
            cand = None
            for c in codes:
                rv = snap['rps'].get(c, {})
                if rv.get('20', 0) > 95 and rv.get('60', 0) > 80:
                    st = 0
                    for j in range(i, -1, -1):
                        if c in top5[j]:
                            st += 1
                        else:
                            break
                    if st >= 3:
                        score = trend[i].get(c, 0)
                        if cand is None or score > cand[1]:
                            cand = (c, score, {'sigDate': date, 'sigR20': rv.get('20', 0),
                                               'sigR60': rv.get('60', 0), 'sigScore': round(score, 1)})
            if cand:
                pending = {'code': cand[0], 'sig': cand[2]}

        curve.append({'date': date, 'eq': round(eq, 4)})

    if holding:
        holding['status'] = '持有中'
    closed = [t for t in trades if t['status'] == '已结束']
    peak_v, mdd = 1.0, 0.0
    for p in curve:
        peak_v = max(peak_v, p['eq'])
        mdd = min(mdd, p['eq'] / peak_v - 1)
    rets = [t['ret'] for t in closed]
    from collections import Counter
    return {
        'mode': mode, 'cumulative': round((eq - 1) * 100, 1), 'equity': round(eq, 3),
        'maxDrawdown': round(mdd * 100, 1), 'rounds': len(trades),
        'wins': sum(1 for r in rets if r > 0),
        'winRate': round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1) if rets else 0,
        'avgDays': round(sum(t['days'] for t in closed) / len(closed), 1) if closed else 0,
        'reasons': dict(Counter(t['reason'] for t in trades)),
        'trades': list(reversed(trades)),
    }


def main():
    S = load_snapshots()
    codes = json.load(open(CODES_JSON, encoding='utf-8'))
    names = load_names()
    td = precompute_trend(S)
    results = []
    for label, mode in MODES:
        r = run(S, names, codes, mode, td)
        r['label'] = label
        results.append(r)
        print(f"[{label:<20}] 累计{r['cumulative']:>7}% | 回撤{r['maxDrawdown']:>6}% | "
              f"轮次{r['rounds']:>3} | 胜率{r['winRate']:>5}% | 均持{r['avgDays']:>4}天 | {r['reasons']}")
    out = {'meta': {
        'start': S[0]['date'], 'end': S[-1]['date'], 'sections': len(S), 'pool': len(codes),
        'note': '仅改MA20卖出判定, 其他规则与主策略一致; 回撤6%始终保留',
    }, 'results': results}
    json.dump(out, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
    print('saved', OUT)


if __name__ == '__main__':
    main()
