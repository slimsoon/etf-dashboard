# -*- coding: utf-8 -*-
"""独立复核尾盘买 0% 结果: 不复用汇总数字, 从逐笔交易与逐日净值反推"""
import json, sys
sys.path.insert(0, '.')

# 只加载 experiment_timing.py 的函数定义部分(跳过顶层实验输出)
src = open('experiment_timing.py', encoding='utf-8').read()
cut = src.index("print(f'{\"方案\"")
ns = {}
exec(src[:cut], ns)
replay = ns['replay']
snaps = ns['snaps']

r = replay('same_close')   # 尾盘买
o = replay('next_open')    # 开盘买

print('=== 复核1: 逐笔 ret 是否与 卖价/买价 一致 ===')
bad = 0
for t in r['trades']:
    if t.get('sell_px') and t.get('buy_px'):
        calc = (t['sell_px'] / t['buy_px'] - 1) * 100
        if abs(calc - t['ret']) > 0.02:
            bad += 1
            if bad <= 5:
                print(f"  不符: {t['code']} 记录{t['ret']}% 实算{calc:.2f}%")
print(f'  尾盘版 {len(r["trades"])} 笔, 不符 {bad} 笔')

print()
print('=== 复核2: 逐日收益连乘是否回到期末净值 ===')
curve = r['eq_curve']
prod = 1.0
for i in range(1, len(curve)):
    prod *= curve[i]['eq'] / curve[i-1]['eq']
print(f'  逐日连乘: {prod:.4f} | 曲线末值: {curve[-1]["eq"]:.4f} | 报告净值: {1+r["cum"]/100:.4f}')
print(f'  首日: {curve[0]["date"]} eq={curve[0]["eq"]} | 末日: {curve[-1]["date"]} eq={curve[-1]["eq"]}')

print()
print('=== 复核3: 同标的同信号, 换入场价的收益差(核心归因) ===')
# 原版: sigDate -> 买入价(T+1开盘)
orig_map = {}
for t in o['trades']:
    if t.get('sigDate'):
        orig_map[t['sigDate']] = (t['code'], t['buy_px'])
# 尾盘版: 同 sigDate 用原版入场价, 卖出价不变, 重算收益
diffs = []
for t in r['trades']:
    sd = t.get('sigDate')
    if sd in orig_map and orig_map[sd][0] == t['code'] and t.get('sell_px'):
        alt_buy = orig_map[sd][1]
        alt_ret = (t['sell_px'] / alt_buy - 1) * 100
        diffs.append((sd, t['code'], t['buy_px'], alt_buy, t['ret'], alt_ret, t['ret'] - alt_ret))
print(f'  可比笔数: {len(diffs)}')
if diffs:
    ds = [x[6] for x in diffs]
    print(f'  尾盘收益 - 假设开盘买收益: 平均{sum(ds)/len(ds):+.2f}个百分点, 合计{sum(ds):+.1f}个百分点')
    print('  拖累最大8笔(尾盘版买价 vs 原版买价):')
    for x in sorted(diffs, key=lambda y: y[6])[:8]:
        print(f'    {x[0]} {x[1]} 尾盘买{x[2]:.3f} 开盘买{x[3]:.3f} | '
              f'尾盘{x[4]:+.1f}% vs 开盘假设{x[5]:+.1f}% 差{x[6]:+.1f}pct')

print()
print('=== 复核4: 尾盘版亏损TOP10 ===')
for t in sorted(r['trades'], key=lambda x: x.get('ret', 0))[:10]:
    print(f"  {t['code']} {t['name'][:8]:<9} 买{t['buy']}@{t['buy_px']} 卖{t.get('end')}@{t.get('sell_px')} "
          f"{t.get('ret'):+.1f}% 信号{t.get('sigDate')} 持有{t.get('days')}日 {t.get('reason')}")

print()
print('=== 复核5: 当日卖当日买(同标的)是否重复计数 ===')
same_day = [(t['buy'], t['code']) for t in r['trades']
            if t.get('end') and t.get('sigDate') == t['buy'] and t['buy'] in
            [u.get('end') for u in r['trades'] if u['code'] == t['code']]]
print(f'  疑似同日卖同日买同标的: {len(same_day)} 笔', same_day[:5])

print()
print('=== 复核6: 收益差异全貌 ===')
print(f'  原版  : 累计{o["cum"]}% 净值{1+o["cum"]/100:.4f} 轮次{o["rounds"]} 胜率{o["win"]}% 最差{o["worst"]}%')
print(f'  尾盘版: 累计{r["cum"]}% 净值{1+r["cum"]/100:.4f} 轮次{r["rounds"]} 胜率{r["win"]}% 最差{r["worst"]}%')
print(f'  原版单笔平均: {sum(t.get("ret",0) for t in o["trades"])/len(o["trades"]):+.2f}%')
print(f'  尾盘单笔平均: {sum(t.get("ret",0) for t in r["trades"])/len(r["trades"]):+.2f}%')
