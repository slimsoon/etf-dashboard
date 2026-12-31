#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""买卖信号实时判定（仅展示层预判，不改执行口径、不动回测引擎）。

复用现役 DataManager / IndicatorEngine / PremiumFilter，口径与回测 100% 一致。
- 买入：末日截面第一 + 入场6条检查（评分≥75、5项绝对动量、溢价≤5%）
  （2026-12-31 用户拍板: 实时判定层溢价闸门用实时 IOPV 现价/IOPV−1, 避免单位净值 T-1 滞后产生伪溢价;
   回测引擎仍用单位净值, 无历史 IOPV 存档, 不动回测口径）
- 卖出：趋势1-5连续2日 + 三段式风控(固定止损-8% / 浮盈<5%收盘peak回撤6%守本 / 浮盈≥5%收盘peak回撤4%锁利)
  （2026-12-20 用户拍板: 风控7替换为三段式, 风控6固定止损保留为兜底, 与 signal_engine b_stage 一致）
输出 data/live_signals.json 供看板展示。只读，不写任何回测CSV。
"""
import os, sys, json, csv, time
from datetime import datetime, timezone, timedelta

# 统一北京时间(UTC+8): 云端UTC runner需显式转, 与A股时段一致
BJ_TZ = timezone(timedelta(hours=8))

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import load_config, abs_path
from data_manager import DataManager
from indicator_engine import IndicatorEngine
from premium_filter import PremiumFilter

ROOT = os.path.normpath(os.path.join(HERE, '..'))
RPS_DATA = os.path.normpath(os.path.join(ROOT, '..', 'etf_rps', 'data'))
MOM_RESULTS = os.path.join(ROOT, 'results')
# 2026-12-14: 现役主策略=高开+拦截版，实时判定的"持仓"改读高开版回测产出(results_gap1)，
# 使持仓代码/建仓价/成本与看板"现役高开+拦截版"一致。截面排名仍读基准版(results)，两版排名本就相同。
MOM_GAP_RESULTS = os.path.join(ROOT, 'results_gap1')
OUT = os.path.join(RPS_DATA, 'live_signals.json')


def _live_iopv_premium(codes):
    """实时 IOPV 溢价 {code: 现价/IOPV-1(%)}（腾讯行情 qt.gtimg.cn, GBK）。
    抓取失败或无 IOPV 字段的标的留空，调用方回退单位净值口径。仅判定层，不动回测。
    """
    if not codes:
        return {}
    syms = [('sh' if c[0] == '5' else 'sz') + c for c in codes]
    out = {}
    try:
        import urllib.request
        req = urllib.request.Request('https://qt.gtimg.cn/q=' + ','.join(syms),
                                     headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read().decode('gbk', 'replace')
    except Exception as e:
        print('[live_signal] IOPV 抓取失败, 回退单位净值:', e)
        return out
    for line in raw.strip().split(';'):
        if '=' not in line or '"' not in line:
            continue
        v = line.split('"', 2)
        if len(v) < 2:
            continue
        f = v[1].split('~')
        if len(f) < 79:
            continue
        code = f[2]
        try:
            prem = float(f[77])  # 字段77 = IOPV溢价率%(现价/IOPV-1)
        except (ValueError, IndexError):
            prem = None
        if prem is None:
            try:
                px, iopv = float(f[3]), float(f[78])
                prem = (px / iopv - 1) * 100 if iopv > 0 else None
            except (ValueError, IndexError, ZeroDivisionError):
                prem = None
        if prem is not None:
            out[code] = prem
    print('[live_signal] IOPV 溢价有效 %d/%d 只' % (len(out), len(codes)))
    return out


def _names():
    p = os.path.join(RPS_DATA, 'etf_names_verified.json')
    d = json.load(open(p, encoding='utf-8'))
    return {r['code']: r.get('tencent') or r.get('name') or r['code'] for r in d['rows']}


def _ranking_map():
    """date -> {code: {rank,score,m1..m5,abs_ok}}，直接读回测已生成的排名（口径一致）。"""
    p = os.path.join(MOM_RESULTS, 'daily_ranking.csv')
    out = {}
    if not os.path.exists(p):
        return out
    with open(p, encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            out.setdefault(r['date'], {})[r['code']] = {
                'rank': int(r['rank']), 'score': float(r['score']),
                'm1': float(r['m1']), 'm2': float(r['m2']), 'm3': float(r['m3']),
                'm4': float(r['m4']), 'm5': float(r['m5']),
                'abs_ok': int(r.get('abs_ok', 0)),
            }
    return out


def _holding():
    """末日持仓 + 建仓信息，读现役高开+拦截版回测产出(results_gap1)。"""
    dp = os.path.join(MOM_GAP_RESULTS, 'daily_positions.csv')
    tp = os.path.join(MOM_GAP_RESULTS, 'trade_records.csv')
    last = None
    if os.path.exists(dp):
        with open(dp, encoding='utf-8-sig') as f:
            rows = list(csv.DictReader(f))
        if rows:
            last = rows[-1]
    buy_px, buy_date = None, None
    if last and last.get('code') and last['code'] != 'CASH':
        code = last['code']
        if os.path.exists(tp):
            with open(tp, encoding='utf-8-sig') as f:
                trs = list(csv.DictReader(f))
            for t in reversed(trs):
                if t.get('action') == 'BUY_STOCK' and t.get('code') == code and t.get('result') == 'OK':
                    buy_date = t.get('exec_date')
                    import re
                    m = re.search(r'px=([\d.]+)', t.get('detail', ''))
                    if m:
                        buy_px = float(m.group(1))
                    break
        return {'code': code, 'date': last['date'], 'equity': float(last.get('equity') or 0),
                'buyPx': buy_px, 'buyDate': buy_date, 'state': last.get('state', '')}
    return {'code': 'CASH', 'date': last['date'] if last else '', 'equity': float(last.get('equity') or 0) if last else 0,
            'buyPx': None, 'buyDate': None, 'state': 'CASH'}


def _dist_pct(cur, thr, higher_is_trigger):
    """距离触发百分比：返回还需变动多少%才触发(正数=还需, 0=已触发)。"""
    if cur is None or thr is None or thr == 0:
        return None
    if higher_is_trigger:  # 需 cur < thr: 还需下跌 (cur-thr)/cur
        return max(0.0, (cur - thr) / cur * 100)
    else:                  # 需 cur > thr: 还需上涨 (thr-cur)/cur
        return max(0.0, (thr - cur) / cur * 100)


def _lead_days_and_runup(rk, dates, target, dm=None):
    """给截面第一补两个追高观察指标（只读，不改判定）：
    leadDays = 连续多少个交易日它是「评分第一」（按 daily_ranking 的 rank==1，
               与动量切换选股同口径）；
    runup10  = 前10日涨幅 = 末日收盘/10交易日前收盘−1（固定10日窗口，2026-12-12
               由20日改为10日：长历史验证显示前10日涨幅是双策略唯一显著的负向因子）。
    两者独立：连榜看强势持续多久，runup 看价格已兑现多少。
    """
    lead = 0
    for d in reversed(dates):
        day = rk.get(d, {})
        top = min(day.items(), key=lambda kv: kv[1]['rank']) if day else None
        if top and top[0] == target and top[1]['rank'] == 1:
            lead += 1
        else:
            break
    runup = None
    if dm is not None and len(dates) >= 11:
        last_d, prev_d = dates[-1], dates[-11]
        b1, b0 = dm.bar(target, last_d), dm.bar(target, prev_d)
        if b0 and b1 and b0.get('c') and b1.get('c') and b0['c'] > 0:
            runup = round((b1['c'] / b0['c'] - 1) * 100, 2)
    if runup is None:
        for d in reversed(dates):
            v = rk.get(d, {}).get(target)
            if v is not None:
                runup = round(v['m1'] * 100, 2)  # 兜底：m1=20日涨幅(小数)
                break
    return lead, runup


def main():
    cfg = load_config()
    dm = DataManager(cfg)
    ie = IndicatorEngine(dm, cfg)
    pf = PremiumFilter(cfg, dm)
    names = _names()
    rk = _ranking_map()
    dates = dm.date_range()
    if not dates:
        print('[live_signal] 无交易日数据'); return
    last_date = dates[-1]
    H = _holding()
    ex = cfg['exit']; conds = ex['conditions']; need = ex['consecutive_days']
    N = cfg['indicators']['N']
    tt = ex['trailing_take_profit']

    result = {'date': last_date, 'generatedAt': datetime.now(BJ_TZ).strftime('%Y-%m-%d %H:%M:%S'),
              'holding': H, 'buy': None, 'sells': [], 'params': {
                  'need': need, 'stopLoss': ex['stop_loss'],
                  'trigGain': tt['trigger_gain'], 'drawdown': tt['drawdown'],
                  'exitMode': 'b_stage', 'guardDD': 0.06,
                  'scoreMin': cfg['entry']['min_score'],
                  'rankOut': conds['rank_out_of_top'], 'scoreBelow': conds['score_below'],
                  'premium': cfg['premium_filter']['threshold']}}

    # ===== 买入信号：末日截面第一 + 入场检查 =====
    last_rank = rk.get(last_date, {})
    top = sorted(last_rank.values(), key=lambda x: (-x['score'], -x['m1']))[0] if last_rank else None
    if top:
        # 找top对应code
        top_code = next(c for c, v in last_rank.items() if v is top)
        code = top_code
        ind = ie.calc(code, last_date)
        checks = []
        checks.append({'k': '评分≥%.0f' % cfg['entry']['min_score'],
                       'pass': top['score'] >= cfg['entry']['min_score'],
                       'cur': '%.1f' % top['score'], 'thr': '%.0f' % cfg['entry']['min_score']})
        e = cfg['entry']['absolute_momentum']
        am = [
            ('20日涨幅>0', ind and ind['m1'] > e['m1_20d_return_gt'], ind, '%+.1f%%' % ((ind['m1'] if ind else 0) * 100)),
            ('价格>MA20', ind and ind['price'] > ind['ma20'], ind, '%.4f>%.4f' % ((ind['price'] if ind else 0), (ind['ma20'] if ind else 0))),
            ('MA20>MA60', ind and ind['ma20'] > ind['ma60'], ind, '%.4f>%.4f' % ((ind['ma20'] if ind else 0), (ind['ma60'] if ind else 0))),
            ('价格>20日前MA20', ind and ind['price'] > ind['ma20_a'], ind, '%.4f>%.4f' % ((ind['price'] if ind else 0), (ind['ma20_a'] if ind else 0))),
            ('MA20>20日前MA60', ind and ind['ma20'] > ind['ma60_a'], ind, '%.4f>%.4f' % ((ind['ma20'] if ind else 0), (ind['ma60_a'] if ind else 0))),
        ]
        for name, ok, _, disp in am:
            checks.append({'k': name, 'pass': bool(ok), 'cur': disp, 'thr': '通过'})
        # 溢价闸门：实时判定层优先用 IOPV 现价/IOPV−1（2026-12-31 用户拍板），
        # 避免单位净值 T-1 滞后产生伪溢价；IOPV 缺失才回退 pf.premium(单位净值)。
        # premium() 返回百分数(如5.2)，threshold 为小数 0.05，需×100。
        iopv_prem = _live_iopv_premium([code]).get(code)
        prem = iopv_prem if iopv_prem is not None else pf.premium(code, last_date)
        prem_src = 'IOPV实时' if iopv_prem is not None else '单位净值'
        prem_pct = (prem if prem is not None else 0.0)
        thr_pct = cfg['premium_filter']['threshold'] * 100
        checks.append({'k': '溢价≤%.0f%%（%s）' % (thr_pct, prem_src),
                       'pass': (prem is None) or (prem_pct <= thr_pct),
                       'cur': ('溢价缺失' if prem is None else '%+.2f%%' % prem_pct),
                       'thr': '%.0f%%' % thr_pct})
        all_pass = all(c['pass'] for c in checks)
        same = (H['code'] == top_code)
        if same:
            verdict = '无新买入信号 · 截面第一=当前持仓，继续持有'
        elif all_pass:
            verdict = '待买入 · 截面第一满足全部入场条件（T+1开盘执行）'
        else:
            verdict = '不买入 · 截面第一未过全部入场条件，继续持币'
        lead_days, runup10 = _lead_days_and_runup(rk, dates, top_code, dm)
        # 高开+拦截版提示：榜首前10日涨幅>15% → 该版将作废此信号（纯提示，不改基准版判定）
        RUN10_INTERCEPT = 15.0
        run10_blocked = (runup10 is not None and runup10 > RUN10_INTERCEPT)
        if run10_blocked and verdict.startswith('待买入'):
            verdict += f'；⚠「高开+拦截版」此标的前10日涨幅{runup10:+.1f}%>{RUN10_INTERCEPT:.0f}%将被作废、当日不买'
        result['buy'] = {'code': top_code, 'name': names.get(top_code, top_code),
                         'score': round(top['score'], 2), 'rank': top['rank'],
                         'm1': round(top['m1'] * 100, 2), 'sameAsHold': same,
                         'leadDays': lead_days, 'runup10': runup10,
                         'run10Blocked': run10_blocked,
                         'allPass': all_pass, 'checks': checks, 'verdict': verdict,
                         'premium': round(prem, 2) if prem is not None else None,
                         'premiumSrc': prem_src}

    # ===== 卖出信号：持仓7条逐条判定 =====
    code = H['code']
    if code and code != 'CASH' and H.get('buyPx'):
        buy_px = H['buyPx']
        # 逐日模拟连续计数（严格照 check_exits 的 streak 逻辑，只读不触发）
        cons = {}
        peak = buy_px
        daily = []
        start_idx = next((i for i, d in enumerate(dates) if d == H['buyDate']), 0) if H.get('buyDate') else 0
        for d in dates[start_idx:]:
            ind = ie.calc(code, d)
            if not ind:
                continue
            p, ma20, ma60 = ind['price'], ind['ma20'], ind['ma60']
            p20 = ie._close_at(code, d, N)
            rm = rk.get(d, {}).get(code, {})
            rank = rm.get('rank', 999); score = rm.get('score', 0)
            peak = max(peak, p)
            c1 = p < ma20
            c2 = ma20 < ma60
            c3 = (p20 is not None and p / p20 - 1 < 0)
            c4 = rank > conds['rank_out_of_top']
            c5 = score < conds['score_below']
            for key, c in [('below_ma20', c1), ('ma20_below_ma60', c2), ('ret20_neg', c3),
                           ('rank_out', c4), ('score_low', c5)]:
                cons[key] = cons.get(key, 0) + 1 if c else 0
            daily.append((d, ind, rm, dict(cons), peak))

        if daily:
            d, ind, rm, cons_last, peak = daily[-1]
            p, ma20, ma60 = ind['price'], ind['ma20'], ind['ma60']
            p20 = ie._close_at(code, d, N)
            rank = rm.get('rank', 999); score = rm.get('score', 0)
            ret = (p / buy_px - 1) * 100
            peak_gain = (peak / buy_px - 1) * 100
            cur_dd = (p / peak - 1) * 100

            def row(sid, name, sw, streak, trig, dist, disp, thr_disp, dist_text):
                return {'id': sid, 'name': name, 'switched': sw, 'streak': streak,
                        'need': need, 'triggered': bool(trig), 'distPct': (round(dist, 2) if dist is not None else None),
                        'cur': disp, 'thr': thr_disp, 'distText': dist_text}

            d_t1 = _dist_pct(p, ma20, True)
            d_t2 = _dist_pct(ma20, ma60, True)
            d_t3 = max(0.0, (p / p20 - 1) * 100) if p20 else 0
            d_t6 = max(0.0, ret - ex['stop_loss'] * 100)
            peak_ok = peak_gain / 100 >= tt['trigger_gain']
            trig7 = peak_ok and cur_dd / 100 <= -tt['drawdown']
            d_t7 = (max(0.0, tt['trigger_gain'] * 100 - peak_gain) if not peak_ok
                    else max(0.0, tt['drawdown'] * 100 - abs(cur_dd)))
            result['sells'] = [
                row('趋势1', '收盘价 < MA20', conds['price_below_ma20'], cons_last.get('below_ma20', 0),
                    conds['price_below_ma20'] and cons_last.get('below_ma20', 0) >= need,
                    d_t1, '%.4f' % p, 'MA20=%.4f' % ma20,
                    ('已跌破' if d_t1 == 0 else '还需跌 %.2f%% 破 MA20' % d_t1)),
                row('趋势2', 'MA20 < MA60', conds['ma20_below_ma60'], cons_last.get('ma20_below_ma60', 0),
                    conds['ma20_below_ma60'] and cons_last.get('ma20_below_ma60', 0) >= need,
                    d_t2, '%.4f' % ma20, 'MA60=%.4f' % ma60,
                    ('已下穿' if d_t2 == 0 else 'MA20 高于 MA60 %.2f%%' % d_t2)),
                row('趋势3', '20日涨幅 < 0', conds['return20_below_zero'], cons_last.get('ret20_neg', 0),
                    conds['return20_below_zero'] and cons_last.get('ret20_neg', 0) >= need,
                    d_t3, '%+.2f%%' % ((p / p20 - 1) * 100 if p20 else 0), '0%',
                    ('已转负' if d_t3 == 0 else '还需回落 %.2f%% 才转负' % d_t3)),
                row('相对4', '排名跌出前%d' % conds['rank_out_of_top'], True, cons_last.get('rank_out', 0),
                    cons_last.get('rank_out', 0) >= need,
                    None, '第%d名' % rank, '前%d名' % conds['rank_out_of_top'],
                    ('已跌出' if rank > conds['rank_out_of_top'] else '当前第%d名，需跌出前%d' % (rank, conds['rank_out_of_top']))),
                row('相对5', '评分 < %d' % conds['score_below'], True, cons_last.get('score_low', 0),
                    cons_last.get('score_low', 0) >= need,
                    None, '%.1f' % score, '%d' % conds['score_below'],
                    ('已低于' if score < conds['score_below'] else '还需跌 %.1f 分到 %d' % (score - conds['score_below'], conds['score_below']))),
                row('固定止损', '固定止损 ≤ -8%（兜底）', True, 0,
                    ret / 100 <= ex['stop_loss'],
                    d_t6, '%+.2f%%' % ret, '%.0f%%' % (ex['stop_loss'] * 100),
                    ('已触发止损' if d_t6 == 0 else '还需跌 %.2f%% 到 -%.0f%%' % (d_t6, abs(ex['stop_loss'] * 100)))),
                row('守本6%', '浮盈<5%：收盘peak回撤 ≥ 6%', True, 0,
                    (not peak_ok) and cur_dd / 100 <= -0.06,
                    (max(0.0, 6.0 - abs(cur_dd)) if not peak_ok else None),
                    '峰值%+.1f%%/回撤%+.1f%%' % (peak_gain, cur_dd),
                    '浮盈<5% 且 回撤≥6%',
                    (('已进守利档(峰值≥5%)，本条不适用' if peak_ok else
                      ('已触发（守本）' if cur_dd / 100 <= -0.06 else
                       '还需回落 %.2f%% 到 -6%%' % max(0.0, 6.0 - abs(cur_dd)))))),
                row('锁利4%', '浮盈≥5%：收盘peak回撤 ≥ 4%', True, 0,
                    trig7,
                    d_t7, '峰值%+.1f%%/回撤%+.1f%%' % (peak_gain, cur_dd),
                    '峰值≥5% 且 回撤≥4%',
                    (('峰值未达5%%，还差%.1f%%' % d_t7) if not peak_ok
                     else ('已触发（锁利）' if trig7 else '峰值已达标，回撤还需扩大 %.2f%% 到 -4%%' % d_t7))),
            ]
            result['position'] = {'name': names.get(code, code), 'price': round(p, 4),
                                  'buyPx': round(buy_px, 4), 'retPct': round(ret, 2),
                                  'peakGainPct': round(peak_gain, 2), 'curDdPct': round(cur_dd, 2),
                                  'rank': rank, 'score': round(score, 2)}
            result['anyTriggered'] = any(s['triggered'] for s in result['sells'])

    os.makedirs(RPS_DATA, exist_ok=True)
    json.dump(result, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[live_signal] 写出', OUT)
    print('  日期', result['date'], '| 持仓', H['code'], H.get('buyPx'), '| 截面第一',
          (result['buy'] or {}).get('code'), '| 卖出触发', result.get('anyTriggered'))
    for s in result['sells']:
        print('   %s %-26s 连续%d/%d 触发=%s 距%s%%' % (
            s['id'], s['name'], s['streak'], s['need'], s['triggered'], s['distPct']))


if __name__ == '__main__':
    main()
