# -*- coding: utf-8 -*-
"""V1 归因实验: 拆解 多持仓/选股条件/交易成本 各自贡献
统一用 strategy_v1 的框架与万2成本, 保证口径一致。"""
import json, sys
sys.path.insert(0, '.')
from strategy_v1 import precompute, backtest, FILTERS, WEIGHTS
from engine_v2 import load_snapshots, load_long_klines, is_t0
from build_rps import fetch_names
from collections import Counter

snaps = load_snapshots()
codes = json.load(open('data/codes.json', encoding='utf-8'))
names = fetch_names(codes)
enriched = precompute(snaps, load_long_klines(codes))


def legacy_pick(enriched, i, codes, names, params, mode='A'):
    """原版规则: RPS20>95 & RPS60>80 & 连前5>=3, 无成交额/涨幅/均线过滤"""
    e = enriched[i]
    snap = e['snap']
    # top5 历史
    from engine_v2 import load_snapshots as ls
    top5 = []
    for j in range(i + 1):
        order = sorted(snaps[j]['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)[:5]
        top5.append(set(c for c, _ in order))
    out = []
    for c in codes:
        rv = snap['rps'].get(c, {})
        if rv.get('20', 0) <= 95 or rv.get('60', 0) <= 80:
            continue
        st = 0
        for j in range(i, -1, -1):
            if c in top5[j]:
                st += 1
            else:
                break
        if st < 3:
            continue
        score = rv.get('20', 0) + rv.get('60', 0) + rv.get('5', 0)
        out.append({'code': c, 'name': names.get(c, c),
                    'theme': 'legacy', 'score': score,
                    'r20': rv.get('20', 0), 'r5': rv.get('5', 0),
                    'r10': rv.get('10', 0), 'r50': rv.get('50', 0),
                    'ret5': 0, 'mode': mode})
    out.sort(key=lambda x: -x['score'])
    return out[:1]


#  monkey-patch pick_candidates 来跑原版规则
import strategy_v1 as sv
orig_pick = sv.pick_candidates
sv.pick_candidates = legacy_pick

p = dict(FILTERS)
p['perTheme'] = 99  # 关闭主题去重
legacy = sv.backtest(snaps, enriched, codes, names, p, 'A', max_hold=1)
sv.pick_candidates = orig_pick

v1a = sv.backtest(snaps, enriched, codes, names, FILTERS, 'A', max_hold=2)
v1c = sv.backtest(snaps, enriched, codes, names, FILTERS, 'C', max_hold=2)

print(f'{"方案":<34}{"累计":>8}{"年化":>8}{"MDD":>9}{"夏普":>7}{"胜率":>7}{"轮次":>6}')
print('-' * 80)
for label, r in [
    ('原版规则(单持仓,无筛选,含成本)', legacy),
    ('V1-A(五条件+过滤,2只,含成本)', v1a),
    ('V1-C(A+回踩入场,2只,含成本)', v1c),
]:
    print(f'{label:<34}{r["cum"]:>7}%{r["ann"]:>7}%{r["mdd"]:>8}%{r["sharpe"]:>7}{r["win"]:>6}%{r["rounds"]:>6}')

print()
print('=== 原版引擎口径(无成本, 来自 replay_cache) ===')
for f, lab in [('data/replay_cache.json', '原版'), ('data/replay_gap_cache.json', '高开过滤')]:
    r = json.load(open(f, encoding='utf-8'))
    print(f'  {lab}: {r["cumulative"]}% MDD{r["maxDrawdown"]}% {r["rounds"]}轮')

print()
print('=== 交易成本影响估算 ===')
print(f'  万2双边, V1-A {v1a["rounds"]}轮(按持仓笔), 每轮成本约0.04%')
print(f'  若免成本, V1-A 累计约 {v1a["cum"] + v1a["rounds"]*0.04:.1f}% (粗略)')
