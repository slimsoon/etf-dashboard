#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V2 卖出系统 — 五触发 + 移动止盈 + 强者替换, 三套预设对照
独立于 V1/主引擎, 复用 V1 的选股(precompute/pick_candidates)。

买入: 与 V1 相同五项筛选 + 三过滤 + 加权评分; 理念差异体现在卖出松紧
卖出(T日判定, T+1开盘执行):
  1 短期动能衰退 RPS5<50 & RPS10<60  -> 预警/减仓(不强制清仓)
  2 中期强度下降 RPS20<退出线          -> 卖出
  3 趋势破位 收盘连续N日低于MA20        -> 卖出
  4 相对排名下降 RPS20<70(候选池前30%) -> 卖出
  5 硬止损 浮亏>=止损线                -> 强制卖出
  移动止盈: 浮盈>=5%启动, 从最高收盘价回撤>=阈值 -> 卖出
  强者替换: 候选评分高出持仓>=10分 且 连续2日 且 同主题 -> 换仓
成本: 万2双边
"""
import json, os, sys
from collections import Counter, defaultdict

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)
from engine_v2 import load_snapshots, load_long_klines, is_t0, classify_theme
from build_rps import fetch_names
from strategy_v1 import precompute, pick_candidates, FILTERS, WEIGHTS, _std

CACHE = os.path.join(DATA, 'strategy_v2_cache.json')

# ---- 三套预设: 保守≈A短线 / 均衡≈B中短(推荐) / 趋势≈C中长 ----
PRESETS = {
    '保守': {
        'label': '保守型 · 短线快速轮动',
        'stop': 6.0, 'trail': 5.0, 'trailStart': 5.0,
        'r20Exit': 75, 'maDays': 1, 'weakR5': 55, 'weakR10': 65,
        'replaceGap': 8, 'replaceDays': 2, 'maxHold': 2, 'rankExit': 70,
        'weights': {'20': 0.35, '50': 0.25, '10': 0.20, '5': 0.15, '120': 0.05},
    },
    '均衡': {
        'label': '均衡型 · 中短期趋势轮动（推荐）',
        'stop': 8.0, 'trail': 8.0, 'trailStart': 5.0,
        'r20Exit': 70, 'maDays': 2, 'weakR5': 50, 'weakR10': 60,
        'replaceGap': 10, 'replaceDays': 2, 'maxHold': 2, 'rankExit': 70,
        'weights': {'20': 0.35, '50': 0.25, '10': 0.20, '5': 0.15, '120': 0.05},
    },
    '趋势': {
        'label': '趋势型 · 中长期趋势持有',
        'stop': 10.0, 'trail': 10.0, 'trailStart': 5.0,
        'r20Exit': 60, 'maDays': 3, 'weakR5': 45, 'weakR10': 55,
        'replaceGap': 12, 'replaceDays': 2, 'maxHold': 3, 'rankExit': 60,
        'weights': {'20': 0.25, '50': 0.30, '10': 0.15, '5': 0.10, '120': 0.20},
    },
}
SAFE = '511880'
RANK_TOP = 70.0   # 候选池前30% => RPS20>=70


def score_code(rv, weights):
    parts = [(weights[k], rv.get(k, 0)) for k in weights if k in rv]
    wsum = sum(w for w, _ in parts)
    return round(sum(w * v for w, v in parts) / wsum, 2) if wsum else 0.0


def backtest(snapshots, enriched, codes, names, params, preset, mode='A'):
    """三套卖出系统回测; T日判定信号, T+1开盘执行"""
    mh = preset['maxHold']
    fr = params['fee']
    weights = preset['weights']
    top5 = []
    for snap in snapshots:
        order = sorted(snap['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)[:5]
        top5.append(set(c for c, _ in order))

    positions = {}
    pending_buy = []
    trades, eq_curve, warn_log = [], [], []
    equity = 1.0
    theme_count = Counter()
    below_ma = defaultdict(int)     # code -> 连续低于MA20天数
    replace_streak = defaultdict(int)  # (cur_code, new_code) -> 连续满足替换天数

    for i, snap in enumerate(snapshots):
        date = snap['date']
        price, ma, high = snap['px'], snap.get('ma20', {}), snap.get('high', {})
        open_px = snap.get('open', {})

        # ===== 1. 执行昨日卖出/替换: T+1开盘 =====
        for order in pending_buy:
            if order['type'] == 'sell':
                c = order['code']
                if c not in positions:
                    continue
                h = positions[c]
                px = open_px.get(c) or price.get(c)
                if not px:
                    continue
                # 开盘成交; 净值按卖出日开盘价结算(已在昨收盘盯市, 这里补开盘跳空)
                base = h.get('last_px', h['buy_px'])
                if base > 0:
                    equity *= (1 + (px / base - 1) / mh)
                ret = (px * (1 - fr) / h['buy_px'] - 1) * 100
                h.update({'end': date, 'sell_px': px, 'ret': round(ret, 2),
                          'days': i - h['i'], 'reason': order['reason'],
                          'status': '已结束'})
                trades.append(h)
                theme_count[h['theme']] -= 1
                del positions[c]
                below_ma.pop(c, None)

        # ===== 2. 执行昨日买入/替换: T+1开盘 =====
        for order in pending_buy:
            if order['type'] != 'buy':
                continue
            c = order['code']
            if c in positions or len(positions) >= mh:
                continue
            px = open_px.get(c) or price.get(c)
            if not px:
                continue
            positions[c] = {
                'code': c, 'name': p_name(order, names), 'theme': order['theme'],
                'buy': date, 'buy_px': px * (1 + fr), 'peakClose': px,
                'i': i, 'last_px': px, 't0': is_t0(c, order.get('name', c)),
                'score': order['score'], 'r20': order['r20'], 'r5': order['r5'],
                'r10': order['r10'], 'r50': order['r50'], 'r120': order.get('r120'),
                'replaceFrom': order.get('replaceFrom'),
                'status': '持有中',
            }
            theme_count[order['theme']] += 1
        pending_buy = []

        # ===== 3. 盯市(收盘), 更新最高收盘价 =====
        day_ret = 0.0
        for c, h in positions.items():
            px = price.get(c)
            if px and h['last_px'] > 0:
                day_ret += (px / h['last_px'] - 1) / mh
                h['last_px'] = px
                if px > h['peakClose']:
                    h['peakClose'] = px
        equity *= (1 + day_ret)

        # ===== 4. 收盘判定卖出信号(下一交易日执行) =====
        signals = []
        for c, h in positions.items():
            cur = price.get(c)
            if not cur:
                continue
            rv = snap['rps'].get(c, {})
            r20, r5, r10 = rv.get('20', 0), rv.get('5', 0), rv.get('10', 0)
            # 连续破MA20天数
            if c in ma:
                below_ma[c] = below_ma[c] + 1 if cur < ma[c] else 0
            can_sell = h.get('t0', False) or i > h['i']
            if not can_sell:
                continue

            reason = ''
            # (1) 短期动能衰退 -> 预警(记录不卖)
            if r5 < preset['weakR5'] and r10 < preset['weakR10']:
                warn_log.append({'date': date, 'code': c, 'name': h['name'],
                                 'r5': r5, 'r10': r10, 'type': '短期动能衰退预警'})
            # (5) 硬止损优先级最高
            if (cur / h['buy_px'] - 1) * 100 <= -preset['stop']:
                reason = f"硬止损{preset['stop']:.0f}%"
            else:
                # 移动止盈: 浮盈>=启动线, 从最高收盘价回撤>=阈值
                float_pnl = (h['peakClose'] / h['buy_px'] - 1) * 100
                dd = (h['peakClose'] - cur) / h['peakClose'] * 100 if h['peakClose'] > 0 else 0
                if float_pnl >= preset['trailStart'] and dd >= preset['trail']:
                    reason = f"移动止盈{preset['trail']:.0f}%"
                elif r20 < min(preset['r20Exit'], preset['rankExit']):
                    # 中期强度线与相对排名线(池前30%)取较宽松者, 避免同一条件重复触发
                    tag = 'RPS20退出' if preset['r20Exit'] <= preset['rankExit'] else '跌出池前30%'
                    reason = f"{tag}<{min(preset['r20Exit'], preset['rankExit']):.0f}"
                elif below_ma[c] >= preset['maDays']:
                    reason = f"破MA20连续{preset['maDays']}日"
            if reason:
                signals.append({'type': 'sell', 'code': c, 'reason': reason})

        # ===== 5. 强者替换: 候选评分高出持仓>=gap, 连续N日 =====
        cand = pick_candidates(enriched, i, codes, names, params, mode)
        # 按预设权重重算评分(趋势型更重RPS50/120)
        for p in cand:
            p['score'] = score_code(snap['rps'].get(p['code'], {}), weights)
        cand.sort(key=lambda x: (-x['score'], x['code']))
        cand_map = {p['code']: p for p in cand}
        used_theme = Counter(h['theme'] for h in positions.values())
        for c, h in positions.items():
            if not (h.get('t0', False) or i > h['i']):
                continue
            # 找同主题不重复、评分显著更高的候选
            best = None
            for p in cand:
                if p['code'] in positions:
                    continue
                if p['theme'] != h['theme'] and used_theme[p['theme']] >= params['perTheme']:
                    continue
                if p['score'] - h['score'] >= preset['replaceGap']:
                    best = p
                    break
            key = (c, best['code'] if best else '')
            replace_streak[key] = replace_streak[key] + 1 if best else 0
            if best and replace_streak[key] >= preset['replaceDays']:
                signals.append({'type': 'sell', 'code': c, 'reason': '强者替换'})
                nb = dict(best)
                nb.update({'type': 'buy', 'replaceFrom': c})
                signals.append(nb)
                replace_streak[key] = 0
                break  # 每天最多替换一只, 避免过度换手

        # 卖出信号进入待执行队列
        for s in signals:
            pending_buy.append(s)

        # ===== 6. 补仓信号: 空位时买入最强候选 =====
        # 计算已挂卖出的持仓(它们腾出的仓位可留给新买入)
        pending_sell_codes = {s['code'] for s in signals if s['type'] == 'sell'}
        occupied = len(positions) - len(pending_sell_codes)
        free = mh - occupied - sum(1 for s in pending_buy if s['type'] == 'buy')
        pend_theme = Counter(p['theme'] for p in pending_buy if p['type'] == 'buy')
        if free > 0:
            for p in cand:
                if free <= 0:
                    break
                if p['code'] in positions or p['code'] in pending_sell_codes:
                    continue
                if any(x['code'] == p['code'] for x in pending_buy):
                    continue
                cur_theme_cnt = used_theme[p['theme']] + pend_theme[p['theme']]
                if cur_theme_cnt >= params['perTheme']:
                    continue
                np_ = dict(p)
                np_['type'] = 'buy'
                pending_buy.append(np_)
                pend_theme[p['theme']] += 1
                free -= 1

        eq_curve.append({'date': date, 'eq': round(equity, 4),
                         'pos': ','.join(sorted(positions.keys())) if positions else SAFE})

    # 未平仓盯市
    for c, h in positions.items():
        h['status'] = '持有中'

    closed = [t for t in trades if t['status'] == '已结束']
    rets = [t['ret'] for t in closed]
    peak_v, mdd = 1.0, 0.0
    for p in eq_curve:
        peak_v = max(peak_v, p['eq'])
        mdd = min(mdd, p['eq'] / peak_v - 1)
    years = len(eq_curve) / 244
    ann = ((equity ** (1 / years)) - 1) * 100 if years > 0 and equity > 0 else 0
    reasons = Counter(t.get('reason', '') for t in closed)
    return {
        'preset': preset['label'], 'maxHold': mh, 'mode': mode,
        'cum': round((equity - 1) * 100, 1), 'equity': round(equity, 4),
        'mdd': round(mdd * 100, 1), 'ann': round(ann, 1),
        'sharpe': round((sum(rets) / len(rets)) / (max(_std(rets), 0.001)) * (244 ** 0.5), 2) if rets else 0,
        'rounds': len(trades),
        'win': round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1) if rets else 0,
        'avgRet': round(sum(rets) / len(rets), 2) if rets else 0,
        'avgDays': round(sum(t['days'] for t in closed) / len(closed), 1) if closed else 0,
        'turnover': round(len(closed) / years, 1) if years else 0,
        'warnCount': len(warn_log),
        'reasons': dict(reasons.most_common()),
        'curve': eq_curve, 'trades': list(reversed(trades)),
        'holding': [{'code': c, 'name': h['name'], 'theme': h['theme'],
                     'buy': h['buy'], 'buy_px': h['buy_px'], 'score': h['score'],
                     'peakClose': h['peakClose'], 'r20': h['r20']}
                    for c, h in positions.items()],
        'warns': list(reversed(warn_log))[-20:],
        'params': preset, 'fee': fr,
    }


def p_name(order, names):
    return order.get('name') or names.get(order['code'], order['code'])


def main():
    snaps = load_snapshots()
    codes = json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8'))
    names = fetch_names(codes)
    kl = load_long_klines(codes)
    print(f'[v2] {len(snaps)}日 | {len(codes)}只 | 预计算...')
    enriched = precompute(snaps, kl)

    results = {}
    for key, preset in PRESETS.items():
        r = backtest(snaps, enriched, codes, names, FILTERS, preset, 'A')
        results[key] = r
        print(f'[v2-{key}] {r["rounds"]}轮 | 累计{r["cum"]}% | 年化{r["ann"]}% | '
              f'MDD{r["mdd"]}% | 夏普{r["sharpe"]} | 均持{r["avgDays"]}天 | '
              f'换手{r["turnover"]}次/年 | 预警{r["warnCount"]}')
        print('   卖出原因:', r['reasons'])

    # 移动止盈回撤扫描(均衡型)
    trail_scan = []
    for tv in [5, 6, 8, 10, 12]:
        p = dict(PRESETS['均衡']); p['trail'] = float(tv)
        r = backtest(snaps, enriched, codes, names, FILTERS, p, 'A')
        trail_scan.append({'value': tv, 'cum': r['cum'], 'mdd': r['mdd'],
                           'ann': r['ann'], 'sharpe': r['sharpe'],
                           'rounds': r['rounds'], 'turnover': r['turnover']})
    print('[v2] 移动止盈回撤扫描:', [(x['value'], x['cum'], x['mdd']) for x in trail_scan])

    # 替换阈值扫描(均衡型)
    rep_scan = []
    for gv in [5, 8, 10, 15, 20]:
        p = dict(PRESETS['均衡']); p['replaceGap'] = gv
        r = backtest(snaps, enriched, codes, names, FILTERS, p, 'A')
        rep_scan.append({'value': gv, 'cum': r['cum'], 'mdd': r['mdd'],
                         'ann': r['ann'], 'sharpe': r['sharpe'],
                         'rounds': r['rounds'], 'turnover': r['turnover']})
    print('[v2] 替换阈值扫描:', [(x['value'], x['cum'], x['mdd']) for x in rep_scan])

    out = {
        'results': results,
        'scans': {'trail': trail_scan, 'replace': rep_scan},
        'presets': PRESETS, 'filters': FILTERS, 'weights': WEIGHTS,
        'dateStart': snaps[0]['date'], 'dateEnd': snaps[-1]['date'],
        'poolSize': len(codes), 'feeNote': '万2双边, T日判定T+1开盘执行',
        'rules': {
            'buy': '同V1: RPS20≥90/RPS5≥80/RPS10≥80/RPS50≥70 + 收盘>MA20 + 均额≥3000万 + 上市≥120日 + 5日涨幅≤15%',
            'sell': '短期转弱(RPS5<50且RPS10<60)预警; RPS20<退出线/连续破MA20/跌出池前30%卖出; 硬止损; 移动止盈(浮盈≥5%后从最高收盘回撤); 强者替换',
        },
    }
    json.dump(out, open(CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
    print(f'[v2 done] {CACHE}')


if __name__ == '__main__':
    main()
