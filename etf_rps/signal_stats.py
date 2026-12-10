#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
信号胜率统计 (复刻原站 setupSignalSummary/setupRolling/setupEtfSignalBacktest 口径)

信号定义 (基于 RPS20 与连续强势天数 streak)：
  持有: streak>=10 且 RPS20>=90
  建仓: streak>=3  且 RPS20>=90
  观察: RPS20>=80 (未达建仓条件)
  回避: RPS20<60 或 rank>20

对每个交易日截面里的每只 ETF 打信号标签，计算信号日后持有 5/10/20 个
交易日的前视收益 (收盘价对收盘价)，统计样本数/平均收益/胜率/最好/最差。
另按近1个月/近3个月滚动窗口统计，并给出单 ETF 的信号回测。

用法: python signal_stats.py
输出: data/signal_stats.json
"""
import json, os
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
RPS_HIST = os.path.join(DATA, 'rps_history.json')
KLINE_LONG = os.path.join(DATA, 'kline_long.json')
OUT = os.path.join(DATA, 'signal_stats.json')

HOLD_DAYS = [5, 10, 20]
WINDOWS = [('近1个月', 30), ('近3个月', 92)]
SIGNALS = ['建仓', '持有', '观察']


def build_kline_index(klines):
    """code -> {date: (idx, close)} 加速前视收益查询"""
    idx = {}
    for code, bars in klines.items():
        idx[code] = {b['d']: (i, b['c']) for i, b in enumerate(bars)}
    return idx


def signal_of(r20, streak, rank):
    if r20 is None or r20 < 60 or rank > 20:
        return '回避'
    if streak >= 10 and r20 >= 90:
        return '持有'
    if streak >= 3 and r20 >= 90:
        return '建仓'
    if r20 >= 80:
        return '观察'
    return '回避'


def stats_for(returns):
    """returns: list of float(%)，返回 count/avg/win/best/worst"""
    n = len(returns)
    if not n:
        return {'count': 0, 'avgReturn': 0.0, 'winRate': 0.0, 'best': 0.0, 'worst': 0.0}
    return {
        'count': n,
        'avgReturn': round(sum(returns) / n, 2),
        'winRate': round(sum(1 for x in returns if x > 0) / n * 100, 1),
        'best': round(max(returns), 1),
        'worst': round(min(returns), 1),
    }


def main():
    print('=== 信号胜率统计 ===')
    hist = json.load(open(RPS_HIST, encoding='utf-8'))
    klines = json.load(open(KLINE_LONG, encoding='utf-8'))
    kidx = build_kline_index(klines)
    dates = [s['date'] for s in hist]
    n_dates = len(dates)
    print(f'截面 {n_dates} 个: {dates[0]} ~ {dates[-1]}')

    # 每个 ETF 的连续强势天数 (按截面推进)
    Streak = {}  # code -> {streak, prev_has}
    # 采样: samples[i] = {date, code, signal, r20, streak, rank, ret:{5:..,10:..,20:..}}
    samples = []

    for si, snap in enumerate(hist):
        d = snap['date']
        rps_map = snap['rps']
        # 当日按 RPS20 降序排名 (仅对有 RPS20 的 ETF)
        valid = [(c, v.get('20')) for c, v in rps_map.items() if v.get('20') is not None]
        valid.sort(key=lambda x: x[1], reverse=True)
        rank_of = {c: i + 1 for i, (c, _) in enumerate(valid)}

        for code, r20 in valid:
            st = Streak.setdefault(code, {'s': 0})
            if r20 >= 90:
                st['s'] += 1
            else:
                st['s'] = 0
            streak = st['s']
            rank = rank_of[code]
            sig = signal_of(r20, streak, rank)
            if sig == '回避':
                continue
            # 前视收益 (收盘到收盘)
            info = kidx.get(code, {}).get(d)
            ret = {}
            if info:
                i0, c0 = info
                bars = klines[code]
                for h in HOLD_DAYS:
                    j = i0 + h
                    if j < len(bars) and c0:
                        ret[h] = round((bars[j]['c'] / c0 - 1) * 100, 2)
            samples.append({
                'date': d, 'di': si, 'code': code, 'signal': sig,
                'r20': round(r20, 1), 'streak': streak, 'rank': rank, 'ret': ret,
            })

    print(f'信号样本 {len(samples)} 条')

    # 1) 全历史信号汇总: 信号 × 持有天数
    summary = []
    for sig in SIGNALS:
        grp = [s for s in samples if s['signal'] == sig]
        stats = []
        for h in HOLD_DAYS:
            rs = [s['ret'][h] for s in grp if h in s['ret']]
            item = stats_for(rs)
            item['holdDays'] = h
            stats.append(item)
        summary.append({'signal': sig, 'stats': stats})

    # 2) 滚动窗口: 近1个月/近3个月 的信号汇总 (按持有天数)
    rolling = []
    for label, days in WINDOWS:
        cut = max(0, n_dates - days)
        grp = [s for s in samples if s['di'] >= cut and s['signal'] != '回避']
        stats = []
        for h in HOLD_DAYS:
            rs = [s['ret'][h] for s in grp if h in s['ret']]
            item = stats_for(rs)
            item['holdDays'] = h
            stats.append(item)
        best = max(stats, key=lambda x: x['avgReturn']) if any(s['count'] for s in stats) else None
        rolling.append({
            'label': label, 'days': days,
            'bestHoldDays': best['holdDays'] if best else None,
            'stats': stats,
        })

    # 3) 单 ETF 信号回测 (样本数足够的 ETF)
    by_code = {}
    for s in samples:
        by_code.setdefault(s['code'], []).append(s)
    per_etf = []
    for code, grp in by_code.items():
        latest = grp[-1]
        stats = []
        for h in HOLD_DAYS:
            rs = [s['ret'][h] for s in grp if h in s['ret']]
            item = stats_for(rs)
            item['holdDays'] = h
            stats.append(item)
        recent = [{
            'date': s['date'], 'signal': s['signal'], 'rps20': s['r20'],
            'streak': s['streak'], 'ret10': s['ret'].get(10),
            'endDate': dates[s['di'] + 10] if s['di'] + 10 < n_dates else None,
        } for s in grp[-8:][::-1]]
        per_etf.append({
            'code': code, 'currentSignal': latest['signal'],
            'currentRps20': latest['r20'], 'currentStreak': latest['streak'],
            'stats': stats, 'recentSignals': recent,
        })
    per_etf.sort(key=lambda x: (-x['stats'][2]['count'], x['code']))

    # 4) 归纳: 最优信号×持有天数 & 当前候选
    best = None
    for row in summary:
        for st in row['stats']:
            if st['count'] >= 100 and (best is None or st['avgReturn'] > best['avgReturn']):
                best = {'signal': row['signal'], 'holdDays': st['holdDays'],
                        'avgReturn': st['avgReturn'], 'winRate': st['winRate'], 'count': st['count']}

    candidates = []
    for e in per_etf:
        s20 = e['stats'][2]  # 20日
        if s20['count'] >= 20 and e['currentSignal'] in ('建仓', '持有'):
            candidates.append({
                'code': e['code'], 'currentSignal': e['currentSignal'],
                'rps20': e['currentRps20'], 'streak': e['currentStreak'],
                'avg20': s20['avgReturn'], 'win20': s20['winRate'],
                'count20': s20['count'],
                'score': round(s20['avgReturn'] * s20['winRate'] / 100, 2),
            })
    candidates.sort(key=lambda x: -x['score'])

    notes = []
    if best:
        notes.append(f'历史样本里，「{best["signal"]}」后持有 {best["holdDays"]} 日平均收益最高：'
                     f'{best["avgReturn"]:+.1f}%，胜率 {best["winRate"]}%（样本 {best["count"]}）')
    for row in summary:
        s20 = row['stats'][-1]
        notes.append(f'{row["signal"]}信号持有20日：均收益 {s20["avgReturn"]:+.1f}%，胜率 {s20["winRate"]}%，'
                     f'最差 {s20["worst"]:+.1f}%（样本 {s20["count"]}）')
    if candidates:
        c = candidates[0]
        notes.append(f'当前可优先观察：{c["code"]}（{c["currentSignal"]}），20日历史均收益 '
                     f'{c["avg20"]:+.1f}%，胜率 {c["win20"]}%（样本 {c["count20"]}）')

    out = {
        'meta': {
            'start': dates[0], 'end': dates[-1], 'sections': n_dates,
            'poolSize': len(klines), 'samples': len(samples),
            'holdDays': HOLD_DAYS,
            'rule': '持有: RPS20≥90且连续强势≥10日; 建仓: RPS20≥90且连续≥3日; '
                    '观察: RPS20≥80; 回避: RPS20<60或排名>20',
        },
        'signalSummary': summary,
        'rolling': rolling,
        'etfSignals': per_etf,
        'insights': {'best': best, 'notes': notes, 'candidates': candidates[:8]},
    }
    json.dump(out, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
    print(f'[done] {OUT} ({os.path.getsize(OUT)//1024} KB)')
    for row in summary:
        print(' ', row['signal'], [(s['holdDays'], s['count'], s['avgReturn'], s['winRate']) for s in row['stats']])
    for r in rolling:
        print(' ', r['label'], '最优持有', r['bestHoldDays'], '日')
    if best:
        print('  最优:', best)


if __name__ == '__main__':
    main()
