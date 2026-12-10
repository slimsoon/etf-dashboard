"""实验: 轮动策略持仓数量(1/2/3)对比

保持与主策略完全一致的买入/卖出/选股口径, 只改"同时最多持有几只":
- 买入: RPS20>95 & RPS60>80 & 连续3日进RPS20前5, 多只合格按趋势分排序
- 执行: T日收盘确认信号, T+1开盘价买入
- 卖出: 持仓期日内最高价回撤6% 或 收盘跌破MA20, 买入当天不可卖(T+0除外)
- 空仓仓位: 停泊511880按日收益计息
- 每只持仓等权(1/maxhold), 未用满的仓位停泊511880

输出 data/holdings_compare.json
"""
import json, os, sys
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
from engine_v2 import load_snapshots, precompute_trend, is_t0, DATA, CODES_JSON

SAFE = '511880'
OUT = os.path.join(DATA, 'holdings_compare.json')


def load_names():
    """从已有回测缓存取代码->名称, 避免联网"""
    names = {}
    p = os.path.join(DATA, 'replay_cache.json')
    if os.path.exists(p):
        r = json.load(open(p, encoding='utf-8'))
        for t in r.get('trades', []):
            names[t['code']] = t['name']
    return names


def run(snapshots, names, codes, maxhold, trend_data=None, dynamic=False):
    """多持仓回测: 每只独立买卖, 剩余仓位停泊511880
    dynamic=False 固定仓位1/maxhold; True 按当日实际持仓数均分(1只时满仓)"""
    if trend_data is None:
        trend_data = precompute_trend(snapshots)
    top5, _, _, trend = trend_data

    positions = []   # [{code,name,buy,buy_px,peak,i,t0,last_px,sig...}]
    pending = []     # [{code,sig}] T日信号 T+1执行
    trades = []
    eq, eq_safe = 1.0, 1.0
    curve = []
    w = 1.0 / maxhold

    for i, snap in enumerate(snapshots):
        date = snap['date']
        price, ma = snap['px'], snap['ma20']
        high = snap.get('high', {})
        open_px = snap.get('open', {})
        prev_px = snapshots[i - 1]['px'] if i > 0 else {}

        # --- T+1 执行待买单, 填满空位 ---
        for pend in list(pending):
            if len(positions) >= maxhold:
                break
            c = pend['code']
            px = open_px.get(c) or price.get(c)
            if not px:
                pending.remove(pend)
                continue
            pos = {'code': c, 'name': names.get(c, c), 'buy': date,
                   'buy_px': px, 'peak': max(px, high.get(c, px)),
                   'last_px': px, 'i': i, 't0': is_t0(c, names.get(c, c)),
                   'status': '持有中'}
            pos.update(pend['sig'])
            positions.append(pos)
            pending.remove(pend)

        # --- 盯市: 每只按上收盘->今收盘, 空余仓位按511880 ---
        day_eq = 0.0
        day_eq_safe = 0.0
        npos = len(positions)
        w = (1.0 / npos) if (dynamic and npos) else (1.0 / maxhold)
        for pos in positions:
            px = price.get(pos['code'])
            if px and pos['last_px'] > 0:
                day_eq += w * (px / pos['last_px'] - 1)
                pos['last_px'] = px
        safe_ret = 0.0
        if SAFE in prev_px and SAFE in price and prev_px[SAFE] > 0:
            safe_ret = price[SAFE] / prev_px[SAFE] - 1
        day_eq += (1 - npos * w) * safe_ret
        day_eq_safe = day_eq
        eq *= (1 + day_eq)
        eq_safe *= (1 + day_eq_safe)

        # --- 卖出检查: 每只独立判定 ---
        for pos in list(positions):
            c = pos['code']
            cur = price.get(c)
            if not cur:
                continue
            hi = high.get(c, cur)
            if hi and hi > pos['peak']:
                pos['peak'] = hi
            can_sell = pos['t0'] or i > pos['i']
            reason = ''
            if can_sell:
                if pos['peak'] > 0 and (pos['peak'] - cur) / pos['peak'] >= 0.06:
                    reason = '回撤6%'
                elif c in ma and cur < ma[c]:
                    reason = '跌破MA20'
            if reason:
                ret = (cur / pos['buy_px'] - 1) * 100
                pos.update({'end': date, 'sell_px': cur, 'ret': round(ret, 2),
                            'days': i - pos['i'], 'reason': reason, 'status': '已结束'})
                trades.append(pos)
                positions.remove(pos)

        # --- 买入信号: 有空位时, 按趋势分选未持有/未挂单的候选 ---
        used = set(p['code'] for p in positions) | set(p['code'] for p in pending)
        slots = maxhold - len(positions) - len(pending)
        if slots > 0 and i >= 2:
            cand = []
            for c, rv in snap['rps'].items():
                if c in used or c == SAFE:
                    continue
                if rv.get('20', 0) > 95 and rv.get('60', 0) > 80:
                    streak5 = 0
                    for j in range(i, -1, -1):
                        if c in top5[j]:
                            streak5 += 1
                        else:
                            break
                    if streak5 >= 3:
                        cand.append((trend[i].get(c, 0), c, {
                            'sigDate': date, 'sigR20': rv.get('20', 0),
                            'sigR60': rv.get('60', 0), 'sigR5': rv.get('5', 0),
                            'sigStreak5': streak5, 'sigScore': round(trend[i].get(c, 0), 1),
                            'sigRule': '趋势分',
                        }))
            cand.sort(reverse=True)
            for score, c, sig in cand[:slots]:
                pending.append({'code': c, 'sig': sig})
                used.add(c)

        curve.append({'date': date, 'eq': round(eq, 4),
                      'pos': ','.join(p['code'] for p in positions) or SAFE,
                      'n': len(positions)})

    for p in positions:
        p['status'] = '持有中'

    def mdd(key):
        peak_v, m = 1.0, 0.0
        for p in curve:
            peak_v = max(peak_v, p[key])
            m = min(m, p[key] / peak_v - 1)
        return round(m * 100, 1)

    closed = [t for t in trades if t['status'] == '已结束']
    rets = [t['ret'] for t in closed]
    return {
        'maxhold': maxhold,
        'cumulative': round((eq - 1) * 100, 1),
        'equity': round(eq, 3),
        'maxDrawdown': mdd('eq'),
        'rounds': len(trades),
        'wins': sum(1 for r in rets if r > 0),
        'winRate': round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1) if rets else 0,
        'avgDays': round(sum(t['days'] for t in closed) / len(closed), 1) if closed else 0,
        'avgPos': round(sum(p['n'] for p in curve) / len(curve), 2),
        'fullRate': round(sum(1 for p in curve if p['n'] == maxhold) / len(curve) * 100, 1),
        'trades': list(reversed(trades)),
        'curve': curve,
    }


def main():
    S = load_snapshots()
    codes = json.load(open(CODES_JSON, encoding='utf-8'))
    names = load_names()
    td = precompute_trend(S)
    results = []
    for n, dynamic in [(1, False), (2, False), (3, False), (2, True), (3, True)]:
        r = run(S, names, codes, n, trend_data=td, dynamic=dynamic)
        r['mode'] = '动态均分' if dynamic else '固定1/N'
        results.append(r)
        tag = f"{n}持仓·{r['mode']}"
        print(f"[{tag}] 累计{r['cumulative']:>7}% | 回撤{r['maxDrawdown']:>6}% | "
              f"轮次{r['rounds']:>3} | 胜率{r['winRate']:>5}% | "
              f"平均持仓只数{r['avgPos']} | 满仓率{r['fullRate']}%")
    out = {'meta': {
        'start': S[0]['date'], 'end': S[-1]['date'], 'sections': len(S),
        'pool': len(codes),
        'buyRule': 'RPS20>95 & RPS60>80 & 连续3日进RPS20前5, 趋势分排序, T+1开盘买',
        'sellRule': '日内高点回撤6%或破MA20, 买入当天不可卖(T+0除外)',
        'note': '固定1/N: 每只固定1/N仓位, 空余停泊511880; 动态均分: 按当日实际持仓数均分(1只时满仓)。仅改持仓数量, 其他规则与主策略一致',
    }, 'results': results}
    json.dump(out, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
    print('saved', OUT)


if __name__ == '__main__':
    main()
