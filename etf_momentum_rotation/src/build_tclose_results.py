# -*- coding: utf-8 -*-
"""动量轮动「基准+T日收盘(前视理想)」参考档结果生成器（自包含，CI 可独立运行）。

口径：与现役基准版同源（同 config / 数据 / 信号 / 卖出 / 仓位 / premium OFF），
唯一差异是买入价取信号日 T 收盘价（含前视、仅理论上限参考、不可实盘）。
产出到 results_tclose/（daily_positions.csv / trade_records.csv / performance_report.md /
tclose_summary.json），供 build_rps.py 的 load_tclose_results() 读取，在看板动量区
作为参考备用档叠加曲线 + 切换明细。

【同日换仓节奏（2026-12-18 修正）】对齐 RPS engine_v2.build_replay(buy_px_mode='T_close')：
  T 日收盘触发卖出 → 以当日收盘价成交 → 同一日 T 立即用当日信号生成买入 pending →
  下一交易日执行买入，买入价 = bar_at_offset(exec_date,1) = 信号日 T 收盘价。
  即"卖出当日收盘 == 买入价锚点"，换仓不空仓、无价格错位。
  修正前：卖出当日只判卖、次一空仓日才判买，买入价锚在更晚的信号日收盘（晚 2~3 个交易日）。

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
from data_manager import DataManager
from indicator_engine import IndicatorEngine
from signal_engine import SignalEngine
from position_manager import Position
from execution_engine import ExecutionEngine
from performance_analyzer import PerformanceAnalyzer

OUT_SUBDIR = 'results_tclose'


class TcloseExecutionEngine(ExecutionEngine):
    """前视理想买入：按信号日 T 收盘价成交（不是 T+1 开盘）。

    价格锚 = bar_at_offset(exec_date, 1) = 执行日前一交易日 = 信号日 T 收盘。
    可成交性用信号日收盘价存在性判定（对齐 RPS T_close：信号日有收盘价即按收盘成交），
    不做现役 T+1 开盘的涨跌停/量能检查，避免执行日开盘错位误拒。
    卖出沿用现役 ExecutionEngine.sell(at_close=True)（触发当日收盘价成交）。
    """
    def buy(self, dm, code, exec_date, cash):
        sig_bar = dm.bar_at_offset(code, exec_date, 1)  # 信号日 T
        raw = (sig_bar or {}).get('c')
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


class SameDayTcloseRunner:
    """同日换仓版回测：完全对齐 RPS build_replay 的循环结构。

    每个交易日 date：
      1) 执行上一交易日挂起的买入 pending（买入价 = 信号日 T 收盘 = 卖出当日收盘）；
      2) 卖出检查（当日收盘判定、当日收盘价成交）——买入执行当日不可卖（T+1 约束）；
      3) 买入信号：空仓且无 pending 时用当日信号生成 pending。
         卖出当日立即进入此步 → 与卖出共用同一收盘价，换仓不空仓；
      4) 记录当日收盘持仓快照（覆盖全部交易日，含末日）。
    """
    def __init__(self, cfg):
        self.cfg = cfg
        self.dm = DataManager(cfg)
        self.ie = IndicatorEngine(self.dm, cfg)
        self.se = SignalEngine(cfg, self.dm, run10_limit=0)
        self.pos = Position(cfg)
        self.exec = TcloseExecutionEngine(cfg)
        self.daily_ranking = []
        self.daily_positions = []
        self.trades = []
        self.premium_filtered = []

    def _log(self, action, code, result, detail, sig_date, exec_date=None):
        self.trades.append({
            'signal_date': sig_date,
            'exec_date': exec_date if exec_date is not None else sig_date,
            'action': action, 'code': code, 'result': result, 'detail': detail})

    def run(self):
        dates = self.dm.date_range()
        cal = self.dm.calendar
        pending = None          # {'code':..., 'sig_date':...} 当日收盘信号，次交易日执行
        buy_exec_date = None    # 最近一次买入建仓的执行日，用于 T+1 不可卖约束

        for date in dates:
            rank = self.ie.rank_day(date)
            for c, x in rank.items():
                self.daily_ranking.append({
                    'date': date, 'code': c, 'rank': x['rank'], 'score': x['score'],
                    'm1': round(x['m1'], 6), 'm2': round(x['m2'], 6),
                    'm3': round(x['m3'], 6), 'm4': round(x['m4'], 6),
                    'm5': round(x['m5'], 6),
                    'abs_ok': int(self.ie.passes_absolute(x, c, date)),
                })

            # ===== 1) 执行上一交易日挂起的买单（价格锚 = 信号日 T 收盘）=====
            if pending and self.pos.state == 'CASH':
                code = pending['code']
                sig_date = pending['sig_date']
                b = self.exec.buy(self.dm, code, date, self.pos.cash)
                if b['success'] and self.pos.can_buy(code, sig_date):
                    self.pos.set_stock(code, b['shares'], b['price'], sig_date)
                    self.pos.cash = b['cash_left']
                    buy_exec_date = date
                    sc = rank.get(code, {}).get('score', '?')
                    rk = rank.get(code, {}).get('rank', '?')
                    self._log('BUY_STOCK', code, 'OK',
                              f"px={b['price']:.4f} fee={b['fee']:.2f} score={sc} "
                              f"why=同日收盘换仓T收盘买(前视) 截面第{rk}名",
                              sig_date=sig_date, exec_date=sig_date)
                else:
                    reason = b.get('reason', '冷却期禁买')
                    self.pos.log_failure(date, 'BUY_STOCK', code, reason)
                    self._log('BUY_STOCK', code, 'FAILED', reason,
                              sig_date=sig_date, exec_date=sig_date)
                pending = None

            # ===== 2) 卖出检查（当日收盘判定 + 当日收盘价成交），买入执行当日不可卖 =====
            if self.pos.is_holding_stock() and (buy_exec_date is None or date > buy_exec_date):
                trig, why = self.se.check_exits(
                    self.pos.stock_code, date, self.dm, self.ie, self.pos, rank)
                if trig:
                    code = self.pos.stock_code
                    sh = self.pos.shares
                    r = self.exec.sell(self.dm, code, date, sh, at_close=True)
                    if r['success']:
                        self.pos.cash += r['proceeds']
                        self.pos.mark_cooldown(code, date, cal)
                        bm = self.pos.buy_date
                        hold_days = (cal.index(date) - cal.index(bm)) if bm in cal else 0
                        ret_pct = (r['price'] / self.pos.buy_price - 1) * 100 if self.pos.buy_price else 0
                        why_s = '；'.join(why) or '未标注'
                        self._log('SELL_STOCK', code, 'OK',
                                  f"px={r['price']:.4f} pxby=close shares={sh:.1f} "
                                  f"fee={r['fee']:.2f} why={why_s} hold={hold_days}d ret={ret_pct:+.2f}%",
                                  sig_date=date, exec_date=date)
                        self.pos.to_cash()
                    else:
                        self.pos.log_failure(date, 'SELL_STOCK', code, r['reason'])
                        self._log('SELL_STOCK', code, 'FAILED', r['reason'],
                                  sig_date=date, exec_date=date)

            # ===== 3) 买入信号（空仓且无 pending，当日收盘确认，次交易日按当日收盘价成交）=====
            #         卖出当日立即生成 → 与卖出共用同一收盘价（同日换仓、不空仓）
            if self.pos.state == 'CASH' and not pending:
                code, ind = self.se.find_entry(rank, self.ie, date)
                if code and self.pos.can_buy(code, date):
                    pending = {'code': code, 'sig_date': date}

            # ===== 4) 当日收盘持仓快照 =====
            self.daily_positions.append({
                'date': date, 'state': self.pos.state,
                'code': self.pos.stock_code or '',
                'shares': round(self.pos.shares, 2),
                'cash': round(self.pos.cash, 2),
                'equity': round(self.pos.equity(self.dm, date), 2),
            })

        if self.se.pf is not None:
            self.premium_filtered = list(self.se.pf.blocked)
        return self


def _write_perf_md(path, perf_rows):
    lines = [
        '# ETF中短期动量轮动 V1.1 — 基准+T日收盘（前视理想）参考档',
        '',
        '> 买入价取信号日 T 收盘（含前视、仅理论上限参考、不可实盘）；'
        '卖出当日收盘成交后同日即生成买入信号、按同一收盘价换仓不空仓，其余与基准版同源。',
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

    bt = SameDayTcloseRunner(cfg).run()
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
            w.writerow([t.get('signal_date', ''), t.get('exec_date', ''),
                        t.get('action', ''), t.get('code', ''),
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
        'note': '买入价=信号日T收盘(含前视、不可实盘); 买入日期也记信号日T; '
                '卖出当日收盘成交后同日生成买单、按同一收盘价换仓不空仓',
    }
    json.dump(summary, open(os.path.join(res, 'tclose_summary.json'), 'w',
                            encoding='utf-8'), ensure_ascii=False, indent=2)
    print('[tclose] 输出:', res, '| 买入', len(buys), '笔 | 末日', last)


if __name__ == '__main__':
    main()
