#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V1 多因子选股策略 — 五条件筛选 + 三过滤 + 加权评分 + 主题去重 + 多持仓
独立于 engine_v2, 不改动主引擎与现有看板回测数据。

买入: RPS20>=90 & RPS5>=80 & RPS10>=80 & RPS50>=70 & 收盘>MA20
过滤: 20日均成交额>=3000万 & 上市>=120交易日 & 5日涨幅<=15%
评分: RPS20*35% + RPS50*25% + RPS10*20% + RPS5*15% + RPS120*5%
组合: 同主题最多1只, 最多持仓 N 只 (默认2)
入场: A=信号次日开盘 / B=突破20日高点 / C=回踩MA10/MA20企稳
卖出: 回撤6% 或 跌破MA20; 交易成本万2双边
"""
import json, os, sys
from collections import Counter, defaultdict

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)
from engine_v2 import load_snapshots, load_long_klines, is_t0, classify_theme
from build_rps import fetch_names

CACHE = os.path.join(DATA, 'strategy_v1_cache.json')

# ---- 策略参数(可覆盖) ----
FILTERS = {
    'rps20': 90, 'rps5': 80, 'rps10': 80, 'rps50': 70,
    'minAmount': 3e7,      # 20日均成交额 >= 3000万元
    'minListed': 120,      # 上市 >= 120 交易日
    'maxRet5': 15.0,       # 5日涨幅 <= 15%
    'maxHold': 2,          # 组合最多持有只数
    'perTheme': 1,         # 同主题最多持有只数
    'stopDrawdown': 0.06,  # 回撤6%
    'fee': 0.0002,         # 单边交易成本万2
}
WEIGHTS = {'20': 0.35, '50': 0.25, '10': 0.20, '5': 0.15, '120': 0.05}
SAFE = '511880'


def precompute(snapshots, klines):
    """为每个截面预计算: 20日均成交额/上市天数/MA10/MA20/5日涨幅"""
    # K线日期->成交量映射(统一为股)
    # 注意: 新浪历史 v 单位为股, 腾讯补齐的最新1-2日 v 单位为手(差100倍)
    # 用同标的相邻日中位数做量级检测, 将异常缩小的腾讯日 *100 校正
    vol = {}
    for c, kl in klines.items():
        vs = [x.get('v', 0) for x in kl if x.get('v', 0) > 0]
        med = sorted(vs)[len(vs)//2] if vs else 0
        vol[c] = {x['d']: (x.get('v', 0) * 100 if med and x.get('v', 0) > 0
                            and x['v'] < med * 0.05 else x.get('v', 0)) for x in kl}
    # 上市首日索引
    first_idx = {}
    for i, snap in enumerate(snapshots):
        for c in snap['px']:
            if c not in first_idx:
                first_idx[c] = i

    enriched = []
    for i, snap in enumerate(snapshots):
        date, px = snap['date'], snap['px']
        amt20, ret5, ma10 = {}, {}, {}
        for c, p in px.items():
            # 20日均成交额: v(股)*收盘价
            vs = [vol[c].get(snapshots[j]['date'], 0) * snapshots[j]['px'].get(c, 0)
                  for j in range(max(0, i - 19), i + 1)]
            vs = [v for v in vs if v > 0]
            amt20[c] = sum(vs) / len(vs) if vs else 0
            # 5日涨幅
            if i >= 5 and c in snapshots[i - 5]['px'] and snapshots[i - 5]['px'][c] > 0:
                ret5[c] = (p / snapshots[i - 5]['px'][c] - 1) * 100
            # MA10
            if i >= 9:
                ps = [snapshots[j]['px'].get(c) for j in range(i - 9, i + 1)]
                if all(x is not None for x in ps):
                    ma10[c] = sum(ps) / 10
        enriched.append({'date': date, 'snap': snap, 'amt20': amt20,
                         'ret5': ret5, 'ma10': ma10, 'listed': first_idx})
    return enriched


def pick_candidates(enriched, i, codes, names, params, mode='A'):
    """五项筛选 + 三过滤 + 加权评分 + 主题去重, 返回按评分排序的候选"""
    e = enriched[i]
    snap = e['snap']
    px, rps, ma20 = snap['px'], snap['rps'], snap.get('ma20', {})
    amt20, ret5, ma10 = e['amt20'], e['ret5'], e['ma10']
    listed = e['listed']
    out = []
    for c in codes:
        rv = rps.get(c, {})
        r20, r5, r10, r50 = rv.get('20', 0), rv.get('5', 0), rv.get('10', 0), rv.get('50', 0)
        p = px.get(c)
        if p is None:
            continue
        # 五项筛选
        if r20 < params['rps20'] or r5 < params['rps5'] or r10 < params['rps10'] or r50 < params['rps50']:
            continue
        if c not in ma20 or p <= ma20[c]:
            continue
        # 三过滤
        if amt20.get(c, 0) < params['minAmount']:
            continue
        if listed.get(c, 0) > i - params['minListed']:
            continue
        r5p = ret5.get(c, 0)
        if r5p > params['maxRet5']:
            continue
        # 入场模式附加条件
        if mode == 'B':
            # 突破20日高点: 当日最高价 >= 前19日最高价
            hi = snap.get('high', {}).get(c, p)
            prev_max = max([enriched[j]['snap'].get('high', {}).get(c, 0)
                            for j in range(max(0, i - 19), i)], default=0)
            if prev_max and hi < prev_max:
                continue
        elif mode == 'C':
            # 回踩企稳: 收盘在MA10附近(±2%)且仍在MA20上方, 或刚从MA10下方收回
            m10 = ma10.get(c)
            if m10 is None:
                continue
            if not (m10 * 0.98 <= p <= m10 * 1.03):
                continue
        # 加权评分(RPS120缺失时按有效权重归一化)
        parts = [(WEIGHTS[k], rv.get(k, 0)) for k in WEIGHTS if k in rv]
        wsum = sum(w for w, _ in parts)
        score = sum(w * v for w, v in parts) / wsum if wsum else 0
        out.append({'code': c, 'name': names.get(c, c), 'theme': classify_theme(names.get(c, c)),
                    'score': round(score, 2), 'r20': r20, 'r5': r5, 'r10': r10, 'r50': r50,
                    'r120': rv.get('120'), 'ret5': round(r5p, 2),
                    'amt20': round(amt20.get(c, 0) / 1e8, 3), 'mode': mode})
    out.sort(key=lambda x: (-x['score'], x['code']))
    return out


def backtest(snapshots, enriched, codes, names, params, mode='A', max_hold=None, fee=None):
    """多持仓轮动回测: T日信号, T+1开盘买入; 回撤6%/破MA20卖出"""
    mh = max_hold or params['maxHold']
    fr = params['fee'] if fee is None else fee
    top5 = []
    for snap in snapshots:
        order = sorted(snap['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)[:5]
        top5.append(set(c for c, _ in order))

    positions = {}   # code -> holding dict
    pending = []     # T日待买清单
    trades, eq_curve = [], []
    equity = 1.0
    theme_count = Counter()

    for i, snap in enumerate(snapshots):
        date = snap['date']
        price, ma, high = snap['px'], snap.get('ma20', {}), snap.get('high', {})
        prev_px = snapshots[i - 1]['px'] if i > 0 else {}
        open_px = snap.get('open', {})

        # --- 执行昨日 pending: 开盘价买入 ---
        for p in pending:
            c = p['code']
            if c in positions or len(positions) >= mh:
                continue
            px = open_px.get(c) or price.get(c)
            if not px:
                continue
            positions[c] = {
                'code': c, 'name': p['name'], 'theme': p['theme'],
                'buy': date, 'buy_px': px * (1 + fr), 'peak': max(px, high.get(c, px)),
                'i': i, 'last_px': px, 't0': is_t0(c, p['name']),
                'score': p['score'], 'sigR20': p['r20'], 'sigR50': p['r50'],
                'sigR10': p['r10'], 'sigR5': p['r5'], 'sigRet5': p['ret5'],
                'status': '持有中',
            }
            theme_count[p['theme']] += 1
        pending = []

        # --- 盯市(先更新净值, 再判卖出); 交易成本在买卖成交时一次性扣除 ---
        day_ret = 0.0
        for c, h in positions.items():
            px = price.get(c)
            if px and h['last_px'] > 0:
                day_ret += (px / h['last_px'] - 1) / mh  # 等权
                h['last_px'] = px
        equity *= (1 + day_ret)

        # --- 卖出检查 ---
        sells = []
        for c, h in positions.items():
            cur_px = price.get(c)
            peak = h['peak']
            hi = high.get(c, cur_px)
            if hi and hi > peak:
                h['peak'] = peak = hi
            can_sell = h.get('t0', False) or i > h['i']
            reason = ''
            if can_sell:
                if cur_px and peak > 0 and (peak - cur_px) / peak >= params['stopDrawdown']:
                    reason = '回撤6%'
                elif c in ma and cur_px and cur_px < ma[c]:
                    reason = '跌破MA20'
            if reason:
                ret = (cur_px * (1 - fr) / h['buy_px'] - 1) * 100
                h.update({'end': date, 'sell_px': cur_px, 'ret': round(ret, 2),
                          'days': i - h['i'], 'reason': reason, 'status': '已结束'})
                trades.append(h)
                sells.append(c)
        for c in sells:
            theme_count[positions[c]['theme']] -= 1
            del positions[c]

        # --- 买入信号(空位时): pending 内同主题去重, 不预占计数(避免未成交时永久占用) ---
        free = mh - len(positions)
        if free > 0 and i >= params['minListed']:
            cand = pick_candidates(enriched, i, codes, names, params, mode)
            used = set(positions.keys())
            pend_theme = Counter()
            for p in cand:
                if free <= 0:
                    break
                if p['code'] in used or theme_count[p['theme']] >= params['perTheme']:
                    continue
                if pend_theme[p['theme']] >= params['perTheme']:
                    continue
                pending.append(p)
                used.add(p['code'])
                pend_theme[p['theme']] += 1
                free -= 1

        eq_curve.append({'date': date, 'eq': round(equity, 4),
                         'pos': ','.join(sorted(positions.keys())) if positions else SAFE})

    # 未平仓按最新价盯市
    for c, h in positions.items():
        h['status'] = '持有中'

    closed = [t for t in trades if t['status'] == '已结束']
    rets = [t['ret'] for t in closed]
    peak_v, mdd = 1.0, 0.0
    for p in eq_curve:
        peak_v = max(peak_v, p['eq'])
        mdd = min(mdd, p['eq'] / peak_v - 1)
    # 年化(按交易日)
    years = len(eq_curve) / 244
    ann = ((equity ** (1 / years)) - 1) * 100 if years > 0 and equity > 0 else 0
    return {
        'mode': mode, 'maxHold': mh, 'cum': round((equity - 1) * 100, 1),
        'equity': round(equity, 4), 'mdd': round(mdd * 100, 1),
        'ann': round(ann, 1),
        'sharpe': round((sum(rets) / len(rets)) / (max(_std(rets), 0.001)) * (244 ** 0.5), 2) if rets else 0,
        'rounds': len(trades),
        'win': round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1) if rets else 0,
        'avgRet': round(sum(rets) / len(rets), 2) if rets else 0,
        'avgDays': round(sum(t['days'] for t in closed) / len(closed), 1) if closed else 0,
        'curve': eq_curve, 'trades': list(reversed(trades)),
        'holding': [{'code': c, 'name': h['name'], 'theme': h['theme'],
                     'buy': h['buy'], 'buy_px': h['buy_px'], 'score': h['score']}
                    for c, h in positions.items()],
        'fee': fr, 'params': params,
    }


def _std(xs):
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    return (sum((x - m) ** 2 for x in xs) / len(xs)) ** 0.5


def param_scan(snapshots, enriched, codes, names):
    """参数敏感性: 5日涨幅阈值 / 持仓数 / 入场模式"""
    scans = {}
    # 5日涨幅阈值扫描(A模式, 2只)
    ret5_scan = []
    for v in [8, 10, 12, 15, 18, 20, 25]:
        p = dict(FILTERS); p['maxRet5'] = v
        r = backtest(snapshots, enriched, codes, names, p, 'A')
        ret5_scan.append({'value': v, 'cum': r['cum'], 'mdd': r['mdd'],
                          'ann': r['ann'], 'sharpe': r['sharpe'], 'rounds': r['rounds'], 'win': r['win']})
    scans['ret5'] = ret5_scan
    # 持仓数扫描(A模式)
    hold_scan = []
    for n in [2, 3, 5, 10]:
        r = backtest(snapshots, enriched, codes, names, FILTERS, 'A', max_hold=n)
        hold_scan.append({'value': n, 'cum': r['cum'], 'mdd': r['mdd'],
                          'ann': r['ann'], 'sharpe': r['sharpe'], 'rounds': r['rounds'], 'win': r['win']})
    scans['hold'] = hold_scan
    return scans


def main():
    snaps = load_snapshots()
    codes = json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8'))
    names = fetch_names(codes)
    kl = load_long_klines(codes)
    print(f'[v1] {len(snaps)}日 | {len(codes)}只 | 预计算...')
    enriched = precompute(snaps, kl)

    results = {}
    for mode in ['A', 'B', 'C']:
        r = backtest(snaps, enriched, codes, names, FILTERS, mode)
        results[mode] = r
        print(f'[v1-{mode}] {r["rounds"]}轮 | 累计{r["cum"]}% | 年化{r["ann"]}% | '
              f'MDD{r["mdd"]}% | 夏普{r["sharpe"]} | 胜率{r["win"]}%')

    print('[v1] 参数扫描...')
    scans = param_scan(snapshots=snaps, enriched=enriched, codes=codes, names=names)
    for k, v in scans.items():
        print(f'  {k}:', [(x['value'], x['cum'], x['mdd']) for x in v])

    out = {
        'modes': results, 'scans': scans, 'params': FILTERS, 'weights': WEIGHTS,
        'dateStart': snaps[0]['date'], 'dateEnd': snaps[-1]['date'],
        'poolSize': len(codes), 'feeNote': '万2双边',
    }
    json.dump(out, open(CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
    print(f'[v1 done] {CACHE}')


if __name__ == '__main__':
    main()
