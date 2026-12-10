# -*- coding: utf-8 -*-
"""交叉实验: V1的买入(A/B/C) x V2的三套卖出系统; 对比V1原卖出(回撤6%/破MA20)"""
import json
from engine_v2 import load_snapshots, load_long_klines
from build_rps import fetch_names
from strategy_v1 import precompute, FILTERS, backtest as v1_backtest
from strategy_v2 import PRESETS, backtest as v2_backtest

s = load_snapshots()
c = json.load(open('data/codes.json', encoding='utf-8'))
n = fetch_names(c)
e = precompute(s, load_long_klines(c))
print(f'数据: {len(s)}交易日 {len(c)}只ETF\n')

print('=' * 104)
print(f'{"方案":<30}{"累计":>8}{"年化":>8}{"MDD":>9}{"夏普":>7}{"轮次":>6}{"换手":>7}{"胜率":>7}')
print('=' * 104)

# V1 原卖出(收盘回撤6%/破MA20), 三种买入模式
print('--- V1 原卖出(回撤6%/破MA20收盘) ---')
for mode in ['A', 'B', 'C']:
    r = v1_backtest(s, e, c, n, FILTERS, mode)
    print(f'{"V1买入"+mode+" + V1原卖出":<30}{r["cum"]:>7}%{r["ann"]:>7}%{r["mdd"]:>8}%{r["sharpe"]:>7}{r["rounds"]:>6}{r.get("turnover", round(r["rounds"]/1.92,1)):>7}{r["win"]:>6}%')

# V1 买入 x V2 卖出三套
for pname in ['保守', '均衡', '趋势']:
    print(f'--- V2卖出[{pname}] + V1买入A/B/C ---')
    for mode in ['A', 'B', 'C']:
        r = v2_backtest(s, e, c, n, FILTERS, PRESETS[pname], mode)
        print(f'{"V1买入"+mode+" + V2"+pname:<30}{r["cum"]:>7}%{r["ann"]:>7}%{r["mdd"]:>8}%{r["sharpe"]:>7}{r["rounds"]:>6}{r.get("turnover", round(r["rounds"]/1.92,1)):>7}{r["win"]:>6}%')
print('=' * 104)

# 明细: 均衡卖出在A模式下的原因分布与当前持仓
r = v2_backtest(s, e, c, n, FILTERS, PRESETS['均衡'], 'A')
print('\n[均衡卖出+A买入] 卖出原因:', r['reasons'])
print('[均衡卖出+A买入] 当前持仓:', [(x['name'], x['code']) for x in r['holding']])
print('[均衡卖出+A买入] 预警次数:', r['warnCount'])
