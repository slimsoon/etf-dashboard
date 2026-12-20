# -*- coding: utf-8 -*-
"""回测引擎：固定V1.1参数，T日收盘算信号→T+1开盘执行。
严格时间顺序：当日信号绝不使用当日之后的数据；执行用开盘价。
"""
import csv, os
from common import load_config, abs_path
from data_manager import DataManager
from indicator_engine import IndicatorEngine
from signal_engine import SignalEngine
from position_manager import Position
from execution_engine import ExecutionEngine


class BacktestEngine:
    """gap_limit>0: T+1开盘相对T日收盘高开超过该百分比则放弃买入(防追高)。
    口径与轮动策略 replay 的 gapLimit 一致。默认0 = 原V1.1基准，行为不变。"""

    def __init__(self, cfg=None, gap_limit=0, out_subdir=None, run10_limit=0, exit_mode='b_stage'):
        self.cfg = cfg or load_config()
        self.gap_limit = float(gap_limit or 0)
        self.out_subdir = out_subdir
        self.skipped_gaps = []
        self.dm = DataManager(self.cfg)
        self.ie = IndicatorEngine(self.dm, self.cfg)
        # run10_limit: 前10日涨幅拦截阈值(0=不启用)。高开版=15.0, 基准版维持0。
        self.se = SignalEngine(self.cfg, self.dm, run10_limit=run10_limit, exit_mode=exit_mode)
        self.premium_filtered = []
        self.pos = Position(self.cfg)
        self.exec = ExecutionEngine(self.cfg)
        self.defensive = self.cfg['universe'].get('defensive_code')  # None=空仓持币
        self.daily_ranking = []
        self.daily_positions = []
        self.trades = []

    def run(self, verbose=False):
        dates = self.dm.date_range()
        cal = self.dm.calendar
        for i, date in enumerate(dates[:-1]):  # 最后一天无T+1，不生成信号
            # ===== T日收盘：算排名、生成信号 =====
            rank = self.ie.rank_day(date)
            for c, x in rank.items():
                self.daily_ranking.append({
                    'date': date, 'code': c, 'rank': x['rank'], 'score': x['score'],
                    'm1': round(x['m1'], 6), 'm2': round(x['m2'], 6),
                    'm3': round(x['m3'], 6), 'm4': round(x['m4'], 6), 'm5': round(x['m5'], 6),
                    'abs_ok': int(self.ie.passes_absolute(x, c, date)),
                })
            # 决定 T+1 开盘要执行的动作（仅一个，避免同日既平又开）
            action = None
            if self.pos.is_holding_stock():
                trig, why = self.se.check_exits(
                    self.pos.stock_code, date, self.dm, self.ie, self.pos, rank)
                if trig:
                    action = {'type': 'SELL_STOCK', 'code': self.pos.stock_code,
                              'reasons': why}
            elif self.pos.state == 'CASH':
                code, ind = self.se.find_entry(rank, self.ie, date)
                if code and self.pos.can_buy(code, date):
                    action = {'type': 'BUY_STOCK', 'code': code}
            # ===== T+1 开盘：执行 =====
            nextdate = cal[cal.index(date) + 1]
            if action:
                if (action['type'] == 'BUY_STOCK' and self.gap_limit > 0
                        and self._gap_skip(action['code'], nextdate)):
                    action = None  # 高开放弃买入，继续持币
                if action:
                    self._execute(action, date, nextdate, rank)
            # 记录当日收盘持仓快照
            self.daily_positions.append({
                'date': date, 'state': self.pos.state,
                'code': self.pos.stock_code or '',
                'shares': round(self.pos.shares, 2),
                'cash': round(self.pos.cash, 2),
                'equity': round(self.pos.equity(self.dm, date), 2),
            })
        # 末日(无T+1)不生成/执行信号，但补记当日排名与收盘持仓快照，
        # 保证看板持仓日期与净值序列覆盖到最新交易日(数据完整性修复)。
        if dates:
            last_date = dates[-1]
            rank_last = self.ie.rank_day(last_date)
            for c, x in rank_last.items():
                self.daily_ranking.append({
                    'date': last_date, 'code': c, 'rank': x['rank'], 'score': x['score'],
                    'm1': round(x['m1'], 6), 'm2': round(x['m2'], 6),
                    'm3': round(x['m3'], 6), 'm4': round(x['m4'], 6), 'm5': round(x['m5'], 6),
                    'abs_ok': int(self.ie.passes_absolute(x, c, last_date)),
                })
            self.daily_positions.append({
                'date': last_date, 'state': self.pos.state,
                'code': self.pos.stock_code or '',
                'shares': round(self.pos.shares, 2),
                'cash': round(self.pos.cash, 2),
                'equity': round(self.pos.equity(self.dm, last_date), 2),
            })
        if self.se.pf is not None:
            self.premium_filtered = list(self.se.pf.blocked)
        self._write_csv()
        return self

    def _gap_skip(self, code, exec_date):
        """T+1开盘价 / T日收盘价 - 1 > gap_limit 则放弃买入。
        用原始开盘价(不含滑点)判定，与轮动策略 replay 口径一致。"""
        b = self.dm.bar(code, exec_date)
        prev = self.dm.bar_at_offset(code, exec_date, 1)
        if not b or not prev or not b.get('o') or not prev.get('c'):
            return False
        gap = (b['o'] / prev['c'] - 1) * 100
        if gap > self.gap_limit:
            self.skipped_gaps.append({'exec_date': exec_date, 'code': code,
                                      'gap': round(gap, 2)})
            return True
        return False

    def _execute(self, action, sig_date, exec_date, rank):
        pos, ex = self.pos, self.exec
        def log(a, c, r, extra='', exec_date_override=None):
            self.trades.append({'signal_date': sig_date,
                                'exec_date': exec_date_override if exec_date_override is not None else exec_date,
                                'action': a, 'code': c, 'result': r, 'detail': extra})

        if action['type'] == 'SELL_STOCK':
            code = action['code']
            sh = pos.shares
            # 2026-12-12 拍板: 卖出改为「触发当日(sig_date)收盘价」成交(与RPS轮动一致)。
            # 买入仍 T+1 开盘价; 冷却期锚点仍用 exec_date(nextdate), 与隔离试算口径一致。
            sell_at_close = self.cfg['execution'].get('sell_execute_price', 'T+1_open') == 'T_close'
            sell_date = sig_date if sell_at_close else exec_date
            r = ex.sell(self.dm, code, sell_date, sh, at_close=sell_at_close)
            if not r['success']:
                pos.log_failure(sell_date, 'SELL_STOCK', code, r['reason'])
                log('SELL_STOCK', code, 'FAILED', r['reason'], exec_date_override=sell_date)
                return
            pos.cash += r['proceeds']
            pos.mark_cooldown(code, exec_date, self.dm.calendar)  # 冷却锚点不变=T+1
            # 补充日志字段（不影响回测逻辑）：触发原因、持有交易日、收益率
            cal = self.dm.calendar
            hold_days = (cal.index(sell_date) - cal.index(pos.buy_date)
                         if pos.buy_date in cal else 0)
            ret_pct = (r['price'] / pos.buy_price - 1) * 100 if pos.buy_price else 0.0
            why = '；'.join(action.get('reasons') or []) or '未标注'
            px_tag = 'close' if sell_at_close else 'open'
            log('SELL_STOCK', code, 'OK',
                f"px={r['price']:.4f} pxby={px_tag} shares={sh:.1f} fee={r['fee']:.2f} "
                f"why={why} hold={hold_days}d ret={ret_pct:+.2f}%",
                exec_date_override=sell_date)
            pos.to_cash()
            # 卖出后留现金，等待下一交易日重新筛选（用户实盘自行停泊）
            log('HOLD_CASH', 'CASH', 'OK',
                f"卖出{code}后空仓持币 cash={pos.cash:.2f}", exec_date_override=sell_date)

        elif action['type'] == 'BUY_STOCK':
            code = action['code']
            b = ex.buy(self.dm, code, exec_date, pos.cash)
            if b['success']:
                pos.set_stock(code, b['shares'], b['price'], exec_date)
                pos.cash = b['cash_left']
                sc = rank.get(code, {}).get('score', '?')
                rk = rank.get(code, {}).get('rank', '?')
                log('BUY_STOCK', code, 'OK',
                    f"px={b['price']:.4f} fee={b['fee']:.2f} score={sc} "
                    f"why=评分≥75且5项绝对动量全过(截面第{rk}名)")
            else:
                pos.log_failure(exec_date, 'BUY_STOCK', code, b['reason'])
                log('BUY_STOCK', code, 'FAILED', b['reason'])
                # 失败后资金保留为现金，下一交易日继续处理（C4/C6）

    def _write_csv(self):
        res = abs_path(self.out_subdir or 'results')
        os.makedirs(res, exist_ok=True)
        for name, rows in [('daily_ranking.csv', self.daily_ranking),
                           ('daily_positions.csv', self.daily_positions),
                           ('trade_records.csv', self.trades),
                           ('premium_filtered.csv', self.premium_filtered),
                           ('run10_blocked.csv', self.se.run10_blocked)]:
            if not rows:
                continue
            with open(os.path.join(res, name), 'w', newline='', encoding='utf-8-sig') as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                w.writeheader(); w.writerows(rows)


if __name__ == '__main__':
    bt = BacktestEngine().run(verbose=True)
    print(f"回测完成: {len(bt.daily_ranking)}条排名, {len(bt.trades)}笔交易")
    print(f"末日权益 {bt.daily_positions[-1]['equity'] if bt.daily_positions else '?'}")
