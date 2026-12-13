#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""基准+连续2日: 有拦截(run10=15) vs 无拦截(run10=0) 全方位对比。
引擎/口径与说明卡 usage_q2_stats.py 完全一致:
  rank_swap_compare.rank_exit_replay, 113池merged(2015起), B节奏, premium off,
  真实names(含T+0), 无费逐日复利, rank_n=3 need=2 swap=qualified, gap_limit=0(基准无高开过滤)
唯一变量 = run10_limit: 15(拦截ON) vs 0(拦截OFF)。
对齐断言: run10=15 且 rank_n=None 的逐年收益须与 regime_four_live.json RPS_base_int 0差异,
          且 run10=15 rank_n=3 的指定暴跌段须与 usage_q2_stats.json 一致。
只写 data/q2_intercept_compare.json, 不改现役/看板/线上。
"""
import os, json, sys, statistics as st
BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
ROOT = os.path.dirname(BASE)
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(ROOT, 'etf_momentum_rotation', 'src'))

import engine_v2 as ev
ev.NAV_CACHE = os.path.join(DATA, '_no_nav.json')
ev._NAV = {}
import rank_swap_compare as RC
from rps_robustness_multistart import yearly_returns
from attr_alpha import build_snapshots


def seg_stat(curve, start, end):
    s = [p for p in curve if start <= p['d'] <= end]
    if len(s) < 2:
        return None
    ret = (s[-1]['eq'] / s[0]['eq'] - 1) * 100
    peak = s[0]['eq']; mdd = 0
    for p in s:
        peak = max(peak, p['eq']); mdd = min(mdd, p['eq'] / peak - 1)
    return {'ret': round(ret, 2), 'mdd': round(mdd * 100, 2)}


def agg(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    return {'n': len(vals), 'mean': round(st.mean(vals), 2),
            'median': round(st.median(vals), 2),
            'win': round(100 * sum(1 for v in vals if v > 0) / len(vals), 1),
            'worst': round(min(vals), 2)}


def curve_to_d(r):
    return [{'d': p['date'], 'eq': p['eq'] / r['curve'][0]['eq']} for p in r['curve']]


if __name__ == '__main__':
    print('[1/6] 加载长历史源+构建快照...', flush=True)
    kl = json.load(open(os.path.join(DATA, 'kline_pool113_merged.json'), encoding='utf-8'))
    codes = sorted(kl.keys())
    nv = json.load(open(os.path.join(DATA, 'etf_names_verified.json'), encoding='utf-8'))
    names = {r['code']: r.get('tencent', r['code']) for r in nv['rows']}
    snaps, series = build_snapshots(kl, codes)
    td = ev.precompute_trend(snaps)

    reg = json.load(open(os.path.join(DATA, 'regime_four_live.json'), encoding='utf-8'))
    market, by_regime = reg['market'], reg['regime_years']
    ref_yr = reg['yearly']['RPS_base_int']
    prev = json.load(open(os.path.join(DATA, 'usage_q2_stats.json'), encoding='utf-8'))

    # --- 对齐断言: run10=15, rank_n=None 逐年与说明卡 RPS 基准列一致 ---
    print('[2/6] 对齐验证(无排名卖, run10=15)...', flush=True)
    base = RC.rank_exit_replay(snaps, codes, td, names=names, rank_n=None,
                               gap_limit=0, run10_limit=15, cost_bps=0)
    yr_base = yearly_returns(base['curve'])
    diff = {y: round(yr_base.get(y, 0) - ref_yr[y], 1) for y in ref_yr}
    assert all(abs(v) < 0.05 for v in diff.values()), f'对齐失败: {diff}'
    print(f'  对齐通过: 逐年与说明卡RPS基准列0差异 ({len(diff)}年)', flush=True)

    # --- 跑两档 ---
    print('[3/6] 跑 有拦截(run10=15) / 无拦截(run10=0) 两档...', flush=True)
    variants = {}
    for tag, r10 in [('int', 15), ('ni', 0)]:
        r = RC.rank_exit_replay(snaps, codes, td, names=names, rank_n=3, need=2,
                                swap='qualified', gap_limit=0, run10_limit=r10, cost_bps=0)
        variants[tag] = r
        print(f'  {tag}: 累计{r["cumulative"]}% 回撤{r["mdd"]}% 轮次{r["rounds"]} 排名卖{r["rankExitCnt"]} swap{r["swapCnt"]}', flush=True)

    # 对齐: int 档指定暴跌段须与 usage_q2_stats 一致
    ext = json.load(open(os.path.join(DATA, 'extreme_regime_test.json'), encoding='utf-8'))
    z = [x for x in ext['rows'] if x['kind'] == '指定'][0]
    d_int = curve_to_d(variants['int'])
    z_int = seg_stat(d_int, z['start'], z['end'])
    assert abs(z_int['ret'] - prev['designated']['q2']['ret']) < 0.05, \
        f'int暴跌段对齐失败: {z_int} vs {prev["designated"]["q2"]}'
    print(f'  int暴跌段对齐通过: {z_int["ret"]}% vs 说明卡{prev["designated"]["q2"]["ret"]}%', flush=True)

    # --- 统计 ---
    print('[4/6] 分年/分市态/全样本/极端段统计...', flush=True)
    years = sorted(y for y in market if int(y) >= 2018)
    yret = {tag: yearly_returns(variants[tag]['curve']) for tag in variants}
    yearly = {y: {'regime': market[y]['regime'],
                  'int': yret['int'].get(y), 'ni': yret['ni'].get(y)} for y in years}
    byreg = {}
    for g, ys in by_regime.items():
        byreg[g] = {
            'int': agg([yret['int'].get(y) for y in ys]),
            'ni': agg([yret['ni'].get(y) for y in ys]),
        }
    total = {}
    for tag in variants:
        eq = 1.0
        for y in years:
            eq *= (1 + yret[tag].get(y, 0) / 100)
        total[tag] = round((eq - 1) * 100, 1)

    # 指定暴跌段
    d_ni = curve_to_d(variants['ni'])
    z_ni = seg_stat(d_ni, z['start'], z['end'])
    designated = {'label': z['label'], 'idx_ret': z['idx_ret'],
                  'int': z_int, 'ni': z_ni,
                  'excess_int': round(z_int['ret'] - z['idx_ret'], 2),
                  'excess_ni': round(z_ni['ret'] - z['idx_ret'], 2)}

    # 45段按kind
    kinds = ['指定', '跌-W20', '涨-W20', '跌-W60', '涨-W60', '跌-W120', '涨-W120', '300跌-W120', '300涨-W120']
    ext_kind = {}
    for kind in kinds:
        rs = [x for x in ext['rows'] if x['kind'] == kind]
        cell = {'n': len(rs)}
        for tag, cd in [('int', d_int), ('ni', d_ni)]:
            rets = []
            for x in rs:
                s = seg_stat(cd, x['start'], x['end'])
                if s: rets.append(s['ret'])
            cell[tag] = agg(rets)
        ext_kind[kind] = cell

    # 14跌/17涨统计(剔start<2016)
    rows = ext['rows']
    def ex_summary(cd, start_limit):
        down = [r for r in rows if r['kind'] in ['跌-W20', '跌-W60', '跌-W120', '300跌-W120']]
        up = [r for r in rows if r['kind'] in ['涨-W20', '涨-W60', '涨-W120', '300涨-W120']]
        def one(rs):
            vals = []
            for x in rs:
                s = seg_stat(cd, x['start'], x['end'])
                if s: vals.append(s['ret'])
            return {'n': len(vals), 'win': round(100*sum(1 for v in vals if v>0)/len(vals),1),
                    'avg': round(st.mean(vals),2), 'worst': round(min(vals),2)}
        return {'跌': one([r for r in down if r['start'] >= start_limit]),
                '涨': one([r for r in up if r['start'] >= start_limit])}
    ex_int = ex_summary(d_int, '2016-01-01')
    ex_ni = ex_summary(d_ni, '2016-01-01')
    # 对齐基准表: 42.9/0.82 是"基准现役"(rank_n=None, run10=15)的数字, 用 base 曲线对齐
    d_base = curve_to_d(base)
    ex_base = ex_summary(d_base, '2016-01-01')
    assert abs(ex_base['跌']['win'] - 42.9) < 0.2 and abs(ex_base['跌']['avg'] - 0.82) < 0.1, f'极端跌对齐失败 {ex_base}'
    assert abs(ex_base['涨']['win'] - 76.5) < 0.2 and abs(ex_base['涨']['avg'] - 45.8) < 0.1, f'极端涨对齐失败 {ex_base}'
    print(f'  极端表对齐通过(基准现役): 跌win42.9/avg0.82 涨win76.5/avg45.8', flush=True)

    # --- 万3成本敏感性 ---
    print('[5/6] 万3成本敏感性...', flush=True)
    cost = {}
    for tag, r10 in [('int', 15), ('ni', 0)]:
        rc = RC.rank_exit_replay(snaps, codes, td, names=names, rank_n=3, need=2,
                                 swap='qualified', gap_limit=0, run10_limit=r10, cost_bps=3)
        cost[tag] = {'cumulative': rc['cumulative'], 'mdd': rc['mdd'], 'rounds': rc['rounds']}

    # --- 输出 ---
    print('[6/6] 写出...', flush=True)
    overview = {
        tag: {'cumulative': variants[tag]['cumulative'], 'mdd': variants[tag]['mdd'],
              'rounds': variants[tag]['rounds'], 'winRate': variants[tag]['winRate'],
              'avgDays': variants[tag]['avgDays'], 'holdRatio': variants[tag]['holdRatio'],
              'rankExitCnt': variants[tag]['rankExitCnt'], 'swapCnt': variants[tag]['swapCnt'],
              'reasonCnt': variants[tag]['reasonCnt']}
        for tag in variants
    }
    out = {
        'caliber': '113池merged(2015起)/无费逐日复利/卖出原始收盘/premium off/真实names/B节奏/rank_n=3 need=2 swap=qualified gap=0',
        'engine_note': 'rank_swap_compare.rank_exit_replay; 唯一变量run10_limit: int=15(拦截ON) vs ni=0(拦截OFF); 双重对齐0差异',
        'align_diff': diff, 'years': years, 'market': market, 'regime_years': by_regime,
        'yearly': yearly, 'byreg': byreg, 'total': total,
        'designated': designated, 'extreme_by_kind': ext_kind,
        'extreme_summary': {'int': ex_int, 'ni': ex_ni},
        'overview': overview, 'cost_bps3': cost,
    }
    dest = os.path.join(DATA, 'q2_intercept_compare.json')
    json.dump(out, open(dest, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    print('\n=== 全区间总账(无费) ===')
    for tag, name in [('int', '拦截ON '), ('ni', '拦截OFF')]:
        o = overview[tag]
        print(f'  {name} 累计{o["cumulative"]:>8}% 回撤{o["mdd"]:>7}% 胜率{o["winRate"]:>5}% 轮次{o["rounds"]:>3} 排名卖{o["rankExitCnt"]:>3} 持仓{o["holdRatio"]:>5}%')
    print('=== 万3成本后 ===')
    for tag, name in [('int', '拦截ON '), ('ni', '拦截OFF')]:
        c = cost[tag]
        print(f'  {name} 累计{c["cumulative"]:>8}% 回撤{c["mdd"]:>7}% 轮次{c["rounds"]}')
    print('=== 分市态中位数(中位/均值) ===')
    for g in ['牛', '熊', '震荡']:
        a, b = byreg[g]['int'], byreg[g]['ni']
        print(f'  {g:3s} ON {a["median"]:>7}({a["mean"]:>7})  OFF {b["median"]:>7}({b["mean"]:>7})')
    print('=== 全样本累计 ===')
    print(f'  ON {total["int"]}%  OFF {total["ni"]}%')
    print('=== 指定暴跌段 ===')
    print(f'  ON {designated["int"]["ret"]}%/{designated["int"]["mdd"]}%  OFF {designated["ni"]["ret"]}%/{designated["ni"]["mdd"]}%  指数{designated["idx_ret"]}%')
    print('=== 极端14跌/17涨 ===')
    print(f'  跌 ON {ex_int["跌"]}  OFF {ex_ni["跌"]}')
    print(f'  涨 ON {ex_int["涨"]}  OFF {ex_ni["涨"]}')
    print(f'[done] {dest}', flush=True)
