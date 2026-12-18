# -*- coding: utf-8 -*-
"""动量轮动「基准+T日收盘(前视理想)」参考档结果生成器（自包含，CI 可独立运行）。

口径：与现役基准版完全同源（同 config / 数据 / 信号 / 卖出 / 仓位 / premium OFF），
唯一差异是买入价取信号日 T 收盘价（含前视、仅理论上限参考、不可实盘）。
产出到 results_tclose/（daily_positions.csv / trade_records.csv / performance_report.md /
tclose_summary.json），供 build_rps.py 的 load_tclose_results() 读取，在看板动量区
作为参考备用档叠加曲线 + 切换明细。

买入日期口径：买入明细日期记信号日 T（signal_date），与买入价来源日一致；
现役基准/高开档仍用 T+1 执行日（exec_date），不受影响。
"""
import os
import sys
import json
import copy
import csv

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from common import load_config, abs_path
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer
from execution_engine import ExecutionEngine

OUT_SUBDIR = 'results_tclose'


class TcloseExecutionEngine(ExecutionEngine):
    """仅把买入价来源从 T+1 开盘换成信号日 T 收盘；其余(可成交性/滑点/费用/卖出)照抄现役。"""
    def buy(self, dm, code, date, cash):
        ok, why = self._can_trade(dm, code, date)
        if not ok:
            return {'success': False, 'reason': why, 'cash_left': cash}
        prev = dm.bar_at_offset(code, date, 1)  # date=exec_date(T+1), offset1=T(信号日)
        raw = (prev or {}).get('c')
        if not isinstance(raw, (int, float)) or raw <= 0:
            return {'success': False, 'reason': '信号日T收盘价缺失或非正', 'cash_left': cash}
        px = raw * (1 + self.slip)
        if cash <= 0 or px <= 0:
            return {'success': False, 'reason': '资金非正或价格非正', 'cash_left': cash}
        shares = cash / px
        gross = shares * px
        fee = max(gross * self.comm_rate, self.comm_min)
        shares = (cash - fee) / px
        gross = shares * px
        if shares <= 0 or gross + fee > cash + 1e-6:
            return {'success': False, 'reason': '费用后资金不足', 'cash_left': cash}
        return {'success': True, 'shares': shares, 'price': px,
                'gross': gross, 'fee': fee, 'cash_left': max(0.0, cash - gross - fee)}


def _write_perf_md(path, perf_rows):
    lines = [
        '# ETF中短期动量轮动 V1.1 — 基准+T日收盘（前视理想）参考档',
        '',
        '> 买入价取信号日 T 收盘（含前视、仅理论上限参考、不可实盘），其余与基准版同源。',
        '',
        '## 绩效指标（14项）',
        '',
        '| 指标 | 数值 |',
        '|---|---:|',
    ]
    for name, val in perf_rows:
        lines.append('| %s | %s |' % (name, val))
    lines += ['', '## 各ETF收益贡献', '', '| 代码 | 收益贡献(%) |', '|---|---:|']
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))


def main():
    cfg = load_config()
    cfg = copy.deepcopy(cfg)
    assert cfg['version'] == 'V1.1', '版本必须为V1.1'
    # 与现役 main.py 一致：收益曲线统一 premium OFF 裸口径
    cfg['premium_filter']['enabled'] = False

    bt = BacktestEngine(cfg)
    bt.exec = TcloseExecutionEngine(cfg)  # 唯一注入点：换买入价来源
    bt.run()
    perf = PerformanceAnalyzer(cfg).analyze(bt)
    print('[tclose] 排名%d 交易%d 失败%d' % (
        len(bt.daily_ranking), len(bt.trades), len(bt.pos.exec_failures)))
    print('[tclose] 累计%.2f%% 年化%.2f%% 回撤%.2f%% 夏普%.3f' % (
        perf['累计收益率'], perf['年化收益率'], perf['最大回撤'], perf['夏普比率']))

    res = abs_path(OUT_SUBDIR)
    os.makedirs(res, exist_ok=True)

    dp = bt.daily_positions
    with open(os.path.join(res, 'daily_positions.csv'), 'w',
              encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['date', 'state', 'code', 'shares', 'cash', 'equity'])
        for p in dp:
            w.writerow([p['date'], p.get('state', ''), p.get('code', ''),
                        round(p.get('shares', 0), 2), round(p.get('cash', 0), 2),
                        round(p.get('equity', 0), 2)])
    with open(os.path.join(res, 'trade_records.csv'), 'w',
              encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['signal_date', 'exec_date', 'action', 'code', 'result', 'detail'])
        for t in bt.trades:
            sig = t.get('signal_date', '')
            ex = t.get('exec_date', '')
            if t.get('action') == 'BUY_STOCK':
                ex = sig  # 买入日期记信号日T，与买入价来源日一致
            w.writerow([sig, ex, t.get('action', ''), t.get('code', ''),
                        t.get('result', ''), t.get('detail', '')])
    perf_rows = [[k, perf[k]] for k in perf
                 if k != '各ETF收益贡献' and not k.startswith('_')]
    _write_perf_md(os.path.join(res, 'performance_report.md'), perf_rows)

    buys = [t for t in bt.trades
            if t.get('action') == 'BUY_STOCK' and t.get('result') == 'OK']
    last = dp[-1]['date'] if dp else None
    init = cfg['capital']['initial']
    summary = {
        'mode': 'T_close',
        'name': '基准+T日收盘（前视理想）',
        'lastDate': last,
        'buys': len(buys),
        'cumulative': round((dp[-1]['equity'] / init - 1) * 100, 2) if dp else None,
        'note': '买入价=信号日T收盘(含前视、不可实盘); 买入日期也记信号日T',
    }
    json.dump(summary, open(os.path.join(res, 'tclose_summary.json'), 'w',
                            encoding='utf-8'), ensure_ascii=False, indent=2)
    print('[tclose] 输出:', res, '| 买入', len(buys), '笔 | 末日', last)


if __name__ == '__main__':
    main()
