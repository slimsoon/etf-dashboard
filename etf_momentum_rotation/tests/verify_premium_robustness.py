# -*- coding: utf-8 -*-
"""稳健性检验：高溢价过滤的改善是否只是单一路径/参数组合的偶然结果。
维度：不同回测起点（绕开159529事件）、不同移动止盈回撤、不同净值日期口径。
纯隔离，不改基准配置与产物。
"""
import copy
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_config                     # noqa: E402
from backtest_engine import BacktestEngine         # noqa: E402
from performance_analyzer import PerformanceAnalyzer  # noqa: E402
from compare_premium import PremiumSignal          # noqa: E402

BacktestEngine._write_csv = lambda self: None


def run(thr, start=None, dd=None, gap=0, nav_date='same'):
    cfg = load_config()
    if start:
        cfg['data']['start_date'] = start
    if dd is not None:
        cfg['exit']['trailing_take_profit']['drawdown'] = dd
    bt = BacktestEngine(cfg, gap_limit=gap)
    bt.se = PremiumSignal(cfg, thr=thr, nav_date=nav_date)
    bt.run()
    p = PerformanceAnalyzer(cfg).analyze(bt)
    return (p['累计收益率'], p['最大回撤'], p['夏普比率'], p['交易次数'],
            len(bt.se.blocked))


cases = [
    ('全样本 起点2025-01', None, None, 3),
    ('全样本 起点2025-01', None, None, 5),
    ('起点2025-04(事件后)', '2025-04-01', None, 3),
    ('起点2025-04(事件后)', '2025-04-01', None, 5),
    ('起点2025-07', '2025-07-01', None, 3),
    ('起点2025-07', '2025-07-01', None, 5),
    ('回撤5%', None, 0.05, 3),
    ('回撤5%', None, 0.05, 5),
    ('回撤7%', None, 0.07, 3),
    ('回撤7%', None, 0.07, 5),
    ('净值lag1', None, None, 3),
    ('净值lag1', None, None, 5),
]
print('=' * 104)
print('%-22s %6s %12s %12s %10s %8s %8s' %
      ('场景', '溢价阈值', '累计%', '回撤%', '夏普', '交易', '拦截'))
print('-' * 104)
for label, start, dd, thr in cases:
    nd = 'lag1' if label == '净值lag1' else 'same'
    b = run(None, start, dd, nav_date=nd)
    f = run(thr, start, dd, nav_date=nd)
    print('%-22s %6s %12.2f %12.2f %10.3f %8d %8d' %
          (label + ' 基准', '-', b[0], b[1], b[2], b[3], 0))
    print('%-22s %6s %12.2f %12.2f %10.3f %8d %8d  Δ%+.2f' %
          (label, f'>{thr}%', f[0], f[1], f[2], f[3], f[4], f[0] - b[0]))
    print('-' * 104)
