#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""卖出条件替换对比(隔离脚本,不写现役文件/看板):
   固定买入信号=轮动策略(RPS20>95&RPS60>80&连续3日前5,趋势分排序,溢价>5%剔除顺延),
   只把【卖出条件】从轮动旧口径(回撤6%/跌破MA20, 2026-12-20前基准)替换为动量轮动的7条平仓条件。
   同一快照/同一池/溢价5%/同一执行框架, 单变量对比。

   动量7条(对齐 signal_engine.check_exits, config.yaml exit段):
     趋势1: 连续2日 m2<0 (收盘<MA20)
     趋势2: 连续2日 m4<0 (MA20<MA60)
     趋势3: 连续2日 m1<0 (20日涨幅<0)
     相对4: 连续2日 rank>3
     相对5: 连续2日 score<65
     风控6: 固定止损 持仓收益<=-8% (独立,无需连续)
     风控7: 移动止盈 最高收盘浮盈曾达5% 且 从最高收盘回撤>=4% (独立)
   动量每日指标来自 momentum/results/daily_ranking.csv; 某日该票不在CSV→视为动量指标缺失,该日不触发动量卖出。
"""
import os, sys, json, csv
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ETF = os.path.join(ROOT, 'etf_rps')
MOM = os.path.join(ROOT, 'etf_momentum_rotation')
OUT = os.path.join(ETF, 'data', 'exit_condition_compare.json')

sys.path.insert(0, ETF)
import engine_v2 as ev
ev.NAV_CACHE = os.path.join(ETF, 'data', 'nav_all.json')   # 现役溢价口径(绝对路径)
ev._NAV = None                                             # 惰性按现役格式加载
snaps = ev.load_snapshots()
codes = json.load(open(os.path.join(ETF, 'data', 'codes.json'), encoding='utf-8'))
td = ev.precompute_trend(snaps)
NAMES = {r['code']: (r.get('tencent') or r.get('name') or '') for r in
         json.load(open(os.path.join(ETF, 'data', 'etf_names_verified.json'), encoding='utf-8'))['rows']}
print(f'[数据] 快照{len(snaps)}日 {snaps[0]["date"]}~{snaps[-1]["date"]} 池{len(codes)}只')

# ---- 动量每日排名索引: (date,code) -> {rank,score,m1,m2,m4} ----
rank_idx = {}
with open(os.path.join(MOM, 'results', 'daily_ranking.csv'), encoding='utf-8-sig') as f:
    for row in csv.DictReader(f):
        rank_idx[(row['date'], row['code'])] = {
            'rank': int(row['rank']), 'score': float(row['score']),
            'm1': float(row['m1']), 'm2': float(row['m2']), 'm4': float(row['m4']),
        }
print(f'[动量排名] 索引 {len(rank_idx)} 条 (date,code)')

# ---- 预计算每天合格买入候选(轮动买入信号,含溢价过滤), A/B 共用 ----
top5, top10, order_by_day, trend = td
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
                pp = ev.nav_premium(c, snap['date'], snap['px'].get(c))
                if pp is not None and pp > 5.0:
                    continue
                q.append((c, trend[i].get(c, 0)))
    q.sort(key=lambda x: (-x[1], x[0]))
    daily_q.append(q)

EXIT_MODES = {
    'rps':       '轮动旧口径(实验基准): 回撤6%(盘中最高)/跌破MA20',
    'mom_risk':  '动量仅风控: 止损8% + 移动止盈5%/4%',
    'mom_trend': '动量仅趋势相对: 连续2日(MA20/MA60/20日涨幅/排名/评分)',
    'mom_all':   '动量全套7条',
}
CFG_MOM = {'need': 2, 'stop': -0.08, 'tt_trigger': 0.05, 'tt_dd': 0.04,
           'out_top': 3, 'score_below': 65.0}


def replay(exit_mode='rps', cost_bps=0):
    trades, eq_curve, reason_cnt = [], [], Counter()
    holding = None; pending = None; equity = 1.0
    for i, snap in enumerate(snaps):
        date = snap['date']; price = snap['px']; ma = snap['ma20']; high = snap.get('high', {})
        open_px = snap.get('open', {}); prev_px = snaps[i-1]['px'] if i > 0 else {}

        # 1. T+1 开盘执行买入
        if pending and not holding:
            c = pending['code']; px = open_px.get(c) or price.get(c)
            if px:
                if cost_bps:
                    equity *= (1 - cost_bps/10000)
                holding = {'code': c, 'name': NAMES.get(c, c), 'buy': date, 'buy_px': px,
                           'peak': max(px, high.get(c, px)), 'peak_close': px, 'i': i,
                           't0': ev.is_t0(c, NAMES.get(c, c)), 'last_px': px, 'cons': {},
                           'status': '持有中'}
            pending = None

        # 2. 盯市
        day_eq = 0.0
        if holding:
            c = holding['code']; px = price.get(c)
            if px:
                base = holding.get('last_px', holding['buy_px'])
                if base > 0:
                    day_eq = px/base - 1
                    holding['last_px'] = px
        equity *= (1 + day_eq)

        # 3. 卖出判定
        sell = False; reason = ''
        if holding:
            c = holding['code']; cur_px = price.get(c)
            can_sell = holding.get('t0', False) or i > holding['i']
            if can_sell and cur_px:
                if exit_mode == 'rps':
                    peak = holding['peak']; hi = high.get(c, cur_px)
                    if hi and hi > peak:
                        holding['peak'] = peak = hi
                    if peak > 0 and (peak - cur_px)/peak >= 0.06:
                        sell = True; reason = '回撤6%'
                    elif c in ma and cur_px < ma[c]:
                        sell = True; reason = '跌破MA20'
                else:
                    # 动量卖出: 逐日维护峰值和连续计数器(对齐 signal_engine)
                    cons = holding['cons']
                    peak_close = max(holding.get('peak_close') or holding['buy_px'], cur_px)
                    holding['peak_close'] = peak_close
                    rv = rank_idx.get((date, c))
                    def streak(key, cond):
                        cons[key] = cons.get(key, 0) + 1 if cond else 0
                        return cons[key]
                    # 趋势/相对5条(连续need日); 动量指标缺失则该票当日不触发动量卖出
                    if rv is not None:
                        if exit_mode in ('mom_trend', 'mom_all'):
                            n1 = streak('below_ma20', rv['m2'] < 0)
                            n2 = streak('ma20_below_ma60', rv['m4'] < 0)
                            n3 = streak('ret20_neg', rv['m1'] < 0)
                            n4 = streak('rank_out', rv['rank'] > CFG_MOM['out_top'])
                            n5 = streak('score_low', rv['score'] < CFG_MOM['score_below'])
                            need = CFG_MOM['need']
                            if not sell and n1 >= need: sell = True; reason = '趋势1:连续2日<MA20'
                            if not sell and n2 >= need: sell = True; reason = '趋势2:连续2日MA20<MA60'
                            if not sell and n3 >= need: sell = True; reason = '趋势3:连续2日20日涨幅<0'
                            if not sell and n4 >= need: sell = True; reason = '相对4:连续2日排名跌出前3'
                            if not sell and n5 >= need: sell = True; reason = '相对5:连续2日评分<65'
                        else:
                            # mom_risk 模式也更新计数器(保持后续若切换的状态一致),只用不触发
                            streak('below_ma20', rv['m2'] < 0)
                            streak('ma20_below_ma60', rv['m4'] < 0)
                            streak('ret20_neg', rv['m1'] < 0)
                            streak('rank_out', rv['rank'] > CFG_MOM['out_top'])
                            streak('score_low', rv['score'] < CFG_MOM['score_below'])
                    # 风控2条(独立,无需连续)
                    if exit_mode in ('mom_risk', 'mom_all'):
                        ret = cur_px / holding['buy_px'] - 1
                        if not sell and ret <= CFG_MOM['stop']:
                            sell = True; reason = f'风控6:止损{ret*100:.1f}%<=-8%'
                        if not sell and peak_close / holding['buy_px'] - 1 >= CFG_MOM['tt_trigger'] \
                                and cur_px / peak_close - 1 <= -CFG_MOM['tt_dd']:
                            sell = True; reason = '风控7:移动止盈5%/回撤4%'
            if sell:
                px_exit = cur_px or holding.get('last_px') or holding['buy_px']
                ret = (px_exit/holding['buy_px'] - 1)*100
                holding.update({'end': date, 'sell_px': px_exit, 'ret': round(ret, 2),
                                'days': i-holding['i'], 'reason': reason, 'status': '已结束'})
                trades.append(holding)
                reason_cnt[reason.split(':')[0]] += 1
                holding = None

        # 4. 空仓买入信号
        if not holding and not pending and i >= 2:
            q = daily_q[i]
            if q:
                pending = {'code': q[0][0]}

        eq_curve.append({'date': date, 'eq': equity, 'pos': holding['code'] if holding else 'CASH'})

    peak = 1.0; mdd = 0.0
    for p in eq_curve:
        peak = max(peak, p['eq']); mdd = min(mdd, p['eq']/peak - 1)
    closed = [t for t in trades if t['status'] == '已结束']
    rets = [t['ret'] for t in closed]
    hold_days = sum(1 for p in eq_curve if p['pos'] != 'CASH')
    # 夏普(日收益序列)
    rets_d = [eq_curve[k]['eq']/eq_curve[k-1]['eq'] - 1 for k in range(1, len(eq_curve))]
    import statistics
    sharpe = (statistics.mean(rets_d)/statistics.stdev(rets_d)*252**0.5) if len(rets_d) > 1 and statistics.stdev(rets_d) > 0 else 0
    return {'mode': exit_mode, 'desc': EXIT_MODES[exit_mode], 'cost_bps': cost_bps,
            'cumulative': round((equity-1)*100, 1), 'mdd': round(mdd*100, 1),
            'sharpe': round(sharpe, 3), 'rounds': len(trades),
            'winRate': round(sum(1 for r in rets if r > 0)/len(rets)*100, 1) if rets else 0,
            'holdRatio': round(hold_days/len(eq_curve)*100, 1),
            'avgDays': round(sum(t['days'] for t in closed)/len(closed), 1) if closed else 0,
            'reasonCnt': dict(reason_cnt)}


if __name__ == '__main__':
    res = {}
    for mode in ['rps', 'mom_risk', 'mom_trend', 'mom_all']:
        r = replay(mode, cost_bps=0)
        res[mode] = r
        print(f'[{mode:>10}] 累计{r["cumulative"]:>8}% 回撤{r["mdd"]:>7}% 夏普{r["sharpe"]:>6} '
              f'轮次{r["rounds"]:>4} 胜率{r["winRate"]:>5}% 持仓{r["holdRatio"]:>5}% 均持{r["avgDays"]:>4}日')
        print(f'            卖出原因: {r["reasonCnt"]}')
    # 成本敏感(单边万2.5, ETF实际费率量级)
    print('\n--- 成本敏感(单边万2.5) ---')
    for mode in ['rps', 'mom_risk', 'mom_all']:
        r = replay(mode, cost_bps=2.5)
        res[mode+'_cost25'] = r
        print(f'[{mode:>10}+cost] 累计{r["cumulative"]:>8}% 回撤{r["mdd"]:>7}% 轮次{r["rounds"]:>4}')
    json.dump(res, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('\n[saved]', OUT)
