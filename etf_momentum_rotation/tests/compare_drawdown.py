# -*- coding: utf-8 -*-
"""隔离实验：动量轮动 V1.1 移动止盈回撤 8% → 6% 的多口径对比。
不修改任何源文件、不覆盖 results/。用子类注入方式只改 check_exits 的回撤分支，
其余条件（趋势/固定止损/排名/评分/冷却/成本）与基准完全一致。

两套策略的回撤口径本来就不同：
  动量轮动: 峰值=最高收盘价, 需先浮盈≥5%, 回撤8%
  轮动策略: 峰值=盘中最高价, 无浮盈门槛, 回撤6%
所以"改成6%"有多种理解，全部列出对比。
"""
import os, sys, copy
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer
from signal_engine import SignalEngine

# 保护基准产物：回测不写 CSV
BacktestEngine._write_csv = lambda self: None


def check_exits_variant(se, code, date, dm, ie, position, rank_map):
    """复制基准 check_exits 原逻辑，仅把回撤分支做成参数化。"""
    reasons = []
    ind = ie.calc(code, date)
    if not ind:
        return False, ['指标缺失']
    p, ma20, ma60 = ind['price'], ind['ma20'], ind['ma60']
    p20 = ie._close_at(code, date, se.cfg['indicators']['N'])
    cons = position.consecutive

    def streak(key, cond):
        if cond:
            cons[key] = cons.get(key, 0) + 1
        else:
            cons[key] = 0
        return cons[key]

    need = se.ex['consecutive_days']
    conds = se.ex['conditions']
    n_below = streak('below_ma20', p < ma20)
    if conds['price_below_ma20'] and n_below >= need:
        reasons.append('趋势1:收盘<MA20')
    n_ma = streak('ma20_below_ma60', ma20 < ma60)
    if conds['ma20_below_ma60'] and n_ma >= need:
        reasons.append('趋势2:MA20<MA60')
    n_ret = streak('ret20_neg', p20 is not None and p / p20 - 1 < 0)
    if conds['return20_below_zero'] and n_ret >= need:
        reasons.append('趋势3:20日涨幅<0')
    rank = rank_map.get(code, {}).get('rank', 999)
    out_top = conds['rank_out_of_top']
    if streak('rank_out', rank > out_top) >= need:
        reasons.append(f'相对4:跌出前{out_top}')
    score = rank_map.get(code, {}).get('score', 0)
    if streak('score_low', score < se.ex['conditions']['score_below']) >= need:
        reasons.append(f"相对5:评分<{se.ex['conditions']['score_below']}")

    buy_px = position.buy_price
    ret = p / buy_px - 1
    if ret <= se.ex['stop_loss']:
        reasons.append('风控6:固定止损')

    # ===== 唯一参数化处：移动止盈峰值口径 / 触发门槛 / 回撤阈值 =====
    if se.peak_mode == 'high':
        b = dm.bar(code, date)
        hi = (b or {}).get('h') or p
        peak = max(position.peak_close or buy_px, hi)
    else:
        peak = max(position.peak_close or buy_px, p)
    position.peak_close = peak
    gain_ok = (peak / buy_px - 1) >= se.trigger_gain
    if gain_ok and p / peak - 1 <= -se.dd:
        reasons.append('风控7:移动止盈')
    return len(reasons) > 0, reasons


class VariantSignal(SignalEngine):
    def __init__(self, cfg, peak_mode, dd, trigger_gain):
        super().__init__(cfg)
        self.peak_mode = peak_mode       # 'close'=最高收盘 / 'high'=盘中最高
        self.dd = dd
        self.trigger_gain = trigger_gain # 需浮盈达到比例；-99=无门槛

    def check_exits(self, code, date, dm, ie, position, rank_map):
        return check_exits_variant(self, code, date, dm, ie, position, rank_map)


def run(base_cfg, name, peak_mode, dd, gain):
    cfg = copy.deepcopy(base_cfg)
    bt = BacktestEngine(cfg)
    bt.se = VariantSignal(cfg, peak_mode, dd, gain)
    bt.run()
    p = PerformanceAnalyzer(cfg).analyze(bt)
    # 从交易日志解析卖出原因分布
    reasons = {}
    for t in bt.trades:
        if t['action'] == 'SELL_STOCK' and t['result'] == 'OK':
            detail = t.get('detail', '')
            for tag in ['趋势1', '趋势2', '趋势3', '相对4', '相对5', '风控6', '风控7']:
                if tag in detail:
                    reasons[tag] = reasons.get(tag, 0) + 1
                    break
    return {
        'name': name, 'cum': p['累计收益率'], 'ann': p['年化收益率'],
        'mdd': p['最大回撤'], 'sharpe': p['夏普比率'], 'calmar': p['卡玛比率'],
        'trades': p['交易次数'], 'win': p['胜率'], 'pl': p['盈亏比'],
        'reasons': reasons,
    }


def main():
    cfg = load_config()
    scenarios = [
        ('S0 基准(收盘峰/5%触发/8%)',        'close', 0.08, 0.05),
        ('S1 仅数字改6%(收盘峰/5%触发/6%)',   'close', 0.06, 0.05),
        ('S2 盘中高峰/5%触发/6%',             'high',  0.06, 0.05),
        ('S3 对齐轮动(盘中高/无门槛/6%)',      'high',  0.06, -99.0),
        ('S4 收盘峰/无门槛/6%',               'close', 0.06, -99.0),
        ('S5 盘中高/5%触发/8%(看峰值口径)',    'high',  0.08, 0.05),
        ('S6 收盘峰/5%触发/7%',               'close', 0.07, 0.05),
    ]
    print('=' * 120)
    print('%-42s %9s %9s %9s %8s %7s %7s %7s' %
          ('场景', '累计%', '年化%', '回撤%', '夏普', '卡玛', '交易', '胜率%'))
    print('-' * 120)
    rows = []
    for name, mode, dd, gain in scenarios:
        r = run(cfg, name, mode, dd, gain)
        rows.append(r)
        print('%-42s %9.2f %9.2f %9.2f %8.3f %7.3f %7d %7.1f' %
              (name, r['cum'], r['ann'], r['mdd'], r['sharpe'],
               r['calmar'], r['trades'], r['win']))
    print('=' * 120)
    b = rows[0]
    print('\n[相对S0基准变化]')
    for r in rows[1:]:
        print('%-42s 累计%+.2f  回撤%+.2f  夏普%+.3f  交易%+d' %
              (r['name'], r['cum'] - b['cum'], r['mdd'] - b['mdd'],
               r['sharpe'] - b['sharpe'], r['trades'] - b['trades']))
    print('\n[卖出原因分布]')
    for r in rows:
        print('  %-42s %s' % (r['name'], r['reasons']))


if __name__ == '__main__':
    main()
