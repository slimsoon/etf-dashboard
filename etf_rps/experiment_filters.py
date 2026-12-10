"""实验：事前过滤器能否规避 T+1 隔夜暴跌（高开/过热/波动率），对照整体表现"""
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


def replay(max_streak=0, gap_max=0, vol_max=0, vol_days=5):
    SAFE = '511880'
    trades, curve = [], []
    holding = pending = None
    in_safe = False
    equity = equity_safe = 1.0
    skipped = {'gap': 0, 'streak': 0, 'vol': 0}

    for i, snap in enumerate(snaps):
        date = snap['date']
        price, ma = snap['px'], snap['ma20']
        high, low = snap.get('high', {}), snap.get('low', {})
        open_px = snap.get('open', {})
        prev_px = snaps[i-1]['px'] if i > 0 else {}

        # T+1 开盘买入（含高开过滤）
        if pending and not holding:
            c = pending['code']
            px = open_px.get(c) or price.get(c)
            prev_close = prev_px.get(c)
            skip = False
            if gap_max and prev_close and px and (px / prev_close - 1) * 100 > gap_max:
                skipped['gap'] += 1; skip = True
            if not skip and px:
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

        # 买入信号
        if not holding and not pending and i >= 2:
            cand = None
            for c in codes:
                rv = snap['rps'].get(c, {})
                if rv.get('20', 0) > 95 and rv.get('60', 0) > 80:
                    streak5 = 0
                    for j in range(i, -1, -1):
                        if c in top5_all[j]:
                            streak5 += 1
                        else:
                            break
                    if streak5 >= 3:
                        if max_streak and streak5 > max_streak:
                            skipped['streak'] += 1; continue
                        # 近 N 日平均振幅过滤
                        if vol_max and i >= vol_days:
                            amps = []
                            for j in range(i - vol_days + 1, i + 1):
                                sj = snaps[j]
                                h, l = sj.get('high', {}).get(c), sj.get('low', {}).get(c)
                                cl = sj['px'].get(c)
                                if h and l and cl:
                                    amps.append((h - l) / cl * 100)
                            if amps and sum(amps) / len(amps) > vol_max:
                                skipped['vol'] += 1; continue
                        score = rv.get('20', 0) + rv.get('60', 0) + rv.get('5', 0)
                        if cand is None or score > cand[1]:
                            cand = (c, score)
            if cand:
                pending = {'code': cand[0]}

        curve.append({'date': date, 'eq': equity})

    peak_eq, mdd = 1.0, 0.0
    for p in curve:
        peak_eq = max(peak_eq, p['eq'])
        mdd = min(mdd, p['eq'] / peak_eq - 1)
    rets = [t['ret'] for t in trades]
    media = [t for t in trades if t['code'] == '159516' and t['buy'] == '2026-07-15']
    return {
        'cum': round((equity - 1) * 100, 1), 'mdd': round(mdd * 100, 1),
        'rounds': len(trades), 'win': round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1) if rets else 0,
        'worst': round(min(rets), 1) if rets else 0,
        'media': [(t['buy'], t['end'], t['ret']) for t in media], 'skipped': skipped,
    }


print(f'{"方案":<26}{"累计":>8}{"MDD":>9}{"轮次":>6}{"胜率":>7}{"最差单笔":>10}  7-15那笔  跳过(高开/过热/波动)')
print('-' * 112)
cases = [
    (0, 0, 0, '原版'),
    (0, 1.5, 0, '高开>1.5%不买'),
    (0, 2.0, 0, '高开>2%不买'),
    (0, 3.0, 0, '高开>3%不买'),
    (12, 0, 0, '连前5上限12日'),
    (10, 0, 0, '连前5上限10日'),
    (8, 0, 0, '连前5上限8日'),
    (0, 0, 6, '5日均振幅>6%不买'),
    (0, 0, 7, '5日均振幅>7%不买'),
    (0, 0, 8, '5日均振幅>8%不买'),
    (10, 2.0, 0, '连前5≤10 + 高开≤2%'),
    (0, 2.0, 7, '高开≤2% + 振幅≤7%'),
    (10, 2.0, 7, '三者组合'),
]
for ms, gm, vm, label in cases:
    r = replay(ms, gm, vm)
    md = ' | '.join(f'{b[5:]}买{e[5:]}卖 {v:+.1f}%' for b, e, v in r['media']) or '已规避'
    sk = r['skipped']
    print(f'{label:<26}{r["cum"]:>7}%{r["mdd"]:>8}%{r["rounds"]:>6}{r["win"]:>6}%{r["worst"]:>9}%  {md:<22} {sk["gap"]}/{sk["streak"]}/{sk["vol"]}')
