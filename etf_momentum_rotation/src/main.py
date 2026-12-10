# -*- coding: utf-8 -*-
"""主入口：固定V1.1参数，执行 回测→绩效→报告。不做参数优化。"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_config
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer
from report_generator import ReportGenerator


def main():
    cfg = load_config()
    assert cfg['version'] == 'V1.1', '版本必须为V1.1'
    assert cfg['frozen'], '策略规则已冻结'
    print('=== ETF中短期动量轮动 V1.1 基础回测（固定参数，无优化）===')
    bt = BacktestEngine(cfg).run()
    print(f'[backtest] 排名{len(bt.daily_ranking)}条 交易{len(bt.trades)}笔 失败{len(bt.pos.exec_failures)}')
    perf = PerformanceAnalyzer(cfg).analyze(bt)
    print('[performance] 累计%.2f%% 年化%.2f%% 回撤%.2f%% 夏普%.3f'
          % (perf['累计收益率'], perf['年化收益率'], perf['最大回撤'], perf['夏普比率']))
    res = ReportGenerator(cfg).generate(bt, perf)
    print('[done] 报告输出:', res)
    print('[warning] 起点2025-01，有限历史+幸存者偏差，不代表长期表现')
    return bt, perf


if __name__ == '__main__':
    main()
