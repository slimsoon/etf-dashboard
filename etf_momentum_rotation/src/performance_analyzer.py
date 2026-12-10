# -*- coding: utf-8 -*-
"""绩效分析：15项指标，严格按实际成交权益序列计算。"""
import math
from common import load_config


class PerformanceAnalyzer:
    def __init__(self, cfg=None):
        self.cfg = cfg or load_config()
        self.annual = self.cfg['performance']['annualization_factor']
        self.rf = self.cfg['performance']['risk_free_rate']

    def analyze(self, bt):
        pos = bt.daily_positions
        if len(pos) < 2:
            return {}
        eq = [p['equity'] for p in pos]
        dates = [p['date'] for p in pos]
        init = self.cfg['capital']['initial']
        # 日收益
        rets = [eq[i] / eq[i-1] - 1 for i in range(1, len(eq))]
        n = len(rets)
        total = eq[-1] / init - 1
        years = n / self.annual
        annual_ret = (1 + total) ** (1 / years) - 1 if years > 0 and total > -1 else -1
        # 波动/夏普
        mean = sum(rets) / n if n else 0
        var = sum((r - mean) ** 2 for r in rets) / (n - 1) if n > 1 else 0
        vol = math.sqrt(var) * math.sqrt(self.annual)
        sharpe = (mean * self.annual - self.rf) / vol if vol > 0 else 0
        # 最大回撤
        peak = eq[0]; mdd = 0.0
        for v in eq:
            peak = max(peak, v)
            mdd = min(mdd, v / peak - 1)
        calmar = annual_ret / abs(mdd) if mdd < 0 else 0
        # 交易统计
        trades = bt.trades
        buys = [t for t in trades if t['action'] == 'BUY_STOCK' and t['result'] == 'OK']
        sells = [t for t in trades if t['action'] == 'SELL_STOCK' and t['result'] == 'OK']
        wins = 0; losses = 0
        # 按买卖配对算盈亏（简化：每次SELL相对最近一次BUY价）
        pair_pnl = []
        last_buy = None
        for t in trades:
            if t['action'] == 'BUY_STOCK' and t['result'] == 'OK':
                last_buy = float(t['detail'].split('px=')[1].split()[0])
            elif t['action'] == 'SELL_STOCK' and t['result'] == 'OK' and last_buy:
                sell_px = float(t['detail'].split('px=')[1].split()[0])
                pair_pnl.append(sell_px / last_buy - 1)
                last_buy = None
        wins = sum(1 for p in pair_pnl if p > 0)
        losses = sum(1 for p in pair_pnl if p <= 0)
        winrate = wins / len(pair_pnl) if pair_pnl else 0
        pl_ratio = (sum(p for p in pair_pnl if p > 0) / len([p for p in pair_pnl if p > 0])) / \
                   abs(sum(p for p in pair_pnl if p <= 0) / len([p for p in pair_pnl if p <= 0])) \
                   if any(p > 0 for p in pair_pnl) and any(p <= 0 for p in pair_pnl) else 0
        # 持仓时长
        hold_days = []
        buy_d = None
        for t in trades:
            if t['action'] == 'BUY_STOCK' and t['result'] == 'OK':
                buy_d = t['exec_date']
            elif t['action'] == 'SELL_STOCK' and t['result'] == 'OK' and buy_d:
                hold_days.append((dates.index(t['exec_date']) if t['exec_date'] in dates else 0) -
                                 (dates.index(buy_d) if buy_d in dates else 0))
                buy_d = None
        avg_hold = sum(hold_days) / len(hold_days) if hold_days else 0
        # 状态占比
        total_days = len(pos)
        def_days = sum(1 for p in pos if p['state'] == 'CASH')
        risk_days = sum(1 for p in pos if p['state'] == 'HOLD_RISK_ETF')
        # 交易成本
        total_fee = 0.0
        for t in trades:
            if t['result'] == 'OK' and 'fee=' in t.get('detail', ''):
                try:
                    total_fee += float(t['detail'].split('fee=')[1].split()[0])
                except (ValueError, IndexError):
                    pass
        # 换手率（年化）：买入次数*100% / 年数
        turnover = len(buys) / years if years > 0 else 0
        # 各ETF收益贡献
        contrib = {}
        cur, entry = None, None
        for t in trades:
            if t['action'] == 'BUY_STOCK' and t['result'] == 'OK':
                cur = t['code']
                entry = float(t['detail'].split('px=')[1].split()[0])
            elif t['action'] == 'SELL_STOCK' and t['result'] == 'OK' and cur and entry:
                px = float(t['detail'].split('px=')[1].split()[0])
                contrib[cur] = contrib.get(cur, 0) + (px / entry - 1)
                cur, entry = None, None

        return {
            '累计收益率': round(total * 100, 2),
            '年化收益率': round(annual_ret * 100, 2),
            '最大回撤': round(mdd * 100, 2),
            '夏普比率': round(sharpe, 3),
            '卡玛比率': round(calmar, 3),
            '年化波动率': round(vol * 100, 2),
            '胜率': round(winrate * 100, 2),
            '盈亏比': round(pl_ratio, 3),
            '交易次数': len(buys),
            '平均持仓天数': round(avg_hold, 1),
            '年化换手率': round(turnover, 2),
            '现金持仓比例': round(def_days / total_days * 100, 2),
            '股票型ETF持仓比例': round(risk_days / total_days * 100, 2),
            '交易成本总额': round(total_fee, 2),
            '各ETF收益贡献': {k: round(v * 100, 2) for k, v in sorted(contrib.items(),
                                                             key=lambda kv: -kv[1])},
            '_equity': eq, '_dates': dates, '_mdd_series': None,
            '_trade_count': len(trades), '_failures': len(bt.pos.exec_failures),
        }

    def mdd_series(self, eq):
        peak = eq[0]; out = []
        for v in eq:
            peak = max(peak, v)
            out.append(v / peak - 1)
        return out
