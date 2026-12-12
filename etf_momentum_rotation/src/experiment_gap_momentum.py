# -*- coding: utf-8 -*-
"""动量轮动 V1.1 高开>1%不买 对照实验。
输出到独立目录 results_gap1，不覆盖基准 results。"""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_config, abs_path
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer
from report_generator import ReportGenerator

GAP = 1.0
RUN10_LIMIT = 15.0  # 2026-12-12 拍板：高开版叠加前10日涨幅>15%拦截；基准版不启用
cfg = load_config()
bt = BacktestEngine(cfg, gap_limit=GAP, out_subdir='results_gap1',
                    run10_limit=RUN10_LIMIT).run()
perf = PerformanceAnalyzer(cfg).analyze(bt)
ReportGenerator(cfg).generate(bt, perf, out_subdir='results_gap1')

buys = [t for t in bt.trades if t['action'] == 'BUY_STOCK' and t['result'] == 'OK']
sells = [t for t in bt.trades if t['action'] == 'SELL_STOCK' and t['result'] == 'OK']

summary = {
    'gap_limit': GAP,
    'run10_limit': RUN10_LIMIT,
    'run10_blocked_count': len(bt.se.run10_blocked),
    'run10_blocked': bt.se.run10_blocked,
    'skipped_count': len(bt.skipped_gaps),
    'skipped': bt.skipped_gaps,
    'buys': len(buys),
    'sells': len(sells),
    'performance': {k: perf.get(k) for k in [
        '累计收益率', '年化收益率', '最大回撤', '夏普比率', 'Calmar比率',
        '胜率', '盈亏比', '交易次数', '现金持仓比例'] if k in perf},
}
out = os.path.join(abs_path('results_gap1'), 'gap1_summary.json')
json.dump(summary, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
print(f'[gap1] 规避高开 {len(bt.skipped_gaps)} 次 | run10>15%拦截 {len(bt.se.run10_blocked)} 次 | BUY_STOCK {len(buys)} 笔')
for k, v in summary['performance'].items():
    print(f'  {k}: {v}')
print('[done]', out)
