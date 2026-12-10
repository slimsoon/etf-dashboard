# -*- coding: utf-8 -*-
"""隔离实验：固定止损 stop_loss 从 -8% 改 -6% 的对比。
固定其他参数（S1已落地：移动止盈 drawdown=6%, 收盘峰, 触发门槛5%），
只扫 stop_loss 档位。不修改源文件、不覆盖 results/。

新增检验：
1) 分季度收益：新止损档优势是否全域稳健
2) 止损质量：风控6卖出后N日标的表现（继续跌=真止损, 反弹=被洗出）
"""
import os, sys, copy
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer
from data_manager import DataManager
from compare_drawdown import VariantSignal

BacktestEngine._write_csv = lambda self: None


def run(cfg, stop_loss):
    c = copy.deepcopy(cfg)
    c['exit']['stop_loss'] = stop_loss
    bt = BacktestEngine(c)
    bt.se = VariantSignal(c, 'close', 0.06, 0.05)  # 固定S1口径:收盘峰/5%触发/回撤6%
    bt.run()
    perf = PerformanceAnalyzer(c).analyze(bt)
    # 止损次数
    sl_sells = [t for t in bt.trades
                if t['action'] == 'SELL_STOCK' and t['result'] == 'OK'
                and '风控6' in t.get('detail', '')]
    return bt, perf, sl_sells


def seg_returns(daily_positions):
    eq = [(p['date'], p['equity']) for p in daily_positions if p['equity']]
    segs = {}
    for d, v in eq:
        q = f"{d[:4]}Q{(int(d[5:7]) - 1)//3 + 1}"
        segs.setdefault(q, []).append(v)
    return {q: (rows[-1] / rows[0] - 1) * 100 for q, rows in segs.items()}


def sell_quality(dm, sells):
    fwd5, fwd10 = [], []
    for t in sells:
        code, exd = t['code'], t['exec_date']
        bars = dm.bars.get(code, [])
        idx = next((i for i, b in enumerate(bars) if b.get('d') == exd), None)
        if idx is None or not bars[idx].get('c'):
            continue
        base = bars[idx]['c']
        for n, acc in ((5, fwd5), (10, fwd10)):
            if idx + n < len(bars) and bars[idx + n].get('c'):
                acc.append((bars[idx + n]['c'] / base - 1) * 100)
    avg5 = sum(fwd5) / len(fwd5) if fwd5 else 0
    avg10 = sum(fwd10) / len(fwd10) if fwd10 else 0
    up5 = sum(1 for x in fwd5 if x > 0)
    return avg5, avg10, up5, len(fwd5)


def main():
    cfg = load_config()
    dm = DataManager(cfg)
    levels = [-0.08, -0.07, -0.06, -0.05]

    print('=' * 108)
    print('%-14s %9s %9s %8s %7s %7s %8s' %
          ('固定止损', '累计%', '回撤%', '夏普', '交易', '胜率%', '止损次数'))
    print('-' * 108)
    res = {}
    for sl in levels:
        bt, perf, sells = run(cfg, sl)
        res[sl] = (bt, perf, sells)
        print('%-14s %9.2f %9.2f %8.3f %7d %7.1f %8d' %
              (f'{sl*100:.0f}%', perf['累计收益率'], perf['最大回撤'],
               perf['夏普比率'], perf['交易次数'], perf['胜率'], len(sells)))
    print('=' * 108)

    base = res[-0.08][1]
    print('\n[相对当前基准 -8%]')
    for sl in levels[1:]:
        p = res[sl][1]
        print('  止损%+.0f%%: 累计%+.2f 回撤%+.2f 夏普%+.3f 交易%+d' %
              (sl * 100, p['累计收益率'] - base['累计收益率'],
               p['最大回撤'] - base['最大回撤'],
               p['夏普比率'] - base['夏普比率'],
               p['交易次数'] - base['交易次数']))

    print('\n[分季度收益 %]')
    segs = {sl: seg_returns(res[sl][0].daily_positions) for sl in levels}
    qs = sorted(set().union(*[set(s) for s in segs.values()]))
    hdr = '季度'.ljust(9) + ''.join(f'{sl*100:.0f}%'.rjust(10) for sl in levels)
    print(hdr)
    print('-' * len(hdr))
    for q in qs:
        row = q.ljust(9) + ''.join(f'{segs[sl].get(q,0):10.2f}' for sl in levels)
        print(row)

    print('\n[止损卖出后标的表现：卖后5日/10日均价涨跌, 上涨笔数]')
    for sl in levels:
        a5, a10, up, n = sell_quality(dm, res[sl][2])
        print('  止损%+.0f%%: 卖%2d笔 | 5日%+.2f%%(涨%d/%d) | 10日%+.2f%%' %
              (sl * 100, len(res[sl][2]), a5, up, n, a10))
    print('=' * 108)


if __name__ == '__main__':
    main()
