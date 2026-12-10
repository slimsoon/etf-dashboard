"""实验：卖出后冷却期 / 卖出当日禁买信号，对轮动策略的影响（不改动主引擎）"""
import json, os, sys
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
from engine_v2 import load_snapshots, is_t0
from build_rps import fetch_names

DATA = os.path.join(BASE, 'data')
snaps = load_snapshots()
codes = json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8'))
names = fetch_names(codes)

top5_all = []
for snap in snaps:
    order = sorted(snap['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)[:5]
    top5_all.append(set(c for c, _ in order))


def replay(cooldown=0, no_same_day=False, peak_close=False):
    SAFE = '511880'
    trades, curve = [], []
    holding = pending = None
    in_safe = False
    equity = equity_safe = 1.0
    cooling = {}       # code -> 卖出时的 i
    last_sell_i = -999

    for i, snap in enumerate(snaps):
        date = snap['date']
        price, ma = snap['px'], snap['ma20']
        high = snap.get('high', {})
        open_px = snap.get('open', {})
        prev_px = snaps[i-1]['px'] if i > 0 else {}

        # T+1 开盘买入
        if pending and not holding:
            c = pending['code']
            px = open_px.get(c) or price.get(c)
            if px:
                if in_safe:
                    in_safe = False
                holding = {'code': c, 'name': names.get(c, c), 'buy': date,
                           'buy_px': px, 'peak': max(px, high.get(c, px)),
                           'i': i, 't0': is_t0(c, names.get(c, c)), 'status': '持有中'}
            pending = None

        # 盯市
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
        else:
            if SAFE in prev_px and SAFE in price and prev_px[SAFE] > 0:
                day_eq_safe = price[SAFE] / prev_px[SAFE] - 1
        equity *= (1 + day_eq)
        equity_safe *= (1 + day_eq_safe)

        # 卖出
        if holding:
            c = holding['code']
            cur_px = price.get(c)
            peak = holding['peak']
            hi = high.get(c, cur_px)
            mark = cur_px if peak_close else hi
            if mark and mark > peak:
                holding['peak'] = peak = mark
            sell, reason = False, ''
            # T+1 买入当天禁卖（T+0 不受限）；若卖出当日禁买，此处允许当天买当天卖已无意义，仅约束同标的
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
                cooling[c] = i
                last_sell_i = i

        # 买入信号（T 日确认，T+1 执行）
        blocked = no_same_day and i == last_sell_i
        if not holding and not pending and i >= 2 and not blocked:
            cand = None
            for c in codes:
                if cooldown and c in cooling and i - cooling[c] < cooldown:
                    continue
                rv = snap['rps'].get(c, {})
                if rv.get('20', 0) > 95 and rv.get('60', 0) > 80:
                    streak5 = 0
                    for j in range(i, -1, -1):
                        if c in top5_all[j]:
                            streak5 += 1
                        else:
                            break
                    if streak5 >= 3:
                        score = rv.get('20', 0) + rv.get('60', 0) + rv.get('5', 0)
                        if cand is None or score > cand[1]:
                            cand = (c, score)
            if cand:
                pending = {'code': cand[0]}

        curve.append({'date': date, 'eq': equity})

    # MDD
    peak_eq, mdd = 1.0, 0.0
    for p in curve:
        peak_eq = max(peak_eq, p['eq'])
        mdd = min(mdd, p['eq'] / peak_eq - 1)
    rets = [t['ret'] for t in trades]
    media = [t for t in trades if t['code'] == '516620']
    return {
        'cum': round((equity - 1) * 100, 1),
        'cumSafe': round((equity_safe - 1) * 100, 1),
        'mdd': round(mdd * 100, 1),
        'rounds': len(trades),
        'win': round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1) if rets else 0,
        'avgDays': round(sum(t['days'] for t in trades) / len(trades), 1) if trades else 0,
        'media': [(t['buy'], t['end'], t['ret']) for t in media],
    }


print(f'{"方案":<22}{"累计":>8}{"避险":>8}{"MDD":>9}{"轮次":>6}{"胜率":>7}{"均持":>7}  516620')
print('-' * 92)
for cd, nsd, label in [
    (0, False, '原版'),
    (0, True,  '卖出当日禁买'),
    (1, True,  '当日禁买+冷却1日'),
    (3, False, '冷却3日'),
    (3, True,  '当日禁买+冷却3日'),
    (5, False, '冷却5日'),
    (5, True,  '当日禁买+冷却5日'),
    (10, False, '冷却10日'),
    (10, True,  '当日禁买+冷却10日'),
]:
    r = replay(cd, nsd)
    md = ' | '.join(f'{b[5:]}买{e[5:]}卖 {v:+.1f}%' for b, e, v in r['media'])
    print(f'{label:<22}{r["cum"]:>7}%{r["cumSafe"]:>7}%{r["mdd"]:>8}%{r["rounds"]:>6}{r["win"]:>6}%{r["avgDays"]:>7}  {md}')

print()
print('=== 回撤基准对照：盘中最高 vs 收盘最高 ===')
print(f'{"方案":<22}{"累计":>8}{"避险":>8}{"MDD":>9}{"轮次":>6}{"胜率":>7}{"均持":>7}  516620')
print('-' * 92)
for cd, nsd, pc, label in [
    (0, False, False, '原版(盘中高点)'),
    (0, False, True,  '收盘高点基准'),
    (3, False, True,  '收盘高点+冷却3日'),
    (5, False, True,  '收盘高点+冷却5日'),
    (10, False, True, '收盘高点+冷却10日'),
]:
    r = replay(cd, nsd, pc)
    md = ' | '.join(f'{b[5:]}买{e[5:]}卖 {v:+.1f}%' for b, e, v in r['media'])
    print(f'{label:<22}{r["cum"]:>7}%{r["cumSafe"]:>7}%{r["mdd"]:>8}%{r["rounds"]:>6}{r["win"]:>6}%{r["avgDays"]:>7}  {md}')
