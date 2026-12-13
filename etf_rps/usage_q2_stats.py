#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""为「策略适用性说明卡」生成'基准+拦截+连续2日'档, 与说明卡现有RPS列严格同口径。

口径(与说明卡 regime_four_live.json / full_compare_all4.json 的 RPS列完全一致):
  引擎 = rank_swap_compare.rank_exit_replay (精确复刻 engine_v2.build_replay B节奏主循环)
  长历史源 = kline_pool113_merged.json (2015起), premium OFF, 无费逐日复利, run10=15拦截
  names = 真实名称(与说明卡一致, 不是names=code)
  连续2日 = 趋势分全池排名连续2日跌出前3 → 卖出 + 当日换可下单第一
  对齐验证: rank_n=None,gap=0 逐年收益须与 regime_four_live.json 的 RPS_base_int 逐点一致

统计方法(与说明卡同源):
  分年 = yearly_returns; 分市态 = regime_four_live 的 market/regime_years + median/mean
  全样本累计 = 分年复利(2018-2026); 暴跌段/极端45段 = extreme_regime_test.json 区间 + seg_stat/agg
只写 data/usage_q2_stats.json, 不改现役/线上。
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

START, END = '2015-01-05', '2026-12-11'


def seg_stat(curve, start, end):
    """与 full_compare_all4.seg_stat 完全一致(输入 {'d','eq'})。"""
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


if __name__ == '__main__':
    print('[1/5] 加载长历史源+构建快照...', flush=True)
    kl = json.load(open(os.path.join(DATA, 'kline_pool113_merged.json'), encoding='utf-8'))
    codes = sorted(kl.keys())
    nv = json.load(open(os.path.join(DATA, 'etf_names_verified.json'), encoding='utf-8'))
    names = {r['code']: r.get('tencent', r['code']) for r in nv['rows']}
    snaps, series = build_snapshots(kl, codes)
    td = ev.precompute_trend(snaps)

    reg = json.load(open(os.path.join(DATA, 'regime_four_live.json'), encoding='utf-8'))
    market, by_regime = reg['market'], reg['regime_years']
    ref_yr = reg['yearly']['RPS_base_int']

    def curve_to_d(r):
        return [{'d': p['date'], 'eq': p['eq'] / r['curve'][0]['eq']} for p in r['curve']]

    print('[2/5] 跑基准+拦截现役(验证对齐)...', flush=True)
    base = RC.rank_exit_replay(snaps, codes, td, names=names, rank_n=None,
                               gap_limit=0, run10_limit=15, cost_bps=0)
    yr_base = yearly_returns(base['curve'])
    diff = {y: round(yr_base.get(y, 0) - ref_yr[y], 1) for y in ref_yr}
    assert all(abs(v) < 0.05 for v in diff.values()), f'现役对齐失败: {diff}'
    print(f'  对齐通过: 逐年与说明卡RPS基准列0差异 ({len(diff)}年)', flush=True)

    print('[3/5] 跑基准+拦截+连续2日(换可下单第一)...', flush=True)
    q2 = RC.rank_exit_replay(snaps, codes, td, names=names, rank_n=3, need=2,
                             swap='qualified', gap_limit=0, run10_limit=15, cost_bps=0)
    yr_q2 = yearly_returns(q2['curve'])
    q2_d = curve_to_d(q2)

    # 分年 + 分市态
    years = sorted(y for y in market if int(y) >= 2018)
    yearly = {y: {'regime': market[y]['regime'], 'base': yr_base.get(y),
                  'q2': yr_q2.get(y)} for y in years}
    byreg = {}
    for g, ys in by_regime.items():
        byreg[g] = {
            'base': agg([yr_base.get(y) for y in ys]),
            'q2': agg([yr_q2.get(y) for y in ys]),
        }
    # 全样本累计(2018-2026复利)
    total = {}
    for tag, yr in [('base', yr_base), ('q2', yr_q2)]:
        eq = 1.0
        for y in years:
            eq *= (1 + yr.get(y, 0) / 100)
        total[tag] = round((eq - 1) * 100, 1)

    print('[4/5] 暴跌段+极端45段...', flush=True)
    ext = json.load(open(os.path.join(DATA, 'extreme_regime_test.json'), encoding='utf-8'))
    # 指定暴跌段
    z = [x for x in ext['rows'] if x['kind'] == '指定'][0]
    zd = seg_stat(q2_d, z['start'], z['end'])
    designated = {'label': z['label'], 'idx_ret': z['idx_ret'], 'q2': zd,
                  'excess': round(zd['ret'] - z['idx_ret'], 2)}
    # 45段按kind聚合(q2), 复制 full_compare_all4 的9类口径
    kinds = ['指定', '跌-W20', '涨-W20', '跌-W60', '涨-W60', '跌-W120', '涨-W120', '300跌-W120', '300涨-W120']
    ext_q2 = {}
    for kind in kinds:
        rs = [x for x in ext['rows'] if x['kind'] == kind]
        rets = []
        for x in rs:
            s = seg_stat(q2_d, x['start'], x['end'])
            if s: rets.append(s['ret'])
        ext_q2[kind] = {'n': len(rs), 'q2': agg(rets)}

    # 说明卡"历史极端区间统计"表: 14跌/17涨(剔start<2016), 与 extreme_regime_test.summary 同口径
    base_d = curve_to_d(base)
    def ex_summary(curve_d, start_limit):
        down = [r for r in rows if r['kind'] in ['跌-W20', '跌-W60', '跌-W120', '300跌-W120']]
        up = [r for r in rows if r['kind'] in ['涨-W20', '涨-W60', '涨-W120', '300涨-W120']]
        def one(rs):
            vals = []
            for x in rs:
                s = seg_stat(curve_d, x['start'], x['end'])
                if s: vals.append(s['ret'])
            return {'n': len(vals), 'win': round(100*sum(1 for v in vals if v>0)/len(vals),1),
                    'avg': round(st.mean(vals),2), 'worst': round(min(vals),2)}
        # 逐段用 seg_stat 的收益与 extreme_regime_test 原始 rows['ret'] 对齐校验(基准)
        return {'跌': one([r for r in down if r['start'] >= start_limit]),
                '涨': one([r for r in up if r['start'] >= start_limit])}
    rows = ext['rows']
    ex_base = ex_summary(base_d, '2016-01-01')
    ex_q2 = ex_summary(q2_d, '2016-01-01')
    # 验证基准能复现说明卡: 跌 win42.9/avg0.82/worst-20.5, 涨 win76.5/avg45.8
    ref_ex = {'跌': (42.9, 0.82, -20.5), '涨': (76.5, 45.8, None)}
    assert abs(ex_base['跌']['win']-42.9)<0.2 and abs(ex_base['跌']['avg']-0.82)<0.1, f'极端跌对齐失败 {ex_base}'
    assert abs(ex_base['涨']['win']-76.5)<0.2 and abs(ex_base['涨']['avg']-45.8)<0.1, f'极端涨对齐失败 {ex_base}'
    print(f'  极端表对齐通过: 跌{ex_base["跌"]} 涨{ex_base["涨"]}', flush=True)

    print('[5/5] 写出...', flush=True)
    out = {
        'caliber': '113池merged(2015起)/无费逐日复利/卖出原始收盘/premium off/rank卖出换可下单第一/B节奏',
        'engine_note': 'rank_swap_compare.rank_exit_replay(rank_n=3,need=2,swap=qualified,gap=0,run10=15); 现役对齐0差异',
        'align_diff': diff, 'years': years, 'market': market, 'regime_years': by_regime,
        'yearly': yearly, 'byreg': byreg, 'total': total,
        'designated': designated, 'extreme_q2': ext_q2,
        'extreme_summary': {'base': ex_base, 'q2': ex_q2},
        'q2_stats': {'cumulative': q2['cumulative'], 'mdd': q2['mdd'], 'rounds': q2['rounds'],
                     'rankExitCnt': q2['rankExitCnt'], 'swapCnt': q2['swapCnt']},
    }
    dest = os.path.join(DATA, 'usage_q2_stats.json')
    json.dump(out, open(dest, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f'\n=== 分市态中位数(说明卡口径) ===')
    for g in ['牛', '熊', '震荡']:
        print(f'  {g}: 基准{byreg[g]["base"]["median"]:>7}  连续2日{byreg[g]["q2"]["median"]:>7}')
    print(f'=== 全样本累计 ===\n  基准{total["base"]}%  连续2日{total["q2"]}%')
    print(f'=== 指定暴跌段 {z["start"]}~{z["end"]} 指数{z["idx_ret"]}% ===')
    print(f'  连续2日 收益{designated["q2"]["ret"]}% 回撤{designated["q2"]["mdd"]}% 超额{designated["excess"]}pp')
    print(f'=== 极端区间统计(14跌/17涨) ===\n  基准跌{ex_base["跌"]} 涨{ex_base["涨"]}\n  连续2日跌{ex_q2["跌"]} 涨{ex_q2["涨"]}')
    print(f'=== 连续2日隔离统计 ===\n  {out["q2_stats"]}')
    print(f'[done] {dest}', flush=True)
