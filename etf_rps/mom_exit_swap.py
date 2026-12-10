#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""卖出条件替换对比(隔离脚本,不写现役文件/看板) —— 反向:
   固定【动量轮动】的买入信号/执行/成本/冷却期, 只把卖出条件从动量7条
   替换为【轮动策略】的卖出条件: 回撤6%(盘中最高) 或 单日跌破MA20。

   单变量对比: 买入与执行框架完全一致, 唯一差异=卖出判定。

   方案(exit_mode):
     mom       : 动量现役7条(基准, 应复现~440%)
     rps       : 轮动卖出 = 回撤6%(盘中最高价peak) 或 收盘<MA20(单日)
     rps_dd6   : 仅回撤6%(盘中最高), 去掉破MA20
     rps_ma20  : 仅收盘<MA20(单日), 去掉回撤6%
     rps_momrisk: 轮动卖出 + 动量风控兜底(止损8% + 移动止盈5%/回撤4%)

   口径说明:
     - check_exits 在 T日收盘判信号, T+1开盘执行(动量引擎原样, 未改)
     - peak 用持仓期盘中最高价(high), 与轮动策略 replay 口径一致
     - MA20 用 ie.calc()['ma20'], 与动量指标同源
     - 成本: 佣金万2.5+滑点0.05%(ExecutionEngine现役), 已内含在权益曲线
"""
import os, sys, json
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MOM = os.path.join(ROOT, 'etf_momentum_rotation')
OUT = os.path.join(ROOT, 'etf_rps', 'data', 'mom_exit_swap.json')
sys.path.insert(0, os.path.join(MOM, 'src'))

from common import load_config
from backtest_engine import BacktestEngine
from signal_engine import SignalEngine

# 保存原版 check_exits
ORIG_CHECK = SignalEngine.check_exits

# 全局: 当前模式 + 原因统计
MODE = {'v': 'mom'}
REASON_CNT = Counter()
PEAK = {}   # code -> (buy_date, 持仓期盘中最高价), buy_date变化则重置


def patched_check_exits(self, code, date, dm, ie, position, rank_map):
    """T日收盘判信号。mom模式完全走原版; 其余模式用轮动卖出规则。"""
    mode = MODE['v']
    if mode == 'mom':
        return ORIG_CHECK(self, code, date, dm, ie, position, rank_map)

    ind = ie.calc(code, date)
    if not ind:
        return False, ['指标缺失']
    p = ind['price']
    ma20 = ind['ma20']
    bar = dm.bar(code, date)
    hi = (bar or {}).get('h') or p

    # 持仓期盘中最高价(买入首日以buy_price起算); buy_date变化=新一轮持仓, 重置
    rec = PEAK.get(code)
    if rec and rec[0] == position.buy_date:
        prev_peak = rec[1]
    else:
        prev_peak = position.buy_price
    peak = max(prev_peak, hi, position.buy_price)
    PEAK[code] = (position.buy_date, peak)

    reasons = []
    # 轮动卖出①: 从盘中最高回撤6%
    if mode in ('rps', 'rps_dd6', 'rps_momrisk'):
        if peak > 0 and (peak - p) / peak >= 0.06:
            reasons.append('轮动①:回撤6%(盘中高)')
    # 轮动卖出②: 单日收盘跌破MA20
    if mode in ('rps', 'rps_ma20', 'rps_momrisk'):
        if p < ma20:
            reasons.append('轮动②:收盘破MA20')
    # 动量风控兜底(可选)
    if mode == 'rps_momrisk':
        ret = p / position.buy_price - 1
        if ret <= self.ex['stop_loss']:
            reasons.append(f"动量⑥:止损{ret*100:.1f}%")
        tt = self.ex['trailing_take_profit']
        peak_close = max(position.peak_close or position.buy_price, p)
        if (peak_close / position.buy_price - 1 >= tt['trigger_gain']
                and p / peak_close - 1 <= -tt['drawdown']):
            reasons.append('动量⑦:移动止盈5%/回撤4%')

    if reasons:
        for r in reasons:
            REASON_CNT[r.split(':')[0]] += 1
        return True, reasons
    return False, []


def run_mode(mode):
    MODE['v'] = mode
    PEAK.clear()
    cfg = load_config()
    cfg['data']['start_date'] = '2025-01-02'
    cfg['data']['end_date'] = None
    cfg['premium_filter']['enabled'] = True
    BacktestEngine._write_csv = lambda self: None   # 禁写现役CSV
    bt = BacktestEngine(cfg)
    bt.run()

    eqs = [d['equity'] for d in bt.daily_positions]
    dates = [d['date'] for d in bt.daily_positions]
    peak = eqs[0]; mdd = 0.0
    for e in eqs:
        peak = max(peak, e)
        mdd = min(mdd, e / peak - 1)
    cum = (eqs[-1] / eqs[0] - 1) * 100
    # 夏普(日收益, rf=0)
    rets = [eqs[i] / eqs[i-1] - 1 for i in range(1, len(eqs))]
    import statistics
    sharpe = (statistics.mean(rets) / statistics.pstdev(rets) * (252 ** 0.5)) if statistics.pstdev(rets) > 0 else 0

    sells = [t for t in bt.trades if t['action'] == 'SELL_STOCK' and t['result'] == 'OK']
    wins = 0; hold_days = []
    for t in sells:
        detail = t['detail']
        try:
            ret = float(detail.split('ret=')[1].replace('%', '').split()[0])
            if ret > 0:
                wins += 1
        except Exception:
            pass
        try:
            hold_days.append(int(detail.split('hold=')[1].split('d')[0]))
        except Exception:
            pass

    return {
        'mode': mode,
        'cumulative': round(cum, 2),
        'mdd': round(mdd * 100, 2),
        'sharpe': round(sharpe, 3),
        'rounds': len(sells),
        'winRate': round(wins / len(sells) * 100, 1) if sells else 0,
        'avgHold': round(sum(hold_days) / len(hold_days), 1) if hold_days else 0,
        'lastEquity': round(eqs[-1], 2),
        'startDate': dates[0], 'endDate': dates[-1], 'days': len(dates),
    }


def main():
    SignalEngine.check_exits = patched_check_exits
    modes = ['mom', 'rps', 'rps_dd6', 'rps_ma20', 'rps_momrisk']
    results = {}
    for m in modes:
        REASON_CNT.clear()
        r = run_mode(m)
        r['reasonCnt'] = dict(REASON_CNT)
        results[m] = r
        print(f"[{m:>12}] 累计{r['cumulative']:>8}% 回撤{r['mdd']:>7}% 夏普{r['sharpe']:>6} "
              f"轮次{r['rounds']:>4} 胜率{r['winRate']:>5}% 均持{r['avgHold']:>5}d "
              f"原因={r['reasonCnt']}")

    out = {'note': '固定动量买入/执行/成本, 只换卖出条件; 2025-01-02~至今; 溢价5%; 成本已内含',
           'results': results}
    json.dump(out, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print(f'\n[输出] {OUT}')


if __name__ == '__main__':
    main()
