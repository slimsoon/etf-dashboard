# -*- coding: utf-8 -*-
"""在已落地高溢价过滤的当前基准上，隔离试算移动止盈回撤 6/5/4.5/4/3.5%。

关键点：SignalEngine 只有在构造时传入 dm 才会创建 PremiumFilter。
旧脚本 CtrlSignal 只传 cfg，pf=None，跑的是未过滤的旧基准(209.53%)，不可用。
本脚本把 dm 正确传入，其余开仓/平仓/成本/过滤条件与现役代码完全一致，只替换回撤阈值。
不写 results/、不改 config 与 src。
"""
import os, sys, copy
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer
from signal_engine import SignalEngine
from compare_drawdown import check_exits_variant

BacktestEngine._write_csv = lambda self: None


class DdSignal(SignalEngine):
    """现役 SignalEngine + 参数化回撤阈值，其余逻辑（含高溢价过滤）完全继承。"""
    def __init__(self, cfg, dm, dd):
        super().__init__(cfg, dm)              # 传 dm → PremiumFilter 生效
        self.peak_mode = 'close'               # 基准口径：最高收盘价峰
        self.dd = dd                           # 唯一变量
        self.trigger_gain = cfg['exit']['trailing_take_profit']['trigger_gain']

    def check_exits(self, code, date, dm, ie, position, rank_map):
        return check_exits_variant(self, code, date, dm, ie, position, rank_map)


def run(base_cfg, dd):
    cfg = copy.deepcopy(base_cfg)
    bt = BacktestEngine(cfg)
    se = DdSignal(cfg, bt.dm, dd)
    bt.se = se
    bt.run()
    p = PerformanceAnalyzer(cfg).analyze(bt)
    eq = [x['equity'] for x in bt.daily_positions]
    byq = {}
    for x in bt.daily_positions:
        q = f"{x['date'][:4]}Q{(int(x['date'][5:7]) - 1) // 3 + 1}"
        byq.setdefault(q, []).append(x['equity'])
    qr = {q: (v[-1] / v[0] - 1) * 100 for q, v in byq.items()}
    reasons = {}
    for t in bt.trades:
        if t['action'] == 'SELL_STOCK' and t['result'] == 'OK':
            d = t.get('detail', '')
            for tag in ['趋势1', '趋势2', '趋势3', '相对4', '相对5', '风控6', '风控7']:
                if tag in d:
                    reasons[tag] = reasons.get(tag, 0) + 1
                    break
    return {
        'cum': p['累计收益率'], 'mdd': p['最大回撤'], 'sharpe': p['夏普比率'],
        'calmar': p['卡玛比率'], 'trades': p['交易次数'], 'win': p['胜率'],
        'badq': sum(1 for v in qr.values() if v < 0),
        'r20': (eq[-1] / eq[-21] - 1) * 100, 'r60': (eq[-1] / eq[-61] - 1) * 100,
        'q': qr, 'blocked': len(se.pf.blocked) if se.pf else 0,
        'reasons': reasons,
    }


def main():
    levels = (0.06, 0.05, 0.045, 0.04, 0.035)
    cfg = load_config()
    res = {d: run(cfg, d) for d in levels}
    print('=' * 122)
    print('%-8s %9s %9s %8s %8s %7s %8s %8s %9s %9s %7s' %
          ('回撤阈值', '累计%', '回撤%', '夏普', '卡玛', '交易', '胜率%', '负季度', '近20日%', '近60日%', '溢价拦截'))
    print('-' * 122)
    for d, r in res.items():
        print('%-8s %9.2f %9.2f %8.3f %8.3f %7d %8.1f %8d %9.2f %9.2f %7d' %
              (f'{d * 100:g}%', r['cum'], r['mdd'], r['sharpe'], r['calmar'],
               r['trades'], r['win'], r['badq'], r['r20'], r['r60'], r['blocked']))
    print('\n分季度收益 %')
    print('%-9s' % '季度' + ''.join(f'{d * 100:>7g}%'.rjust(10) for d in levels))
    print('-' * 122)
    qs = sorted({q for r in res.values() for q in r['q']})
    for q in qs:
        print('%-9s' % q + ''.join(f"{res[d]['q'].get(q, 0):10.2f}" for d in levels))
    base = res[0.06]
    print('\n[相对当前基准6%（含溢价过滤）]')
    for d in levels[1:]:
        r = res[d]
        print('%-6s 累计%+.2f 回撤%+.2f 夏普%+.3f 卡玛%+.3f 交易%+d 胜率%+.1f 负季度%+d 近20日%+.2f 近60日%+.2f' %
              (f'{d * 100:g}%', r['cum'] - base['cum'], r['mdd'] - base['mdd'],
               r['sharpe'] - base['sharpe'], r['calmar'] - base['calmar'],
               r['trades'] - base['trades'], r['win'] - base['win'],
               r['badq'] - base['badq'], r['r20'] - base['r20'], r['r60'] - base['r60']))
    print('\n[卖出原因分布]')
    for d, r in res.items():
        print('  %-6s %s' % (f'{d * 100:g}%', r['reasons']))
    print('=' * 122)


if __name__ == '__main__':
    main()
