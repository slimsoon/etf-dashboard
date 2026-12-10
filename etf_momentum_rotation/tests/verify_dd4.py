# -*- coding: utf-8 -*-
"""深度验证移动止盈4%方案(C)是否稳健，重点看近1月/近1季和分季度。"""
import os, sys, copy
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
    return bt


def main():
    res = {}
    for dd in (0.06, 0.05, 0.045, 0.04, 0.035):
        res[dd] = run(dd)

    print('=' * 100)
    print('%-8s %9s %9s %8s %8s %8s %8s' %
          ('回撤阈值', '累计%', '回撤%', '夏普', '卡玛', '近20日%', '近60日%'))
    print('-' * 100)
    for dd, bt in res.items():
        eq = [x['equity'] for x in bt.daily_positions]
        p = PerformanceAnalyzer(load_config()).analyze(bt)
        r20 = (eq[-1]/eq[-21]-1)*100
        r60 = (eq[-1]/eq[-61]-1)*100
        print('%-8s %9.2f %9.2f %8.3f %8.3f %8.2f %8.2f' %
              (f'{dd*100:g}%', p['累计收益率'], p['最大回撤'],
               p['夏普比率'], p['卡玛比率'], r20, r60))

    print('\n分季度收益 %')
    print('%-9s' % '季度' + ''.join(f'{d*100:>9g}%'.rjust(10) for d in res))
    print('-' * 100)
    qs = set()
    for bt in res.values():
        for x in bt.daily_positions:
            qs.add(f"{x['date'][:4]}Q{(int(x['date'][5:7])-1)//3+1}")
    for q in sorted(qs):
        cells = []
        for dd, bt in res.items():
            v = [x['equity'] for x in bt.daily_positions
                 if f"{x['date'][:4]}Q{(int(x['date'][5:7])-1)//3+1}" == q]
            cells.append((v[-1]/v[0]-1)*100 if len(v) > 1 else 0)
        print('%-9s' % q + ''.join(f'{c:10.2f}' for c in cells))

    print('\n移动止盈卖出后表现（卖出执行日收盘为基准）')
    from data_manager import DataManager
    dm = DataManager(load_config())
    for dd, bt in res.items():
        sells = [t for t in bt.trades if t['action']=='SELL_STOCK'
                 and t['result']=='OK' and '风控7' in t.get('detail','')]
        f5, f10 = [], []
        for t in sells:
            bars = dm.bars.get(t['code'], [])
            i = next((k for k,b in enumerate(bars) if b.get('d')==t['exec_date']), None)
            if i is None or not bars[i].get('c'): continue
            for n,acc in ((5,f5),(10,f10)):
                if i+n<len(bars) and bars[i+n].get('c'):
                    acc.append((bars[i+n]['c']/bars[i]['c']-1)*100)
        print('  回撤%4g%%: 卖%2d笔 后5日%+.2f%%(涨%d/%d) 后10日%+.2f%%' %
              (dd*100, len(sells), sum(f5)/len(f5) if f5 else 0,
               sum(1 for x in f5 if x>0), len(f5), sum(f10)/len(f10) if f10 else 0))
    print('=' * 100)


if __name__ == '__main__':
    main()
