# -*- coding: utf-8 -*-
"""验证 S2(盘中高峰/5%触发/6%)相对 S1(收盘峰/5%触发/6%)的优势是否稳健。
1) 分段收益：按季度切净值曲线，看S2优势是否集中在个别季度
2) 卖出质量：对每笔因移动止盈卖出的交易，看卖出后N日标的价格变化
   - 卖出后继续跌 = 真躲过；卖出后反弹 = 卖飞
不修改源文件、不覆盖 results/。
"""
import os, sys, copy
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from signal_engine import SignalEngine
from compare_drawdown import check_exits_variant, VariantSignal

BacktestEngine._write_csv = lambda self: None


def run_variant(cfg, peak_mode, dd=0.06, gain=0.05):
    c = copy.deepcopy(cfg)
    bt = BacktestEngine(c)
    bt.se = VariantSignal(c, peak_mode, dd, gain)
    bt.run()
    return bt


def seg_returns(daily_positions):
    """按季度分段收益：用equity在季末/季初的比值。"""
    eq = [(p['date'], p['equity']) for p in daily_positions if p['equity']]
    segs = {}
    for d, v in eq:
        q = f"{d[:4]}Q{(int(d[5:7]) - 1)//3 + 1}"
        segs.setdefault(q, []).append((d, v))
    out = {}
    for q, rows in segs.items():
        out[q] = (rows[0][0], rows[-1][0], rows[0][1], rows[-1][1],
                  (rows[-1][1] / rows[0][1] - 1) * 100)
    return out


def main():
    cfg = load_config()
    s1 = run_variant(cfg, 'close')
    s2 = run_variant(cfg, 'high')

    r1 = seg_returns(s1.daily_positions)
    r2 = seg_returns(s2.daily_positions)

    print('=' * 100)
    print('%-10s %10s %10s %10s %10s' % ('季度', 'S1收益%', 'S2收益%', 'S2-S1', '区间'))
    print('-' * 100)
    wins = 0
    total = 0
    for q in sorted(set(r1) | set(r2)):
        a = r1.get(q, (0, 0, 0, 0, 0))[-1]
        b = r2.get(q, (0, 0, 0, 0, 0))[-1]
        span = r2.get(q, r1.get(q))[0][:7]
        print('%-10s %10.2f %10.2f %10.2f  %s' % (q, a, b, b - a, span))
        if q in r1 and q in r2:
            total += 1
            if b > a:
                wins += 1
    print('-' * 100)
    print('S2占优季度: %d/%d' % (wins, total))

    # 卖出后标的表现：只统计移动止盈(风控7)卖出
    print('\n' + '=' * 100)
    print('移动止盈卖出后的标的表现（卖出执行日close为基准，看N日后close）')
    print('-' * 100)

    from data_manager import DataManager
    dm = DataManager(cfg)

    def analyze_exits(bt, label):
        sells = [t for t in bt.trades
                 if t['action'] == 'SELL_STOCK' and t['result'] == 'OK'
                 and '风控7' in t.get('detail', '')]
        fwd5 = []
        fwd10 = []
        for t in sells:
            code, exd = t['code'], t['exec_date']
            bars = dm.bars.get(code, [])
            if not bars:
                continue
            idx = next((i for i, b in enumerate(bars) if b.get('d') == exd), None)
            if idx is None:
                continue
            base = bars[idx].get('c')
            if not base:
                continue
            for n, acc in ((5, fwd5), (10, fwd10)):
                if idx + n < len(bars):
                    nxt = bars[idx + n].get('c')
                    if nxt:
                        acc.append((nxt / base - 1) * 100)
        n = len(sells)
        avg5 = sum(fwd5) / len(fwd5) if fwd5 else 0
        avg10 = sum(fwd10) / len(fwd10) if fwd10 else 0
        up5 = sum(1 for x in fwd5 if x > 0)
        print('%-6s 移动止盈卖出 %d 笔 | 卖出后5日均涨跌 %+.2f%% (上涨%d/%d) | 10日均涨跌 %+.2f%%' %
              (label, n, avg5, up5, len(fwd5), avg10))
        return n

    analyze_exits(s1, 'S1')
    analyze_exits(s2, 'S2')
    print('=' * 100)


if __name__ == '__main__':
    main()
