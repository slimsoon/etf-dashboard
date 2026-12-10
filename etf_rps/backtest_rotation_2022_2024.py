#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轮动策略(RPS) 2022-2024 历史隔离回测。

口径：以"现在ETF池"为基准，但每天只用当天已上市(有K线)的ETF算RPS截面/趋势分/排名
      → 天然动态池，未上市的自动缺席。数据源=本地通达信 fix_split 历史K线。
      高溢价过滤在2022-2024自动关闭(nav无该段数据)。
不写任何现役文件：RPS快照/replay/净值路径全部重定向到 results_hist/。
"""
import os, sys, json, copy, math

ROOT = os.path.dirname(os.path.abspath(__file__))
MOM = os.path.normpath(os.path.join(ROOT, '..', 'etf_momentum_rotation'))
HIST = os.path.join(MOM, 'results_hist')
os.makedirs(HIST, exist_ok=True)
KL_PATH = os.path.join(HIST, 'kline_tdx_2022_2024.json')

sys.path.insert(0, ROOT)
import engine_v2 as ev

# ---- 重定向所有输出路径(隔离) ----
ev.HIST_RPS = os.path.join(HIST, 'rps_snapshot_2022_2024.json')
ev.REPLAY_CACHE = os.path.join(HIST, 'replay_rot_2022_2024.json')
ev.REPLAY_GAP_CACHE = os.path.join(HIST, 'replay_rot_gap_2022_2024.json')
ev.NAV_CACHE = os.path.join(HIST, '_no_nav.json')   # 不存在 -> 溢价过滤返回None自动关闭
ev._NAV = {}                                        # 强制空，避免任何残留

# ---- 加载历史K线(已fix_split) ----
kl = json.load(open(KL_PATH, encoding='utf-8'))
codes = sorted(kl.keys())
# 名称表
names_raw = json.load(open(os.path.join(ROOT, 'data', 'etf_names_verified.json'), encoding='utf-8'))
names = {r['code']: r['tencent'] for r in names_raw['rows']}
print(f'[data] K线 {len(codes)}只, 覆盖 {min(v[0]["d"] for v in kl.values() if v)} -> '
      f'{max(v[-1]["d"] for v in kl.values() if v)}')

# ---- 注入sys.argv让calc_daily_rps从2022起、跑满全历史 ----
_argv = sys.argv[:]
sys.argv = [sys.argv[0], '--start=2022-01-01', '--days=1000']
try:
    snaps = ev.calc_daily_rps(kl, codes)
finally:
    sys.argv = _argv
if not snaps:
    print('[ERR] 快照为空'); sys.exit(1)
print(f'[rps] 快照 {len(snaps)}天: {snaps[0]["date"]} -> {snaps[-1]["date"]}')

# 每天有效池数量(抽样)
for idx in [0, 60, 250, len(snaps)//2, len(snaps)-1]:
    s = snaps[idx]
    print(f'  {s["date"]}: 当日有RPS的ETF={len(s["rps"])}只')

trend_data = ev.precompute_trend(snaps)

def stats(result, label):
    eq = result['curve']
    rets = [eq[i]['eq']/eq[i-1]['eq'] - 1 for i in range(1, len(eq)) if eq[i-1]['eq'] > 0]
    cum = (eq[-1]['eq'] - 1) * 100
    peak = 1.0; mdd = 0.0
    for p in eq:
        peak = max(peak, p['eq']); mdd = min(mdd, p['eq']/peak - 1)
    mu = sum(rets)/len(rets) if rets else 0
    sd = math.sqrt(sum((r-mu)**2 for r in rets)/len(rets)) if len(rets) > 1 else 0
    sharpe = (mu*252 - 0.02)/(sd*math.sqrt(252)) if sd > 0 else 0  # 与动量口径一致: rf=2%,年化252
    # 分年度(按年末净值/上年末净值)
    yearly = {}
    ye = {}  # year -> last eq
    for p in eq:
        ye[p['date'][:4]] = p['eq']
    prev = 1.0
    for y in sorted(ye):
        yearly[y] = round((ye[y]/prev - 1)*100, 2)
        prev = ye[y]
    print(f'\n=== {label} ===')
    print(f'累计{cum:.2f}%  回撤{mdd*100:.2f}%  夏普{sharpe:.3f}  '
          f'轮次{result["rounds"]}  胜率{result["winRate"]}%  切换{result["switchCount"]}  '
          f'溢价剔除{len(result["premiumFiltered"])}  高开规避{len(result["skippedGaps"])}')
    print('分年度:', yearly)
    return {'label':label,'cum':round(cum,2),'mdd':round(mdd*100,2),'sharpe':round(sharpe,3),
            'rounds':result['rounds'],'winRate':result['winRate'],'yearly':yearly}

# ---- 基准回放 ----
base = ev.build_replay(snaps, names, codes, gap_limit=0, save=False, trend_data=trend_data)
s1 = stats(base, '轮动策略 基准(2022-2024)')

# ---- 高开1%版 ----
gap = ev.build_replay(snaps, names, codes, gap_limit=ev.GAP_LIMIT, save=False, trend_data=trend_data)
s2 = stats(gap, '轮动策略 高开1%版(2022-2024)')

out = {
    'note': '以现役ETF池为基准,每日仅用当天已上市ETF算RPS截面/趋势分/排名(动态池);'
            '数据源通达信fix_split;2022-2024溢价过滤关闭(无净值);未写任何现役文件',
    'codes': len(codes),
    'snapshots': len(snaps),
    'date_range': [snaps[0]['date'], snaps[-1]['date']],
    'base': s1, 'gap': s2,
    'base_trades': base['trades'][:5],
    'gap_trades': gap['trades'][:5],
}
json.dump(out, open(os.path.join(HIST, 'rotation_2022_2024_result.json'), 'w', encoding='utf-8'),
          ensure_ascii=False, indent=1)
print('\n[saved]', os.path.join(HIST, 'rotation_2022_2024_result.json'))
