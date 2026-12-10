# -*- coding: utf-8 -*-
"""隔离试算：2022-2024 动量轮动（数据源=本地通达信，非现役 kline_long）。

与现役基准的差异（必须在结论中标注）：
1. 数据源 qfq→通达信不复权(仅fix_split场景)；实测 2024 重叠日收盘价零差。
2. 池=当前138只中2022年已存在的112只（幸存者偏差：都是活到2026的ETF）。
3. 高溢价过滤关闭（nav_all.json 从2026-09才有，无法覆盖2022-2024）。
4. 起点2022-01-04，终点2024-12-31，参数除回撤阈值外与现役config一致。

不写现役 results/、不改 config/src/看板。
"""
import os, sys, copy, json
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from data_manager import DataManager
from indicator_engine import IndicatorEngine
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer
from compare_dd_newbase import DdSignal

KL = os.path.join(ROOT, 'results_hist', 'kline_tdx_2022_2024.json')
BacktestEngine._write_csv = lambda self: None


def make_cfg(dd):
    cfg = copy.deepcopy(load_config())
    cfg['data']['source_file'] = KL   # 绝对路径，避免 abs_path 二次解析
    cfg['data']['start_date'] = '2022-01-04'
    cfg['data']['end_date'] = '2024-12-31'
    cfg['premium_filter']['enabled'] = False     # 净值数据不覆盖该区间
    cfg['exit']['trailing_take_profit']['drawdown'] = dd
    return cfg


def run(dd):
    cfg = make_cfg(dd)
    bt = BacktestEngine(cfg)
    se = DdSignal(cfg, bt.dm, dd)
    se.pf = None                                  # 双重保险：关闭溢价过滤
    bt.se = se
    bt.run()
    p = PerformanceAnalyzer(cfg).analyze(bt)
    eq = [x['equity'] for x in bt.daily_positions]
    dates = [x['date'] for x in bt.daily_positions]
    byy = {}
    for d, e in zip(dates, eq):
        byy.setdefault(d[:4], []).append(e)
    yr = {y: (v[-1] / v[0] - 1) * 100 for y, v in byy.items()}
    byq = {}
    for d, e in zip(dates, eq):
        q = f'{d[:4]}Q{(int(d[5:7]) - 1) // 3 + 1}'
        byq.setdefault(q, []).append(e)
    qr = {q: (v[-1] / v[0] - 1) * 100 for q, v in byq.items()}
    return {
        'cum': p['累计收益率'], 'ann': p['年化收益率'], 'mdd': p['最大回撤'],
        'sharpe': p['夏普比率'], 'calmar': p['卡玛比率'], 'trades': p['交易次数'],
        'win': p['胜率'], 'pl': p['盈亏比'],
        'yr': yr, 'badq': sum(1 for v in qr.values() if v < 0),
        'r20': (eq[-1] / eq[-21] - 1) * 100 if len(eq) > 20 else 0,
        'r60': (eq[-1] / eq[-61] - 1) * 100 if len(eq) > 60 else 0,
        'dates': (dates[0], dates[-1]) if dates else ('-', '-'),
        'cash': p.get('现金持仓比例', 0),
    }


def main():
    res = {d: run(d) for d in (0.06, 0.05, 0.045, 0.04)}
    print('=' * 118)
    print('%-8s %9s %9s %9s %8s %8s %7s %8s %8s %9s %9s' %
          ('回撤阈值', '累计%', '年化%', '回撤%', '夏普', '卡玛', '交易', '胜率%', '盈亏比', '近20日%', '近60日%'))
    print('-' * 118)
    for d, r in res.items():
        print('%-8s %9.2f %9.2f %9.2f %8.3f %8.3f %7d %8.1f %8.2f %9.2f %9.2f' %
              (f'{d*100:g}%', r['cum'], r['ann'], r['mdd'], r['sharpe'], r['calmar'],
               r['trades'], r['win'], r['pl'], r['r20'], r['r60']))
    print('\n[分年度收益 %]')
    for d, r in res.items():
        print('  %-6s %s  现金持仓%.1f%%  区间%s~%s' %
              (f'{d*100:g}%', {y: round(v, 2) for y, v in r['yr'].items()},
               r['cash'], r['dates'][0], r['dates'][1]))
    base = res[0.06]
    print('\n[相对6%]')
    for d in (0.05, 0.045, 0.04):
        r = res[d]
        print('  %-6s 累计%+.2f 回撤%+.2f 夏普%+.3f 交易%+d 胜率%+.1f' %
              (f'{d*100:g}%', r['cum'] - base['cum'], r['mdd'] - base['mdd'],
               r['sharpe'] - base['sharpe'], r['trades'] - base['trades'],
               r['win'] - base['win']))
    # 落盘供复核
    out = os.path.join(ROOT, 'results_hist', 'backtest_2022_2024.json')
    json.dump({f'{d*100:g}%': {k: v for k, v in r.items() if k != 'yr'}
               | {'yr': r['yr']} for d, r in res.items()},
              open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print(f'\n[done] {out}')
    print('=' * 118)


if __name__ == '__main__':
    main()
