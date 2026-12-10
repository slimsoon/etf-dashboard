# -*- coding: utf-8 -*-
"""逐笔列出2022-2024交易，定位亏损结构。"""
import os, sys, copy, re
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from compare_dd_newbase import DdSignal

cfg = copy.deepcopy(load_config())
cfg['data']['source_file'] = os.path.join(ROOT, 'results_hist', 'kline_tdx_2022_2024.json')
cfg['data']['start_date'] = '2022-01-04'
cfg['data']['end_date'] = '2024-12-31'
cfg['premium_filter']['enabled'] = False
bt = BacktestEngine(cfg)
se = DdSignal(cfg, bt.dm, 0.06)
se.pf = None
bt.se = se
bt.run()

buys = {}
rows = []
for t in bt.trades:
    if t['action'] == 'BUY_STOCK' and t['result'] == 'OK':
        buys[t['code']] = t
    elif t['action'] == 'SELL_STOCK' and t['result'] == 'OK':
        b = buys.pop(t['code'], None)
        m = re.search(r'ret=([+-]?[\d.]+)%', t.get('detail', ''))
        ret = float(m.group(1)) if m else None
        rows.append((t['signal_date'], t['code'], ret, t.get('detail', '')))

rows.sort(key=lambda x: (x[2] if x[2] is not None else 0))
print(f'[交易统计] {len(rows)}笔, 平均收益{sum(r[2] or 0 for r in rows)/len(rows):.2f}%')
print('\n[亏损最大10笔]')
for r in rows[:10]:
    print(' ', r[0], r[1], f'{r[2]:.2f}%' if r[2] is not None else 'NA', '|', r[3][:70])
print('\n[盈利最大10笔]')
for r in rows[-10:]:
    print(' ', r[0], r[1], f'{r[2]:.2f}%' if r[2] is not None else 'NA', '|', r[3][:70])
# 复利效应
comp = 1.0
for r in rows:
    if r[2] is not None:
        comp *= (1 + r[2] / 100)
print(f'\n[逐笔复利] {(comp-1)*100:.2f}%（应与回测累计接近）')
