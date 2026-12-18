#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""复核「基准 + T日收盘（前视理想）」缓存（只读，不写数据）。

2026-12-18 起，参考备用档由「基准+拦截+连续2日版」整体替换为
「基准 + T日收盘（前视理想）」：基准策略（run10拦截）不变，唯一差异是
买入价取信号日 T 日收盘价（假设约 14:55 出信号即按收盘价成交，含前视，
仅作理论上限参考、不可实盘），无高开过滤、无排名卖出。

该档已并入 engine_v2.py 的 main()：与基准版/高开版用**同一份
names / snaps / trend_data** 一次生成 replay_tclose_cache.json，
CI 7 步流水线第 1 步（engine_v2）与本地「一键更新.bat」都会自动产出，
不再需要单独运行本脚本来生成缓存。

本脚本保留为独立复核工具：验证引擎生成的 tclose 缓存
  1) lastDate 与基准版一致（未落后）
  2) buyPxMode=T_close、rankExitNeed=0（差异仅来自买入价来源）
  3) 首笔买入前曲线与基准版重合（信号/卖出逻辑完全一致）
  4) 关键字段完整（eqWeight / holding）
不修改任何文件。若要重算缓存，直接跑 engine_v2.py。
"""
import os, json, sys
BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)


def main():
    tc = json.load(open(os.path.join(DATA, 'replay_tclose_cache.json'), encoding='utf-8'))
    base = json.load(open(os.path.join(DATA, 'replay_cache.json'), encoding='utf-8'))
    ok = True
    # [1] 日期一致
    same_date = tc['lastDate'] == base['lastDate']
    print(f'[1] 日期: tclose={tc["lastDate"]} 基准={base["lastDate"]} '
          f'{"OK" if same_date else "不一致(缓存落后)"}')
    ok &= same_date
    # [2] 买入模式=T_close 且无排名卖出
    mode_ok = tc.get('buyPxMode') == 'T_close' and not tc.get('rankExitNeed', 0)
    print(f'[2] 规则: buyPxMode={tc.get("buyPxMode")} rankExitNeed={tc.get("rankExitNeed", 0)} '
          f'{"OK" if mode_ok else "异常"}')
    ok &= mode_ok
    # [3] 首笔买入前, tclose 曲线与基准逐点重合(差异仅来自买入价)
    tcurve = {p['date']: p['eq'] for p in tc['curve']}
    bcurve = {p['date']: p['eq'] for p in base['curve']}
    buys = sorted(t['buy'] for t in (tc.get('trades') or []) if t.get('buy'))
    first_buy = buys[0] if buys else None
    if first_buy:
        before = [d for d in tcurve if d < first_buy and d in bcurve]
        drift = sum(1 for d in before if tcurve[d] != bcurve[d])
        # 首笔买入当日及之前的曲线应一致(买入价差从买入次日起才体现)
        print(f'[3] 首笔买入日 {first_buy} 之前对齐 {len(before)} 日, '
              f'与基准不一致 {drift} 处 {"OK" if drift == 0 else "警告"}')
        ok &= (drift == 0)
    else:
        print('[3] 无买入记录, 跳过对齐复核')
    # [4] eqWeight 完整
    eq_ok = len(tc.get('eqWeight') or []) >= len(tc['curve']) - 1
    print(f'[4] 等权曲线: {len(tc.get("eqWeight") or [])}点 '
          f'{"OK" if eq_ok else "异常"}')
    ok &= eq_ok
    # [5] 当前持仓/待买
    h = tc.get('holding') or {}
    print(f'[5] 当前持仓: {h.get("code")} {h.get("name")} '
          f'买入{h.get("buy")}@{h.get("buy_px")} 信号日{h.get("sigDate")}')
    print(f'\n[复核] {"全部通过" if ok else "存在异常, 请检查"} | '
          f'tclose 累计{tc["cumulative"]}% 回撤{tc["maxDrawdown"]}% | '
          f'T日收盘买(前视理想,不可实盘) | 要重算缓存请运行 engine_v2.py')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
