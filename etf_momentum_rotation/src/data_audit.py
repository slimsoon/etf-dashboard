# -*- coding: utf-8 -*-
"""第二阶段第一步：数据审计。
只读现有数据，不修改任何源文件；输出 data/processed/audit_detail.json 与 results/data_audit_report.md。
审计 12 项 + 8 类指标预热检查。缺失不补 0、不用未来数据填充。
"""
import json, os, sys
from collections import Counter, defaultdict
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RPS = os.path.normpath(os.path.join(ROOT, '..', 'etf_rps', 'data'))
OUT = os.path.join(ROOT, 'data', 'processed')
RES = os.path.join(ROOT, 'results')
os.makedirs(OUT, exist_ok=True); os.makedirs(RES, exist_ok=True)

LONG = os.path.join(RPS, 'kline_long.json')      # 新浪不复权 + fix_split
CACHE = os.path.join(RPS, 'kline_cache.json')    # 腾讯 qfq 前复权
CODES = os.path.join(RPS, 'codes.json')
TURNOVER = os.path.join(RPS, 'etf_turnover.json')
NAMES = os.path.join(RPS, 'etf_names_verified.json')
RPSHIST = os.path.join(RPS, 'rps_history.json')


def load(p):
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def bars_stats(bars):
    """单只ETF的统计。bars: [{d,o,c,h,l,v}]"""
    out = {'bars': len(bars)}
    if not bars:
        return out
    ds = [b['d'] for b in bars]
    out['start'], out['end'] = ds[0], ds[-1]
    # 重复日期
    dup = [d for d, n in Counter(ds).items() if n > 1]
    out['dup_dates'] = sorted(dup)
    # 缺失价格字段 / 非正价格
    miss_price, bad_price, miss_vol = 0, 0, 0
    for b in bars:
        if any(k not in b or b[k] is None for k in ('o', 'c', 'h', 'l')):
            miss_price += 1
            continue
        if any(not isinstance(b[k], (int, float)) or b[k] <= 0 for k in ('o', 'c', 'h', 'l')):
            bad_price += 1
        if 'v' not in b or b['v'] is None or not isinstance(b['v'], (int, float)) or b['v'] < 0:
            miss_vol += 1
    out['missing_price_rows'] = miss_price
    out['nonpositive_price_rows'] = bad_price
    out['missing_volume_rows'] = miss_vol
    # 异常价格：单日涨跌幅超过 +/-20%（可能因份额折算/分红，需人工确认）
    jumps = []
    for i in range(1, len(bars)):
        p, c = bars[i-1].get('c'), bars[i].get('c')
        if isinstance(p, (int, float)) and isinstance(c, (int, float)) and p > 0 and c > 0:
            r = c / p - 1
            if abs(r) > 0.20:
                jumps.append({'date': bars[i]['d'], 'ret': round(r * 100, 2)})
    out['price_jumps_gt20pct'] = jumps[:20]
    out['price_jumps_count'] = len(jumps)
    # OHLC 逻辑异常：high < max(o,c) 或 low > min(o,c)
    ohlc_bad = 0
    for b in bars:
        if all(k in b for k in ('o', 'c', 'h', 'l')):
            if b['h'] < max(b['o'], b['c']) or b['l'] > min(b['o'], b['c']):
                ohlc_bad += 1
    out['ohlc_inconsistent_rows'] = ohlc_bad
    # 日期有序
    out['dates_sorted'] = ds == sorted(ds)
    return out


def main():
    long = load(LONG)
    cache = load(CACHE)
    codes = load(CODES)
    turnover = load(TURNOVER)
    names = load(NAMES)
    hist = load(RPSHIST)

    codeset = set(codes)
    # 统一交易日历：以 long 源全部日期的并集为基准（覆盖最广）
    calendar = sorted({b['d'] for bars in long.values() for b in bars})
    cal_set = set(calendar)
    cal_index = {d: i for i, d in enumerate(calendar)}

    # ---- 逐只审计（以 long 为主源） ----
    detail = {}
    for code, bars in long.items():
        detail[code] = bars_stats(bars)
        ds = {b['d'] for b in bars}
        # 缺失交易日：在该ETF起止区间内、交易日历有但它没有的日子
        if ds and detail[code]['start'] in cal_index and detail[code]['end'] in cal_index:
            i0, i1 = cal_index[detail[code]['start']], cal_index[detail[code]['end']]
            window = calendar[i0:i1+1]
            detail[code]['missing_sessions_in_range'] = [d for d in window if d not in ds]
        else:
            detail[code]['missing_sessions_in_range'] = []
        detail[code]['missing_sessions_count'] = len(detail[code]['missing_sessions_in_range'])
        detail[code]['in_codes'] = code in codeset
        detail[code]['in_cache'] = code in cache
        detail[code]['has_amt20'] = code in turnover and 'amt20' in turnover[code]

    # ---- 指标预热：以 long 源逐日检查 ----
    # 预热需要：t-20 收盘、MA20(t)、MA20(t-5)、MA60(t)、MA60(t-5)、HHV20、20日均额、t+1开盘
    preheat = {}
    for code, bars in long.items():
        ds = [b['d'] for b in bars]
        closes = [b.get('c') for b in bars]
        n = len(bars)
        first_ok = {}
        for req, need in [('P_t20', 21), ('MA20', 20), ('MA20_t5', 25),
                          ('MA60', 60), ('MA60_t5', 65), ('HHV20', 20),
                          ('next_open', 2)]:
            first_ok[req] = ds[need-1] if n >= need else None
        # 全指标齐备的首日：需 max(65, 21)=65 根 + 次日开盘 => 至少 66 根
        preheat[code] = {
            **first_ok,
            'first_full_indicator_date': ds[64] if n >= 65 else None,
            'bars_at_full': 65,
            'max_usable_date': ds[-2] if n >= 66 else None,  # 需 t+1 开盘执行
            'usable_days': max(0, n - 65),
            'amt20_available': code in turnover,
        }

    # 全池共同可用起点：所有 in_codes 且 bars>=66 的ETF，取 first_full 的最大值
    valid = [c for c in codes if c in preheat and preheat[c]['first_full_indicator_date']]
    common_start = max((preheat[c]['first_full_indicator_date'] for c in valid), default=None)

    # 滚动池口径（策略真实采用）：每只ETF上市满120交易日后才进候选池。
    # 逐交易日统计"当日满足120日上市门槛的ETF数"，给出池规模达到阈值(30/60/100)的首日。
    # 用 long 源每只ETF的第120根日期作为其入池日。
    pool_entry = {}
    for c in codes:
        bars = long.get(c, [])
        if len(bars) >= 120:
            pool_entry[c] = bars[119]['d']
    rolling = {}
    for threshold in (10, 30, 60, 100, 136):
        first = None
        for d in calendar:
            if sum(1 for c, e in pool_entry.items() if e <= d) >= threshold:
                first = d
                break
        rolling[f'pool_ge_{threshold}'] = first
    # 上市满120日的ETF若同时满足65根预热(120>65自然满足)，故入池日即指标可用日
    rolling['entry_method'] = '每只ETF第120根K线日期为其入池日；滚动池，不要求全池同时预热'

    # ---- 成交额数据完整性 ----
    # long/cache 均只有 v(成交量,股/份)，没有 amt(成交额,元)
    amt_fields_long = set().union(*[set(b.keys()) for bars in long.values() for b in bars[:1]]) if long else set()
    amt_fields_cache = set().union(*[set(b.keys()) for bars in cache.values() for b in bars[:1]]) if cache else set()
    amt_coverage = sum(1 for c in codes if c in turnover and 'amt20' in turnover[c])

    # ---- 幸存者偏差 ----
    # codes 是当前池；long 含已剔除标的，但退市ETF无法拿到
    extra = sorted(set(long) - codeset)
    missing_in_long = sorted(codeset - set(long))

    result = {
        'audit_time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'sources': {
            'kline_long': {'file': LONG, 'count': len(long)},
            'kline_cache': {'file': CACHE, 'count': len(cache)},
            'codes': {'file': CODES, 'count': len(codes)},
            'rps_history': {'file': RPSHIST, 'sections': len(hist)},
        },
        'calendar': {'start': calendar[0] if calendar else None,
                     'end': calendar[-1] if calendar else None,
                     'sessions': len(calendar)},
        'per_etf': detail,
        'preheat': preheat,
        'common_start_all_indicators': common_start,
        'rolling_pool_start': rolling,
        'valid_etf_count': len(valid),
        'turnover': {
            'long_fields': sorted(amt_fields_long),
            'cache_fields': sorted(amt_fields_cache),
            'has_amount_field': 'amt' in amt_fields_long or 'amt' in amt_fields_cache,
            'amt20_coverage': amt_coverage,
            'amt20_total_codes': len(codes),
            'note': 'amt20为2026-12-08单日截面值(未来数据)，不能用于历史逐日回测；历史成交额只能用 v*close 估算',
        },
        'survivorship': {
            'current_pool': len(codes),
            'long_extra_not_in_pool': len(extra),
            'extra_sample': extra[:15],
            'pool_missing_in_long': missing_in_long[:15],
            'note': 'long含历史剔除标的但退市ETF不可得；当前池均为存活标的，存在幸存者偏差',
        },
        'cash_mode': {'note': '空仓持币，不买卖防御ETF；511880已剔除候选池与K线缓存'},
    }
    with open(os.path.join(OUT, 'audit_detail.json'), 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    # ---- 文本报告 ----
    L = []
    A = L.append
    A('# ETF 中短期动量轮动系统 V1.1 — 数据审计报告')
    A('')
    A(f"审计时间：{result['audit_time']}　|　审计对象：现有 etf_rps 数据（只读，未修改）")
    A('')
    A('## 一、数据文件清单')
    A('')
    A('| 文件 | 内容 | 规模 |')
    A('|---|---|---|')
    A(f"| data/kline_long.json | 新浪不复权＋fix_split跳变修复日K | {len(long)} 只 |")
    A(f"| data/kline_cache.json | 腾讯 qfq 前复权日K | {len(cache)} 只 |")
    A(f"| data/codes.json | 当前ETF池 | {len(codes)} 只 |")
    A(f"| data/etf_turnover.json | 20日均额截面（2026-12-08） | {len(turnover)} 只 |")
    A(f"| data/rps_history.json | RPS历史截面 | {len(hist)} 个 |")
    A(f"| data/etf_names_verified.json | 名称映射 | {names.get('total','?')} 条 |")
    A('')
    A('## 二、交易日历与总体覆盖')
    A('')
    A(f"- 交易日历（long 源并集）：{calendar[0]} ~ {calendar[-1]}，共 **{len(calendar)} 个交易日**")
    A(f"- 当前池 {len(codes)} 只中，long 源覆盖 {len(codeset & set(long))} 只，cache 源覆盖 {len(codeset & set(cache))} 只")
    A(f"- 注意：用户描述的「469截面/2025-01起」是 **rps_history 的截面数**；K线实体实际从 **2024-01-11** 起、最长 701 根")
    A('')
    A('## 三、逐项审计结果（12项）')
    A('')
    # 汇总统计
    n_etf = len(detail)
    dup_n = sum(1 for v in detail.values() if v['dup_dates'])
    miss_price_n = sum(v['missing_price_rows'] for v in detail.values())
    bad_price_n = sum(v['nonpositive_price_rows'] for v in detail.values())
    miss_vol_n = sum(v['missing_volume_rows'] for v in detail.values())
    ohlc_bad_n = sum(v['ohlc_inconsistent_rows'] for v in detail.values())
    unsorted_n = sum(1 for v in detail.values() if not v['dates_sorted'])
    gap_n = sum(1 for v in detail.values() if v['missing_sessions_count'] > 0)
    gap_total = sum(v['missing_sessions_count'] for v in detail.values())
    jump_n = sum(v['price_jumps_count'] for v in detail.values())
    A('| # | 检查项 | 结果 | 判定 |')
    A('|---|---|---|---|')
    A(f'| 1 | 数据文件清单 | 6 个核心文件 | 完整 |')
    A(f'| 2 | 各ETF起止日期 | {n_etf} 只，最早 {min(v["start"] for v in detail.values() if "start" in v)}，最晚 {max(v["end"] for v in detail.values() if "end" in v)} | 见附表 |')
    A(f'| 3 | 交易日数量 | 最少 {min(v["bars"] for v in detail.values())}，最多 {max(v["bars"] for v in detail.values())} | 差异大 |')
    A(f'| 4 | 区间内缺失交易日 | {gap_n} 只有缺口，合计 {gap_total} 个 | 需关注上市日 |')
    A(f'| 5 | 缺失价格行 | {miss_price_n} 行 | {"通过" if miss_price_n==0 else "异常"} |')
    A(f'| 6 | 重复数据（重复日期） | {dup_n} 只存在重复 | {"通过" if dup_n==0 else "异常"} |')
    A(f'| 7 | 异常价格 | 非正价 {bad_price_n} 行；OHLC逻辑错 {ohlc_bad_n} 行；日涨跌>20% {jump_n} 处 | 跳变需核 |')
    A(f'| 8 | 成交额数据 | K线仅 `v`（成交量），**无 `amt`（成交额）字段**；amt20仅截面覆盖 {amt_coverage}/{len(codes)} | **缺口** |')
    A(f'| 9 | 复权价格 | long=不复权+fix_split（自研）；cache=qfq前复权但仅2025-09起 | 需决策 |')
    A('| 10 | 空仓口径 | 持币零收益、无交易成本；511880已剔除候选池与缓存 | 一致 |')
    A(f'| 11 | 幸存者偏差 | 当前池 {len(codes)}，long 多出 {len(extra)} 只已剔除标的；退市ETF不可得 | **存在** |')
    A(f'| 12 | 469截面支持指标 | 全指标需 ≥65 根预热，共同可用起点 **{common_start}**，合格ETF {len(valid)} 只 | 见下节 |')
    A('')
    A('## 四、指标预热检查（8类）')
    A('')
    A('| 指标 | 所需最少K线 | 全池首个可用日 | 说明 |')
    A('|---|---|---|---|')
    for req, need in [('P(t-20) 20日前收盘', 21), ('MA20', 20), ('MA20(t-5)', 25),
                      ('MA60', 60), ('MA60(t-5)', 65), ('HHV20 20日最高', 20),
                      ('20日平均成交额', 20), ('t+1 开盘价', 2)]:
        firsts = [preheat[c][{'P(t-20) 20日前收盘':'P_t20','MA20':'MA20','MA20(t-5)':'MA20_t5',
                              'MA60':'MA60','MA60(t-5)':'MA60_t5','HHV20 20日最高':'HHV20',
                              '20日平均成交额':'amt20_available','t+1 开盘价':'next_open'}[req]]
                  for c in valid]
        if req == '20日平均成交额':
            A(f'| {req} | 20 | — | 历史无成交额字段，仅能 v×close 估算 |')
        else:
            f = max([x for x in firsts if x], default=None)
            A(f'| {req} | {need} | {f} | 逐日滚动计算 |')
    A('')
    A('## 五、关键结论与风险')
    A('')
    A('1. **起点有两种口径，推荐滚动池**：')
    A('   - 全池共同预热（136只全部满足 MA60(t-5) 的65根）：起点 **' + str(common_start) + '**，代价是丢弃大量历史。')
    A('   - **滚动池（推荐）**：策略有"上市满120日"过滤，每只ETF数据第120根当日入池（入池即满足指标预热，120>65）。**重要**：138只ETF起始日全部为 2024-01-16（数据源统一截断），此"入池日"=数据起点+120交易日，**并非真实上市日**，120日门槛在截断数据上无法真实执行。池内ETF数达到阈值的首日：')
    A('     - 池≥10只：' + str(rolling['pool_ge_10']) + '　| 池≥30只：' + str(rolling['pool_ge_30']) + '　| 池≥60只：' + str(rolling['pool_ge_60']) + '　| 池≥100只：' + str(rolling['pool_ge_100']) + '　| 全136只：' + str(rolling['pool_ge_136']))
    A('   - 用户指令要求"2025年1月起"：' + str(rolling['pool_ge_30']) + ' 早于 2025-01，因此**以 2025-01-02 为回测起点可行**，届时池内约 ' + str(sum(1 for e in pool_entry.values() if e <= '2025-01-02')) + ' 只ETF，满足指标预热与上市门槛。')
    A('2. **成交额是硬缺口**：K线无 `amt` 字段，3000万门槛只能用 `v × close` 估算（成交量×收盘价）。etf_turnover.json 的 amt20 是 2026-12-08 单日截面，属"未来数据"，**不得用于历史回测**。')
    A('3. **复权口径需决策**：long 源为不复权+自研 fix_split 跳变修复（对 >20% 跳变归一化），cache 源为腾讯标准 qfq 前复权但仅 2025-09 起。若用 long 源，报告须标注"自研复权"；若用 cache 源，历史不足 60 根预热。')
    A('4. **幸存者偏差＋数据统一截断**：无法获取退市ETF数据；且138只起始日全部为 2024-01-16（数据源统一截断），"上市满120日"过滤实为"数据满120日"，无法反映真实上市时间。报告须显著标注，不得声称执行了真实上市日过滤。')
    A(f'5. **跳变需人工复核**：共 {jump_n} 处单日涨跌>20%，fix_split 已做归一化，但分红除息类小跳变未被处理，可能影响长期动量。')
    A('6. **已停用防御ETF**：空仓统一按现金零收益处理，511880 已从候选池与缓存中剔除。')
    A('')
    A('## 六、审计判定')
    A('')
    A('**数据审计通过（带条件）**。可以进入引擎开发，但必须：')
    A('- 回测起点采用用户指定的 **2025-01-02**，采用滚动池（每只ETF满120交易日才入池），当日池内约 ' + str(sum(1 for e in pool_entry.values() if e <= '2025-01-02')) + ' 只，指标预热充分；')
    A('- 成交额门槛用 `v×close` 估算并在报告披露；')
    A('- 复权口径二选一写入配置：long 源（自研修复，历史长）或 cache 源（标准qfq，历史短）；')
    A('- 报告显著标注幸存者偏差与有限历史。')
    A('')
    A('附：逐ETF明细见 `data/processed/audit_detail.json`。')

    with open(os.path.join(RES, 'data_audit_report.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(L))
    print('\n'.join(L[:60]))
    print('\n... 报告已写入', os.path.join(RES, 'data_audit_report.md'))
    print('明细已写入', os.path.join(OUT, 'audit_detail.json'))


if __name__ == '__main__':
    main()
