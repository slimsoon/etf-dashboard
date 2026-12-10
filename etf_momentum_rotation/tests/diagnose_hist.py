# -*- coding: utf-8 -*-
"""诊断 2022-2024 隔离回测异常亏损：等权基准 + 逐笔交易 + 数据跳变检查。纯诊断不落现役文件。"""
import os, sys, json, copy
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from compare_dd_newbase import DdSignal

KL = os.path.join(ROOT, 'results_hist', 'kline_tdx_2022_2024.json')


def make_cfg(dd):
    cfg = copy.deepcopy(load_config())
    cfg['data']['source_file'] = KL
    cfg['data']['start_date'] = '2022-01-04'
    cfg['data']['end_date'] = '2024-12-31'
    cfg['premium_filter']['enabled'] = False
    cfg['exit']['trailing_take_profit']['drawdown'] = dd
    return cfg


def main():
    cfg = make_cfg(0.06)
    bt = BacktestEngine(cfg)
    se = DdSignal(cfg, bt.dm, 0.06)
    se.pf = None
    bt.se = se
    bt.run()
    # 等权基准：池内每日可取收盘的ETF等权收益
    dm = bt.dm
    dates = dm.date_range()
    codes = dm.stock_codes()
    ew = []
    prev = None
    for d in dates:
        px = [dm.bar(c, d)['c'] for c in codes if dm.bar(c, d) and dm.is_listed_enough(c, d)]
        if not px:
            continue
        avg = sum(px) / len(px)
        if prev is not None:
            ew.append((d, avg / prev - 1))
        prev = avg
    cum = 1.0
    for d, r in ew:
        cum *= (1 + r)
    print(f'[等权基准] {dates[0]}~{dates[-1]} 累计 {(cum-1)*100:.2f}%  日均池约{len(codes)}只')
    # 逐笔交易
    buys = {}
    rows = []
    for t in bt.trades:
        if t['action'] == 'BUY_STOCK' and t['result'] == 'OK':
            buys[t['exec_date'] if 'exec_date' in t else t['date']] = t
        elif t['action'] == 'SELL_STOCK' and t['result'] == 'OK':
            b = buys.pop(t['exec_date'] if 'exec_date' in t else t['date'], None)
            rows.append(t)
    print(f'\n[卖出原因分布]')
    cnt = {}
    for t in rows:
        det = t.get('detail', '')
        tag = next((x for x in ['趋势1','趋势2','趋势3','相对4','相对5','风控6','风控7'] if x in det), '其他')
        cnt[tag] = cnt.get(tag, 0) + 1
    print(' ', cnt)
    # 大回撤交易：从trade_records读
    p = os.path.join(ROOT, 'results', 'trade_records.csv')
    # 隔离脚本禁用了写CSV，用bt.trades的detail
    print('\n[最近10笔卖出]')
    for t in rows[-10:]:
        print(' ', {k: t.get(k) for k in ('signal_date','exec_date','code','detail') if k in t})
    # 数据跳变：任意ETF单日涨跌>30%
    bars = json.load(open(KL, encoding='utf-8'))
    jumps = []
    for c, rs in bars.items():
        for i in range(1, len(rs)):
            ch = rs[i]['c'] / rs[i-1]['c'] - 1
            if abs(ch) > 0.3:
                jumps.append((c, rs[i]['d'], round(ch*100, 1)))
    print(f'\n[单日涨跌>30%的异常] {len(jumps)}条, 示例 {jumps[:10]}')


if __name__ == '__main__':
    main()
