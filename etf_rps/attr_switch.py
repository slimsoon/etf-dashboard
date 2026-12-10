#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""切换规则对比: A卖出后才切(现役) vs B主动切换(趋势分被超越即换)。
隔离脚本,不写现役文件。同一快照/趋势分/买入卖出规则, 只有"是否主动切换"不同。
- A: 持仓期间只判卖出(回撤6%/跌破MA20), 卖出后空仓才选新标的
- B-exact: 只要最高分合格候选 > 持仓分(严格大于)就切换
- B+10/+30: 候选分超过持仓分N分以上才切换(降换手)
成本:-cost_bps 为单边万分之N, 默认0; 另跑一次成本敏感。
"""
import os, sys, json

ETF = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(ETF)
MOM = os.path.join(ROOT, 'etf_momentum_rotation')
HIST = os.path.join(MOM, 'results_hist')
OUT = os.path.join(ETF, 'data', 'switch_compare.json')

sys.path.insert(0, ETF)
import engine_v2 as ev
ev.NAV_CACHE = os.path.join(HIST, '_no_nav.json'); ev._NAV = {}
ev.PREMIUM_THRESHOLD = 1e9   # 关溢价

rows = json.load(open(os.path.join(ETF, 'data', 'etf_names_verified.json'), encoding='utf-8'))['rows']
NAMES = {r['code']: (r.get('tencent') or r.get('name') or '') for r in rows}

from attr_alpha import build_snapshots

def replay(snaps, trend_data, codes, mode='sell', gap=0, cost_bps=0, premium=0):
    top5, top10, order_by_day, trend = trend_data
    # 预计算每天合格候选(按趋势分降序), 供两种模式共用
    # premium>0 时对候选做高溢价过滤(对齐现役5%): 溢价超阈值剔除后顺延
    daily_q = []
    for i, snap in enumerate(snaps):
        q = []
        for c in codes:
            rv = snap['rps'].get(c, {})
            if rv.get('20', 0) > 95 and rv.get('60', 0) > 80:
                s5 = 0
                for j in range(i, -1, -1):
                    if c in top5[j]:
                        s5 += 1
                    else:
                        break
                if s5 >= 3:
                    if premium:
                        pp = ev.nav_premium(c, snap['date'], snap['px'].get(c))
                        if pp is not None and pp > premium:
                            continue
                    q.append((c, trend[i].get(c, 0)))
        q.sort(key=lambda x: (-x[1], x[0]))
        daily_q.append(q)

    trades = []; eq_curve = []; holding = None; pending = None
    equity = 1.0; switch_cnt = 0; cost_total = 0.0
    for i, snap in enumerate(snaps):
        date = snap['date']; price = snap['px']; ma = snap['ma20']; high = snap.get('high', {})
        open_px = snap.get('open', {}); prev_px = snaps[i-1]['px'] if i > 0 else {}

        # 1. T+1开盘执行pending买入
        if pending and not holding:
            c = pending['code']; px = open_px.get(c) or price.get(c)
            if px:
                if cost_bps:
                    equity *= (1 - cost_bps/10000); cost_total += cost_bps/10000
                holding = {'code':c, 'name':NAMES.get(c,c), 'buy':date, 'buy_px':px,
                           'peak':max(px, high.get(c,px)), 'i':i,
                           't0':ev.is_t0(c, NAMES.get(c,c)), 'last_px':px, 'status':'持有中'}
            pending = None

        # 2. 盯市(收盘)
        day_eq = 0.0
        if holding:
            c = holding['code']; px = price.get(c)
            if px:
                base = holding.get('last_px', holding['buy_px'])
                if base > 0:
                    day_eq = px/base - 1
                    holding['last_px'] = px
        equity *= (1 + day_eq)

        # 3. 卖出判定 / 主动切换判定
        switch_now = False; new_code = None
        if holding:
            c = holding['code']; cur_px = price.get(c); peak = holding['peak']; hi = high.get(c, cur_px)
            if hi and hi > peak: holding['peak'] = peak = hi
            can_sell = holding.get('t0', False) or i > holding['i']
            sell = False; reason = ''
            if can_sell:
                if cur_px and peak > 0 and (peak - cur_px)/peak >= 0.06:
                    sell = True; reason = '回撤6%'
                elif c in ma and cur_px and cur_px < ma[c]:
                    sell = True; reason = '跌破MA20'
                if mode != 'sell' and not sell:
                    hold_score = trend[i].get(c, -1e9)
                    q = daily_q[i]
                    if q and q[0][0] != c:
                        best_code, best_score = q[0]
                        if best_score > hold_score + gap:
                            sell = True; reason = '主动切换'; switch_now = True; new_code = best_code
            if sell:
                px_exit = cur_px or holding.get('last_px') or holding['buy_px']
                ret = (px_exit/holding['buy_px'] - 1)*100
                holding.update({'end':date, 'sell_px':px_exit, 'ret':round(ret,2),
                                'days':i-holding['i'], 'reason':reason, 'status':'已结束'})
                trades.append(holding)
                if cost_bps and switch_now:
                    equity *= (1 - cost_bps/10000); cost_total += cost_bps/10000
                if switch_now: switch_cnt += 1
                holding = None
                if switch_now and new_code:
                    pending = {'code': new_code}

        # 4. 空仓买入信号(T日收盘确认, T+1开盘执行)
        if not holding and not pending and i >= 2:
            q = daily_q[i]
            if q:
                pending = {'code': q[0][0]}

        pos_days = sum(1 for x in eq_curve if x['pos'] != 'CASH')
        eq_curve.append({'date':date, 'eq':equity, 'pos':holding['code'] if holding else 'CASH'})

    peak = 1.0; mdd = 0.0
    for p in eq_curve:
        peak = max(peak, p['eq']); mdd = min(mdd, p['eq']/peak - 1)
    closed = [t for t in trades if t['status']=='已结束']
    rets = [t['ret'] for t in closed]
    hold_days = sum(1 for p in eq_curve if p['pos'] != 'CASH')
    return {'mode':mode, 'gap':gap, 'cost_bps':cost_bps,
            'cumulative':round((equity-1)*100,1), 'mdd':round(mdd*100,1),
            'rounds':len(trades), 'switches':switch_cnt,
            'winRate':round(sum(1 for r in rets if r>0)/len(rets)*100,1) if rets else 0,
            'holdRatio':round(hold_days/len(eq_curve)*100,1),
            'avgDays':round(sum(t['days'] for t in closed)/len(closed),1) if closed else 0,
            'costDragPct':round(cost_total*100,1)}

if __name__ == '__main__':
    kl = json.load(open(os.path.join(HIST,'kline_tdx_2015_2026.json'), encoding='utf-8'))
    codes = sorted(kl.keys())
    snaps, _ = build_snapshots(kl, codes)
    td = ev.precompute_trend(snaps)
    print(f'[数据] 精选池{len(codes)}只 快照{len(snaps)}日 {snaps[0]["date"]}~{snaps[-1]["date"]}')
    cfgs = [('sell',0), ('switch',0), ('switch',10), ('switch',30), ('switch',60)]
    res = {}
    for mode, gap in cfgs:
        tag = f'{mode}' if mode=='sell' else f'{mode}+{gap}'
        r = replay(snaps, td, codes, mode=mode, gap=gap)
        res[tag] = r
        print(f'[{tag:>11}] 累计{r["cumulative"]:>8}% 回撤{r["mdd"]:>7}% 轮次{r["rounds"]:>4} '
              f'主动切换{r["switches"]:>4} 胜率{r["winRate"]:>5}% 持仓占比{r["holdRatio"]:>5}% 均持{r["avgDays"]}日')
    # 成本敏感: 对换手最凶的两档加重算
    for mode, gap in [('switch',0), ('switch',10)]:
        for bps in [2, 5]:
            tag = f'{mode}+{gap}_cost{bps}'
            r = replay(snaps, td, codes, mode=mode, gap=gap, cost_bps=bps)
            res[tag] = r
            print(f'[{tag:>16}] 累计{r["cumulative"]:>8}% 回撤{r["mdd"]:>7}% 成本拖累{r["costDragPct"]}%')
    json.dump(res, open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[saved]', OUT)
