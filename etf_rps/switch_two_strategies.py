#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2025-2026区间, 两策略都对比 [卖出才切 vs 主动切换]。隔离脚本,不写现役文件。
- 轮动策略 etf_rps: 现役快照 rps_history.json + 现役溢价5% + attr_switch.replay
- 动量轮动 etf_momentum_rotation: 现役引擎 + monkeypatch check_exits 加"评分超越N分即切换"
口径: 都不含额外成本(mom引擎自带佣金万2.5+滑点0.05%, 两模式一致可比)。"""
import os, sys, json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ETF = os.path.join(ROOT, 'etf_rps')
MOM = os.path.join(ROOT, 'etf_momentum_rotation')
OUT = os.path.join(ETF, 'data', 'switch_two_strategies.json')
res = {}

# ============ 1. 轮动策略 ============
sys.path.insert(0, ETF)
import engine_v2 as ev
ev.NAV_CACHE = os.path.join(ETF, 'data', 'nav_all.json')
ev._NAV = None  # 交给 nav_premium 惰性按现役格式加载

from attr_switch import replay
# attr_switch 模块顶部会把 ev.NAV_CACHE 指向 _no_nav.json 并设 _NAV={}, 导致溢价静默失效; 这里重设回现役口径
ev.NAV_CACHE = os.path.join(ETF, 'data', 'nav_all.json')
ev._NAV = None
snaps = ev.load_snapshots()
codes = json.load(open(os.path.join(ETF,'data','codes.json'),encoding='utf-8'))  # 现役主入口口径138只
td = ev.precompute_trend(snaps)
print(f'[轮动] 快照{len(snaps)}日 {snaps[0]["date"]}~{snaps[-1]["date"]} 池{len(codes)}只')
rot = {}
for mode, gap in [('sell',0), ('switch',0), ('switch',10), ('switch',30)]:
    tag = mode if mode=='sell' else f'{mode}+{gap}'
    r = replay(snaps, td, codes, mode=mode, gap=gap, cost_bps=0, premium=5.0)
    rot[tag] = r
    print(f'  [{tag:>10}] 累计{r["cumulative"]:>8}% 回撤{r["mdd"]:>7}% 轮次{r["rounds"]:>4} 主动切{r["switches"]:>3} 胜率{r["winRate"]:>5}% 均持{r["avgDays"]}日')
res['轮动策略'] = rot

# ============ 2. 动量轮动 (现役引擎 + 主动切换 monkeypatch) ============
sys.path.insert(0, os.path.join(MOM, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from signal_engine import SignalEngine

orig_check = SignalEngine.check_exits
SWITCH = {'gap': None}

def patched_check(self, code, date, dm, ie, position, rank_map):
    trig, why = orig_check(self, code, date, dm, ie, position, rank_map)
    if trig or SWITCH['gap'] is None:
        return trig, why
    # 评分超越切换: 找当日评分最高且过绝对动量的候选, 若高于持仓分>=gap则切换
    hold_score = rank_map.get(code, {}).get('score', 0)
    best_code, best_score = None, -1
    for c, x in rank_map.items():
        if c == code:
            continue
        if x['score'] > best_score:
            best_code, best_score = c, x['score']
    if best_code and best_score - hold_score >= SWITCH['gap']:
        return True, [f'主动切换:{best_code}评分{best_score:.0f}>持仓{hold_score:.0f}+{SWITCH["gap"]}']
    return False, why

SignalEngine.check_exits = patched_check

def run_mom(gap):
    SWITCH['gap'] = gap
    cfg = load_config()
    cfg['data']['start_date'] = '2025-01-02'
    cfg['data']['end_date'] = None
    cfg['premium_filter']['enabled'] = True
    BacktestEngine._write_csv = lambda self: None
    bt = BacktestEngine(cfg); bt.run()
    eq0 = bt.daily_positions[0]['equity']; eq1 = bt.daily_positions[-1]['equity']
    peak = eq0; mdd = 0.0
    for d in bt.daily_positions:
        peak = max(peak, d['equity']); mdd = min(mdd, d['equity']/peak - 1)
    trades = [t for t in bt.trades if t['result'] == 'OK' and t['action'] == 'BUY_STOCK']
    switches = sum(1 for t in bt.trades if '主动切换' in (t.get('detail') or ''))
    return {'cumulative': round((eq1/eq0-1)*100,1), 'mdd': round(mdd*100,1),
            'rounds': len(trades), 'switches': switches,
            'days': len(bt.daily_positions)}

mom = {}
for tag, gap in [('sell', None), ('switch', 0), ('switch+10', 10), ('switch+30', 30)]:
    r = run_mom(gap)
    mom[tag] = r
    print(f'  [动量 {tag:>10}] 累计{r["cumulative"]:>8}% 回撤{r["mdd"]:>7}% 买入{r["rounds"]:>4}笔 主动切{r["switches"]:>3} {r["days"]}日')
res['动量轮动'] = mom

SWITCH['gap'] = None
json.dump(res, open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
print('[saved]', OUT)
