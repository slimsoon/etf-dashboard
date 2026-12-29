#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RPS轮动买卖信号实时判定（只读展示层，不改执行口径、不动回测）。

复用现役 engine_v2 的 RPS 截面 / 趋势分 / 净值溢价口径：
- 买入：RPS20>95、RPS60>80、连续3日进RPS20前5、趋势分最高（溢价>5%剔除后顺延）
- 卖出：三段式(固定止损-8% / 浮盈<5%收盘peak回撤6%守本 / 浮盈≥5%收盘peak回撤4%锁利) 或 收盘价跌破MA20
  （2026-12-20 用户拍板切换现役；peak用最高收盘价，不用盘中high）
- 切换：卖出后才切换，持仓期间不另起买点

输出 data/rotation_live_signals.json，不写任何回测缓存。
"""
import os, sys, json, time
from datetime import datetime, timezone, timedelta

# 统一北京时间(UTC+8): 云端UTC runner需显式转, 与A股时段一致
BJ_TZ = timezone(timedelta(hours=8))

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import engine_v2 as EV
import unified_snaps as US
import build_rps as BR  # 复用 fetch_iopv：实时 IOPV 溢价闸门（2026-12-21 用户拍板）

OUT = os.path.join(EV.DATA, 'rotation_live_signals.json')


def _live_premium_map(codes):
    """实时 IOPV 溢价 {code: prem%}（现价/IOPV-1，盘中每15秒更新）。
    抓取失败或某只无 IOPV 字段时该 code 不写入，调用方回退单位净值口径。
    """
    try:
        raw = BR.fetch_iopv(codes)
    except Exception as e:
        print('  [rotation_live] IOPV 抓取失败, 回退单位净值:', e)
        return {}
    out = {}
    for c, v in raw.items():
        prem = v.get('prem')
        if prem is not None:
            out[c] = prem
    print('  [rotation_live] IOPV 溢价有效 %d/%d 只' % (len(out), len(codes)))
    return out


def _names():
    p = os.path.join(EV.DATA, 'etf_names_verified.json')
    try:
        d = json.load(open(p, encoding='utf-8'))
        return {r['code']: r.get('tencent') or r.get('name') or r['code'] for r in d['rows']}
    except Exception:
        return {}


def _dist_below(cur, thr):
    """还需下跌多少百分比才跌破阈值。"""
    if not cur or cur <= 0 or thr is None:
        return None
    return max(0.0, (cur - thr) / cur * 100)


def _pct(v):
    return '净值缺失' if v is None else '%+.2f%%' % v


def _lead_days_and_runup(snaps, codes, top5, trend, target):
    """给截面第一补两个追高观察指标（只读，不改判定）：
    leadDays = 连续多少个交易日它是「合格候选里趋势分第一」（与切换选股同口径：
               RPS20>95、RPS60>80、连续3日进前5、溢价>5%剔除后顺延）；
    runup10  = 前10日涨幅 = 末日收盘 / 10个交易日前收盘 − 1（固定10日窗口，与连榜天数无关；
              2026-12-12 由20日改为10日：长历史验证显示前10日涨幅是双策略唯一显著的负向因子）；
    两者独立：连榜看强势持续多久，runup 看价格已兑现多少。
    """
    lead = 0
    for i in range(len(snaps) - 1, -1, -1):
        snap = snaps[i]
        q = []
        for c in codes:
            rv = snap['rps'].get(c, {})
            if rv.get('20', 0) > 95 and rv.get('60', 0) > 80:
                s5 = 0
                for j in range(i, -1, -1):
                    if c in top5[j]: s5 += 1
                    else: break
                if s5 >= 3:
                    pp = EV.nav_premium(c, snap['date'], snap['px'].get(c))
                    if pp is not None and pp > EV.PREMIUM_THRESHOLD:
                        continue
                    q.append((c, trend[i].get(c, 0)))
        q.sort(key=lambda x: (-x[1], x[0]))
        if q and q[0][0] == target:
            lead += 1
        else:
            break
    runup = None
    if len(snaps) >= 11:
        p1 = snaps[-1]['px'].get(target)
        p0 = snaps[-11]['px'].get(target)  # 10个交易日前（原 -21 为20日）
        if p0 and p1 and p0 > 0:
            runup = round((p1 / p0 - 1) * 100, 2)
    return lead, runup


def main():
    # 2026-12-15 统一数据源: 改用看板同源截面(113池)+统一趋势分,
    # 与历史日报归档/实时区 rankings 单一数据源, 杜绝两套池子算分歧。
    # 2026-12-29 修复: 截面源与 engine_v2 回放缓存统一改用 LONG_CACHE(kline_long.json)。
    #   盘中 kline_cache 仅部分标的先更新(12-29 只有40/113), 日期轴会滞后1天,
    #   导致 date 标签=12-28 而 replay_cache.pending 已是12-29 截面, 首尾不一致。
    #   kline_long 与 replay 同源, 保证判定卡日期/价格/买卖结论同一截面。
    rp_path = EV.REPLAY_CACHE
    rp = json.load(open(rp_path, encoding='utf-8')) if os.path.exists(rp_path) else {}
    _klong = json.load(open(EV.LONG_CACHE, encoding='utf-8')) if os.path.exists(EV.LONG_CACHE) else None
    snaps = US.build_snapshots(klines=_klong) if _klong else US.build_snapshots()
    names = _names()
    last = snaps[-1] if snaps else None
    date = last['date'] if last else ''
    rp_date = rp.get('lastDate') or (rp.get('pending') or {}).get('signalDate') or ''
    if rp_date and rp_date > date:
        date = rp_date  # 兜底: 标签不得落后于回放截面
    if not last:
        print('[rotation_live] 无 RPS 截面，跳过')
        return

    # 与看板归档同源同口径：top5/top10/趋势分（统一模块，当日掉出前10不重置历史连续）
    top5, _top10, _order, trend = US.precompute_trend(snaps)
    codes = list(last['rps'].keys())

    # 2026-12-21 用户拍板: 实时溢价闸门改用 IOPV(现价/IOPV-1) 替代滞后单位净值。
    # IOPV 盘中实时、更准；缺失则回退 EV.nav_premium(单位净值)。仅展示/判定层, 不动回测。
    iopv_prem = _live_premium_map(codes)

    RUN10_LIMIT = 15.0  # 2026-12-12 用户拍板落地: 前10日涨幅>15% 信号作废(两版同口径)
    result = {
        'date': date,
        'generatedAt': datetime.now(BJ_TZ).strftime('%Y-%m-%d %H:%M:%S'),
        'holding': None, 'buy': None, 'sells': [], 'anyTriggered': False,
        'params': {
            'r20Min': 95, 'r60Min': 80, 'streak5': 3,
            'premium': EV.PREMIUM_THRESHOLD,
            'ddLimit': 6.0, 'maPeriod': 20,
            'exitMode': 'b_stage',
            'stopLoss': -8.0, 'guardGain': 5.0, 'guardDD': 6.0, 'lockDD': 4.0,
            'switch': '卖出后才切换',
            'run10Limit': RUN10_LIMIT,
        },
    }

    # ===== 当前持仓 + 卖出条件实时判定 =====
    H = rp.get('holding')
    holding_code = H.get('code') if H else None
    if holding_code and holding_code != 'CASH':
        code = holding_code
        hname = names.get(code, H.get('name', code))
        buy_date = H.get('buy', '')
        start_i = next((i for i, s in enumerate(snaps) if s['date'] == buy_date), 0)
        buy_px = H.get('buy_px') or 0
        # 与 engine_v2(b_stage) 一致：峰值取持仓期内最高收盘价(不用盘中high)，回撤按今日收盘价
        peak = max([buy_px] + [snaps[j].get('px', {}).get(code, 0)
                               for j in range(start_i, len(snaps))])
        cur = last['px'].get(code)
        ma20 = last['ma20'].get(code)
        ret = (cur / buy_px - 1) * 100 if buy_px and cur else 0.0
        dd = (peak - cur) / peak * 100 if peak and cur else 0.0
        gain = (peak / buy_px - 1) * 100 if buy_px and peak else 0.0
        can_sell = EV.is_t0(code, hname) or (len(snaps) - 1 > start_i)

        # 三段式: 固定止损-8% / 浮盈<5%收盘peak回撤≥6%守本 / 浮盈≥5%收盘peak回撤≥4%锁利
        trig_stop = bool(can_sell and cur and buy_px and ret <= -8.0)
        trig_guard = bool(can_sell and peak > 0 and cur and gain < 5.0 and dd >= 6.0)
        trig_lock = bool(can_sell and peak > 0 and cur and gain >= 5.0 and dd >= 4.0)
        trig_ma = bool(can_sell and ma20 is not None and cur and cur < ma20)
        dist_ma = _dist_below(cur, ma20)

        result['holding'] = {
            'code': code, 'name': hname, 'buy': buy_date,
            'buyPx': round(buy_px, 4), 'lastPx': cur,
            'peak': round(peak, 4), 'retPct': round(ret, 2),
            'ddPct': round(dd, 2), 'peakGainPct': round(gain, 2),
            'ma20': round(ma20, 4) if ma20 else None,
            't0': bool(EV.is_t0(code, hname)), 'canSell': can_sell,
        }

        def _t_lock_text():
            if not can_sell:
                return 'T+1买入当日不可卖（T+0除外）'
            if gain < 5.0:
                return '未到守利档：浮盈还差 %.2f%% 到 5%%' % (5.0 - gain)
            if trig_lock:
                return '已触发（浮盈≥5%%, 收盘回撤≥4%%）'
            return '还需回落 %.2f%% 到 -4%%（峰值 %.3f）' % (max(0.0, 4.0 - dd), peak)

        result['sells'] = [
            {'id': '固定止损-8%', 'name': '固定止损 ≤ -8%', 'switched': True,
             'streak': 0, 'need': 0, 'triggered': trig_stop,
             'distPct': round(max(0.0, ret + 8.0), 2),
             'cur': '收益 %+.2f%%' % ret, 'thr': '≤ -8%',
             'distText': ('已触发（收益≤-8%）' if trig_stop else
                          ('T+1买入当日不可卖（T+0除外）' if not can_sell else
                           '还需跌 %.2f%% 到 -8%%' % max(0.0, ret + 8.0)))},
            {'id': '守本6%', 'name': '浮盈<5%：收盘peak回撤 ≥ 6%', 'switched': True,
             'streak': 0, 'need': 0, 'triggered': trig_guard,
             'distPct': round(max(0.0, 6.0 - dd), 2),
             'cur': '浮盈 %+.1f%% / 回撤 %.2f%%' % (gain, dd), 'thr': '浮盈<5% 且 回撤≥6%',
             'distText': ('已触发（守本）' if trig_guard else
                          ('T+1买入当日不可卖（T+0除外）' if not can_sell else
                           (('已进守利档(浮盈≥5%)，本条不适用' if gain >= 5.0 else
                            '还需回落 %.2f%% 到 -6%%（峰值 %.3f）' % (max(0.0, 6.0 - dd), peak)))))},
            {'id': '锁利4%', 'name': '浮盈≥5%：收盘peak回撤 ≥ 4%', 'switched': True,
             'streak': 0, 'need': 0, 'triggered': trig_lock,
             'distPct': round(max(0.0, 4.0 - dd), 2),
             'cur': '浮盈 %+.1f%% / 回撤 %.2f%%' % (gain, dd), 'thr': '浮盈≥5% 且 回撤≥4%',
             'distText': _t_lock_text()},
            {'id': '跌破MA20', 'name': '收盘价 < MA20', 'switched': True,
             'streak': 0, 'need': 0, 'triggered': trig_ma,
             'distPct': round(dist_ma, 2) if dist_ma is not None else None,
             'cur': ('%.3f' % cur if cur else '-'),
             'thr': ('MA20=%.4f' % ma20 if ma20 else 'MA20缺失'),
             'distText': ('已跌破 MA20' if trig_ma else
                          ('T+1买入当日不可卖（T+0除外）' if not can_sell else
                           ('还需跌 %.2f%% 破 MA20' % dist_ma if dist_ma is not None else 'MA20缺失')))},
        ]
        result['anyTriggered'] = any(s['triggered'] for s in result['sells'])

    # ===== 买入条件实时判定 =====
    # 与 engine_v2.build_replay 同一截面筛选：RPS20>95 / RPS60>80 / 连续3日进前5
    qualified = []
    for c in codes:
        rv = last['rps'].get(c, {})
        if rv.get('20', 0) <= 95 or rv.get('60', 0) <= 80:
            continue
        st5 = 0
        for j in range(len(snaps) - 1, -1, -1):
            if c in top5[j]:
                st5 += 1
            else:
                break
        if st5 >= 3:
            qualified.append((c, trend[-1].get(c, 0), st5, rv))
    qualified.sort(key=lambda x: (-x[1], x[0]))

    # 溢价>5% 剔除后顺延。2026-12-21 起: 优先实时 IOPV(现价/IOPV-1), 缺失回退单位净值。
    # 与买入信号归档当日口径一致; 回测仍用单位净值(无历史 IOPV), 判定层不影响回测。
    final = []
    prem_map = {}       # code -> 溢价%(用于闸门)
    prem_src_map = {}   # code -> 'IOPV' / '净值' (展示来源)
    filtered = []
    for c, score, st5, rv in qualified:
        if c in iopv_prem:
            pp = iopv_prem[c]
            src = 'IOPV'
        else:
            pp = EV.nav_premium(c, date, last['px'].get(c))
            src = '净值'
        prem_map[c] = pp
        prem_src_map[c] = src
        if pp is not None and pp > EV.PREMIUM_THRESHOLD:
            filtered.append({'code': c, 'name': names.get(c, c), 'premium': round(pp, 2), 'src': src})
            continue
        final.append((c, score, st5, rv, pp))
    selected = final[0] if final else None

    P = rp.get('pending')
    if P and P.get('code'):
        bcode = P['code']
        bname = P.get('name') or names.get(bcode, bcode)
        r20 = P.get('sigR20') or 0
        r60 = P.get('sigR60') or 0
        st5 = P.get('sigStreak5') or 0
        score = P.get('sigScore') or 0
        pp = prem_map.get(bcode)
        prem_src = prem_src_map.get(bcode, '净值')
        is_pending = True
        verdict = '待买入 · 下一交易日开盘执行（T+1）'
    elif selected:
        bcode, score, st5, rv, pp = selected
        prem_src = prem_src_map.get(bcode, '净值')
        bname = names.get(bcode, bcode)
        r20, r60 = rv.get('20', 0), rv.get('60', 0)
        is_pending = False
        verdict = ('无新买入信号 · 当前持仓，卖出后才切换' if holding_code and holding_code != 'CASH'
                   else '预判待买入 · 收盘确认后下一交易日开盘执行')
    else:
        bcode, bname, r20, r60, st5, score, pp = None, '', 0, 0, 0, 0, None
        prem_src = None
        is_pending = False
        verdict = '无合格买入候选'

    # 追高观察指标：对当前锁定的买入标的统一计算（pending / 截面第一 两分支一致）
    lead_days, runup10 = (_lead_days_and_runup(snaps, codes, top5, trend, bcode)
                          if bcode else (0, None))
    rank = 1 if bcode else None
    run10_blocked = bool(runup10 is not None and runup10 > RUN10_LIMIT)
    checks = []
    if bcode:
        checks = [
            {'k': 'RPS20 > 95', 'pass': r20 > 95, 'cur': '%.1f' % r20, 'thr': '>95'},
            {'k': 'RPS60 > 80', 'pass': r60 > 80, 'cur': '%.1f' % r60, 'thr': '>80'},
            {'k': '连续3日进RPS20前5', 'pass': st5 >= 3, 'cur': '%d天' % st5, 'thr': '≥3天'},
            {'k': '趋势分最高 / 溢价顺延', 'pass': bool(selected and selected[0] == bcode),
             'cur': ('第%d名 · 分%.1f' % (rank, score)), 'thr': '第1名'},
            {'k': '溢价 ≤ %.0f%%（%s）' % (EV.PREMIUM_THRESHOLD, prem_src or '净值'),
             'pass': pp is None or pp <= EV.PREMIUM_THRESHOLD,
             'cur': _pct(pp), 'thr': '≤%.0f%%' % EV.PREMIUM_THRESHOLD},
            {'k': '前10日涨幅 ≤ %.0f%%(防追高)' % RUN10_LIMIT,
             'pass': not run10_blocked,
             'cur': ('%+.2f%%' % runup10 if runup10 is not None else '缺失'),
             'thr': '≤%.0f%%' % RUN10_LIMIT},
            {'k': '执行时点', 'pass': True,
             'cur': 'T+1开盘' if is_pending else '待收盘确认', 'thr': 'T日确认→T+1开盘'},
        ]
    if run10_blocked and not is_pending:
        verdict = '前10日涨幅 %.2f%% > %.0f%% · 信号作废（保持空仓、不顺延）' % (runup10, RUN10_LIMIT)

    result['buy'] = {
        'code': bcode, 'name': bname, 'rank': rank,
        'r20': round(r20, 1), 'r60': round(r60, 1), 'streak5': st5,
        'score': round(score, 1), 'premium': round(pp, 2) if pp is not None else None,
        'premiumSrc': prem_src or '净值',  # 2026-12-21: IOPV(实时) / 净值(回退)
        'leadDays': lead_days, 'runup10': runup10,
        'run10Blocked': run10_blocked, 'run10Limit': RUN10_LIMIT,
        'allPass': all(c['pass'] for c in checks) if checks else False,
        'isPending': is_pending, 'isHolding': bool(holding_code and holding_code != 'CASH'),
        'verdict': verdict, 'checks': checks,
        'filtered': filtered,
    }

    json.dump(result, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[rotation_live] 写出', OUT)
    print('  日期', date, '| 持仓', holding_code or 'CASH',
          '| 截面第一', bcode, '| 卖出触发', result['anyTriggered'])
    for s in result['sells']:
        print('   %s %-22s 触发=%s 距%s%%' % (s['id'], s['name'], s['triggered'], s['distPct']))


if __name__ == '__main__':
    main()
