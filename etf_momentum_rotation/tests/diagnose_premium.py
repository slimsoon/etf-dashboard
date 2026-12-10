# -*- coding: utf-8 -*-
"""诊断：高溢价过滤的收益改善来自哪些交易。纯隔离，不改基准。"""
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


def trades_of(thr, gap=0, nav_date='same'):
    cfg = load_config()
    bt = BacktestEngine(cfg, gap_limit=gap)
    bt.se = PremiumSignal(cfg, thr=thr, nav_date=nav_date)
    bt.run()
    out = []
    pending = None
    for t in bt.trades:
        if t['action'] == 'BUY_STOCK' and t['result'] == 'OK':
            pending = {'buy_date': t['exec_date'], 'sig_date': t['signal_date'],
                       'code': t['code'], 'sell_date': '', 'ret': None, 'why': ''}
        elif t['action'] == 'SELL_STOCK' and t['result'] == 'OK' and pending:
            d = t['detail']
            pending['sell_date'] = t['exec_date']
            try:
                pending['ret'] = float(d.split('ret=')[1].rstrip('%'))
            except (IndexError, ValueError):
                pass
            pending['why'] = d.split('why=')[1].split(' hold=')[0] if 'why=' in d else ''
            out.append(pending)
            pending = None
    # 未卖出的末笔
    if pending:
        out.append(pending)
    return out, bt.se.blocked


base, _ = trades_of(None)
filt, blocked = trades_of(3)
print(f'基准交易 {len(base)} 笔，过滤后 {len(filt)} 笔，拦截事件 {len(blocked)} 次')
print('\n[被拦截的候选（3%阈值，same净值）]')
for b in blocked:
    print(f"  信号{b['date']} {b['code']} 溢价{b['premium']:.1f}%")

base_keys = {(x['buy_date'], x['code']) for x in base}
filt_keys = {(x['buy_date'], x['code']) for x in filt}
removed = [x for x in base if (x['buy_date'], x['code']) not in filt_keys]
added = [x for x in filt if (x['buy_date'], x['code']) not in base_keys]

print('\n[基准中被过滤剔除的交易]')
for x in removed:
    print(f"  买{x['buy_date']} {x['code']} 卖{x['sell_date']} 收益{x['ret']}% 原因{x['why'][:40]}")
print(f'  合计 {len(removed)} 笔，收益合计 '
      f'{sum(x["ret"] or 0 for x in removed):+.2f}%')

print('\n[过滤后新增的替代交易]')
for x in added:
    print(f"  买{x['buy_date']} {x['code']} 卖{x['sell_date']} 收益{x['ret']}% 原因{x['why'][:40]}")
print(f'  合计 {len(added)} 笔，收益合计 '
      f'{sum(x["ret"] or 0 for x in added):+.2f}%')

print('\n[仅剔除159529的极端情形诊断]')
c = load_config()
from compare_premium import PremiumSignal as PS  # noqa: E402


class Only159529(PS):
    def find_entry(self, rank_map, ie, date):
        ordered = sorted(rank_map.items(),
                         key=lambda kv: (-kv[1]['score'], -kv[1]['m1'], kv[0]))
        for code, ind in ordered:
            if not ie.passes_absolute(ind, code, date):
                continue
            if code == '159529':
                self.blocked.append({'date': date, 'code': code, 'premium': -1})
                continue
            return code, ind
        return None, None


bt = BacktestEngine(c)
bt.se = Only159529(c)
bt.run()
p = PerformanceAnalyzer(c).analyze(bt)
print(f"  仅剔除159529: 累计{p['累计收益率']:.2f}% 回撤{p['最大回撤']:.2f}% "
      f"夏普{p['夏普比率']:.3f} 交易{p['交易次数']} 拦截{len(bt.se.blocked)}次")
