# -*- coding: utf-8 -*-
"""4.5%/4% 回撤阈值的稳健性复核（当前基准含高溢价过滤）。
1) 相邻阈值平台：3.5~5.0% 每 0.25% 一档，看是否尖峰；
2) 换起点：2025-01 / 2025-04 / 2025-07 / 2026-01 起，看改善是否稳定；
3) 最近窗口收益：近20/60/120日。
纯隔离，不改 config/src，不写 results/。
"""
import os, sys, copy
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer
from compare_dd_newbase import DdSignal

BacktestEngine._write_csv = lambda self: None


def run(cfg, dd, start=None):
    c = copy.deepcopy(cfg)
    if start:
        c['data']['start_date'] = start
    bt = BacktestEngine(c)
    se = DdSignal(c, bt.dm, dd)
    bt.se = se
    bt.run()
    p = PerformanceAnalyzer(c).analyze(bt)
    eq = [x['equity'] for x in bt.daily_positions]
    def window(n):
        return (eq[-1] / eq[-n - 1] - 1) * 100 if len(eq) > n else 0.0
    return {
        'cum': p['累计收益率'], 'mdd': p['最大回撤'], 'sharpe': p['夏普比率'],
        'trades': p['交易次数'], 'win': p['胜率'],
        'r20': window(20), 'r60': window(60), 'r120': window(120),
    }


def main():
    cfg = load_config()
    print('=' * 108)
    print('[1] 相邻阈值平台（起点 2025-01-02）')
    print('%-8s %9s %9s %8s %7s %8s %9s %9s' %
          ('回撤阈值', '累计%', '回撤%', '夏普', '交易', '胜率%', '近20日%', '近60日%'))
    print('-' * 108)
    for dd in (0.035, 0.0375, 0.04, 0.0425, 0.045, 0.0475, 0.05, 0.055, 0.06):
        r = run(cfg, dd)
        print('%-8s %9.2f %9.2f %8.3f %7d %8.1f %9.2f %9.2f' %
              (f'{dd * 100:g}%', r['cum'], r['mdd'], r['sharpe'],
               r['trades'], r['win'], r['r20'], r['r60']))

    print('\n[2] 换起点：各档累计% / 回撤% / 相对6%的pt')
    print('%-12s %-22s %-22s %-22s %-22s' %
          ('起点', '6%基准', '4.5%', '4%', '3.5%'))
    print('-' * 108)
    for start in ('2025-01-02', '2025-04-01', '2025-07-01', '2026-01-01'):
        row = []
        base = None
        for dd in (0.06, 0.045, 0.04, 0.035):
            r = run(cfg, dd, start)
            if base is None:
                base = r
            row.append(f"{r['cum']:.1f}/{r['mdd']:.1f} ({r['cum'] - base['cum']:+.1f})")
        print('%-12s %-22s %-22s %-22s %-22s' % (start, *row))

    print('\n[3] 最近窗口（全起点 2025-01-02）')
    print('%-8s %9s %9s %9s' % ('回撤阈值', '近20日%', '近60日%', '近120日%'))
    print('-' * 108)
    for dd in (0.06, 0.045, 0.04, 0.035):
        r = run(cfg, dd)
        print('%-8s %9.2f %9.2f %9.2f' %
              (f'{dd * 100:g}%', r['r20'], r['r60'], r['r120']))
    print('=' * 108)


if __name__ == '__main__':
    main()
