# -*- coding: utf-8 -*-
"""重生成盘中4时点实验产物（现金模式，无511880防御腿）。
仅刷新 results/ 下的 intraday_* 归档文件；不参与一键更新链，看板不消费。"""
import os, time
from common import load_config, abs_path
from intraday_engine import IntradayBacktest, run_all, TIMES, TIME_LABEL
from performance_analyzer import PerformanceAnalyzer

cfg = load_config()
res = abs_path('results')
os.makedirs(res, exist_ok=True)
t0 = time.time()
out = run_all(cfg)
perf = {}
lines = []
for tp in TIMES:
    bt = out[tp]
    p = PerformanceAnalyzer(cfg).analyze(bt)
    perf[tp] = p
    # positions csv
    fn = os.path.join(res, f'intraday_positions_{tp}.csv')
    rows = bt.daily_positions
    if rows:
        import csv
        with open(fn, 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
    first = rows[0]['date'] if rows else '-'
    lines.append((tp, p, bt, first))

# 文本报告
L = []
L.append('=' * 74)
L.append('盘中多时点买卖回测对比（信号=成交同一时点，无未来函数）')
L.append('数据: 通达信本地5分钟线 | 2025-02-05~2026-12-09 | 100万 | V1.1固定参数 | 空仓持币(无511880)')
L.append('=' * 74)
L.append(f"{'时点':<22}{'累计%':>10}{'年化%':>10}{'回撤%':>10}{'夏普':>9}{'卡玛':>9}{'胜率%':>9}{'盈亏比':>9}{'交易':>7}")
L.append('-' * 74)
for tp, p, bt, first in lines:
    L.append(f"{TIME_LABEL[tp]:<20}{p['累计收益率']:>10.2f}{p['年化收益率']:>10.2f}"
             f"{p['最大回撤']:>10.2f}{p['夏普比率']:>9.3f}{p['卡玛比率']:>9.3f}"
             f"{p['胜率']:>9.2f}{p['盈亏比']:>9.3f}{p['交易次数']:>7}")
L.append('=' * 74)
best_sh = max(lines, key=lambda x: x[1]['夏普比率'])
best_ret = max(lines, key=lambda x: x[1]['累计收益率'])
best_cal = max(lines, key=lambda x: x[1]['卡玛比率'])
L.append(f"夏普最优: {TIME_LABEL[best_sh[0]]}")
L.append(f"收益最优: {TIME_LABEL[best_ret[0]]}")
L.append(f"卡玛最优(收益/回撤): {TIME_LABEL[best_cal[0]]}")
open(os.path.join(res, 'intraday_report.txt'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')

# 口径/结果/结论 markdown
M = []
M.append('# 盘中多时点买卖回测对比报告\n')
M.append('## 口径说明')
M.append('- **信号=成交同一时点**：在 11:30/14:30/14:50/15:00 各用当时截面算五指标评分、选第一并当场成交，无未来函数。')
M.append('- 与基准（收盘信号→次日开盘成交）是两套逻辑，不可直接与基准比较；4 个时点之间同口径对比公平。')
M.append('- 数据：通达信本地 5 分钟线（2025-02-05~2026-12-09）；分钟原始价已逐日对齐到 kline_long 前复权口径。')
M.append('- 资金 100 万，V1.1 固定参数（开仓≥75、绝对动量5条、止损-8%、移动止盈5%/6%、单ETF满仓、**空仓持币不再买卖511880**、滑点0.05%、佣金万2.5）。')
M.append('- 首次开仓 2026-01-19（此前为满足MA60历史窗口+数据vetting期）。\n')
M.append('## 结果对比\n')
M.append('| 时点 | 累计收益 | 年化 | 最大回撤 | 夏普 | 卡玛 | 胜率 | 盈亏比 | 交易次数 |')
M.append('|---|---:|---:|---:|---:|---:|---:|---:|---:|')
for tp, p, bt, first in lines:
    M.append(f"| {TIME_LABEL[tp]} | {p['累计收益率']:+.2f}% | {p['年化收益率']:+.2f}% | {p['最大回撤']:.2f}% | "
             f"{p['夏普比率']:.3f} | {p['卡玛比率']:.3f} | {p['胜率']:.2f}% | {p['盈亏比']:.3f} | {p['交易次数']} |")
M.append('\n## 结论')
M.append(f"- 现金模式下夏普最优：{TIME_LABEL[best_sh[0]]}；收益最优：{TIME_LABEL[best_ret[0]]}；卡玛最优：{TIME_LABEL[best_cal[0]]}。")
M.append('- 本实验为已弃用的盘中线口径存档，仅供历史对照；15:00 收盘卖出后无法同刻换仓，实盘不可执行，不纳入主策略。\n')
M.append('## 局限')
M.append('- 样本区间仅 2025-02 至今且首笔交易 2026-01，有效交易样本有限，统计显著性有限。')
M.append('- 无做空、无 T+0；结论限于 V1.1 这套参数与标的池。')
M.append(f"\n生成时间：{time.strftime('%Y-%m-%d %H:%M')}")
open(os.path.join(res, 'intraday_timesummary.md'), 'w', encoding='utf-8').write('\n'.join(M) + '\n')

# 运行日志
G = []
for tp, p, bt, first in lines:
    G.append(f"  [{TIME_LABEL[tp]}] 回测中...")
    G.append(f"    权益 {bt.daily_positions[-1]['equity'] if bt.daily_positions else '?'}"
             f" | 交易 {len(bt.trades)} 笔")
G.append(f"\n全部完成 耗时 {time.time()-t0:.1f}s\n")
G.append('=== 4时点对比 ===')
G.append(f"{'时点':<26}{'末权益':>10}{'累计%':>9}{'交易':>7}{'首笔':>13}")
for tp, p, bt, first in lines:
    eq = bt.daily_positions[-1]['equity'] if bt.daily_positions else 0
    G.append(f"{TIME_LABEL[tp]:<24}{eq:>10.0f}{p['累计收益率']:>9.1f}{p['交易次数']:>7}{first:>13}")
open(os.path.join(res, 'intraday_run.log'), 'w', encoding='utf-8').write('\n'.join(G) + '\n')

print('[done] 盘中4时点产物已按现金模式重生成')
for tp, p, bt, first in lines:
    print(f"  {TIME_LABEL[tp]}: 累计{p['累计收益率']:+.2f}% 回撤{p['最大回撤']:.2f}% 夏普{p['夏普比率']:.3f} 交易{p['交易次数']}")
