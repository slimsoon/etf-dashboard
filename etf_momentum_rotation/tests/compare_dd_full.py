# -*- coding: utf-8 -*-
"""完整对比移动止盈回撤阈值(6/5/4.5/4/3.5%)：收益/回撤/夏普/卡玛/交易/胜率/负季度/近1月/近1季。
纯隔离实验，不写 results/。"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer
from compare_controls import CtrlSignal

BacktestEngine._write_csv = lambda self: None


def run(dd):
    cfg = load_config()
    bt = BacktestEngine(cfg)
    se = CtrlSignal(cfg, dd=dd)
    se.dm_ref = bt.dm
    bt.se = se
    bt.run()
    p = PerformanceAnalyzer(cfg).analyze(bt)
    eq = [x['equity'] for x in bt.daily_positions]
    byq = {}
    for x in bt.daily_positions:
        q = f"{x['date'][:4]}Q{(int(x['date'][5:7])-1)//3+1}"
        byq.setdefault(q, []).append(x['equity'])
    qr = {q: (v[-1]/v[0]-1)*100 for q, v in byq.items()}
    return {
        'cum': p['累计收益率'], 'mdd': p['最大回撤'], 'sharpe': p['夏普比率'],
        'calmar': p['卡玛比率'], 'trades': p['交易次数'], 'win': p['胜率'],
        'badq': sum(1 for v in qr.values() if v < 0),
        'r20': (eq[-1]/eq[-21]-1)*100, 'r60': (eq[-1]/eq[-61]-1)*100,
        'q': qr,
    }


def main():
    levels = (0.06, 0.05, 0.045, 0.04, 0.035)
    res = {d: run(d) for d in levels}
    print('=' * 112)
    print('%-8s %9s %9s %8s %8s %7s %8s %8s %9s %9s' %
          ('回撤阈值', '累计%', '回撤%', '夏普', '卡玛', '交易', '胜率%', '负季度', '近20日%', '近60日%'))
    print('-' * 112)
    for d, r in res.items():
        print('%-8s %9.2f %9.2f %8.3f %8.3f %7d %8.1f %8d %9.2f %9.2f' %
              (f'{d*100:g}%', r['cum'], r['mdd'], r['sharpe'], r['calmar'],
               r['trades'], r['win'], r['badq'], r['r20'], r['r60']))
    print('\n分季度收益 %')
    print('%-9s' % '季度' + ''.join(f'{d*100:>7g}%'.rjust(10) for d in levels))
    print('-' * 112)
    qs = sorted({q for r in res.values() for q in r['q']})
    for q in qs:
        print('%-9s' % q + ''.join(f"{res[d]['q'].get(q,0):10.2f}" for d in levels))
    print('\n[相对现状6%]')
    base = res[0.06]
    for d in levels[1:]:
        r = res[d]
        print('%-6s 累计%+.2f 夏普%+.3f 负季度%+d 近20日%+.2f 近60日%+.2f' %
              (f'{d*100:g}%', r['cum']-base['cum'], r['sharpe']-base['sharpe'],
               r['badq']-base['badq'], r['r20']-base['r20'], r['r60']-base['r60']))
    print('=' * 112)


if __name__ == '__main__':
    main()
