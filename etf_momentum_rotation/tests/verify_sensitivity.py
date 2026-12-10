# -*- coding: utf-8 -*-
"""参数敏感性验证：确认 config.yaml 参数真实生效。
用内存副本改参数，不改原文件、不覆盖 results 产物。
"""
import os, sys, copy
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer

# 保护基准产物：回测不写 CSV
BacktestEngine._write_csv = lambda self: None

KEYS = [('cum', '累计%'), ('ann', '年化%'), ('mdd', '回撤%'),
        ('sharpe', '夏普'), ('trades', '交易笔'), ('win', '胜率%'),
        ('defensive', '511880%'), ('cost', '成本元')]


def run(cfg, name):
    bt = BacktestEngine(copy.deepcopy(cfg)).run()
    p = PerformanceAnalyzer(cfg).analyze(bt)
    return {
        'name': name,
        'cum': p['累计收益率'], 'ann': p['年化收益率'], 'mdd': p['最大回撤'],
        'sharpe': p['夏普比率'], 'trades': p['交易次数'],
        'win': p['胜率'], 'defensive': p['511880持仓比例'],
        'cost': p['交易成本总额'],
    }


def scen(base, name, *path_val):
    c = copy.deepcopy(base)
    cur = c
    for k in path_val[:-2]:
        cur = cur[k]
    cur[path_val[-2]] = path_val[-1]
    return c, name


def main():
    base = load_config()
    cases = [('基准(V1.1)', base)]
    # 一次只改一个参数，观察方向是否符合预期
    c, _ = scen(base, '', 'entry', 'min_score', 80); cases.append(('开仓分≥80', c))
    c, _ = scen(base, '', 'entry', 'min_score', 70); cases.append(('开仓分≥70', c))
    c, _ = scen(base, '', 'exit', 'rank_out_of_top', 5); cases.append(('排名<前5才平', c))
    c, _ = scen(base, '', 'exit', 'rank_out_of_top', 1); cases.append(('排名<前1才平', c))
    c, _ = scen(base, '', 'exit', 'stop_loss', -0.05); cases.append(('止损-5%', c))
    c, _ = scen(base, '', 'exit', 'stop_loss', -0.12); cases.append(('止损-12%', c))
    c, _ = scen(base, '', 'state_machine', 'cooldown_days', 2); cases.append(('冷却2日', c))
    c, _ = scen(base, '', 'universe', 'liquidity_min_amount', 100000000); cases.append(('流动性≥1亿', c))
    c, _ = scen(base, '', 'indicators', 'weights', 'momentum1', 0.45); cases.append(('M1权重0.45(未归一)', c))

    print('%' + '=' * 100)
    print('%-16s' % '场景', ''.join('%12s' % lbl for _, lbl in KEYS))
    print('-' * 124)
    rows = []
    for name, cfg in cases:
        r = run(cfg, name)
        rows.append(r)
        print('%-16s' % name, ''.join('%12.2f' % r[k] for k, _ in KEYS))
    print('=' * 124)

    b = rows[0]
    print('\n[相对基准变化]')
    for r in rows[1:]:
        d = ' '.join('%s=%+.2f' % (lbl, r[k] - b[k]) for k, lbl in KEYS[:4])
        print('%-16s %s' % (r['name'], d))
    print('\n[结论] 若各场景数值与基准不同 → 参数从config真实生效；若全相同 → 存在硬编码')


if __name__ == '__main__':
    main()
