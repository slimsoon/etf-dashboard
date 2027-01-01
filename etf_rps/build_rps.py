#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ETF RPS 趋势轮动看板 v1.0
数据源: 腾讯行情公开接口 (前复权日K, 300日) — 无需 token, 可独立运行
用法: python build_rps.py
输出: etf_rps_dashboard.html (单文件, 数据内嵌, 离线可看)
"""
import json, os, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

# 统一北京时间(UTC+8): 云端runner是UTC, 本机是本地时区, 都强制按北京时间
BJ_TZ = timezone(timedelta(hours=8))

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
CODES_JSON = os.path.join(DATA, 'codes.json')
KLINE_CACHE = os.path.join(DATA, 'kline_cache.json')
KLINE_LONG = os.path.join(DATA, 'kline_long.json')  # 动量回测同源收盘价(算10日涨幅%)
INDEX_CACHE = os.path.join(DATA, 'index_curves_cache.json')  # 指数对比曲线缓存：抓失败时兜底, 避免前端指数对比消失
HISTORY_JSON = os.path.join(DATA, 'history.json')
RPS_HIST_JSON = os.path.join(DATA, 'rps_history.json')
OUTPUT = os.path.join(BASE, 'etf_rps_dashboard.html')

PERIODS = [3, 5, 10, 20, 50, 60, 120, 250]
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}

# ---------------- 主题分类 ----------------
THEME_RULES = [
    ('医药',   ['创新药','生物','医药','医疗','疫苗','中药','CXO','CRO','健康','生命']),
    ('半导体', ['半导体','芯片','集成电路','存储','科创芯片','GPU','算力芯片']),
    ('科创成长',['科创创业','科创50','科创100','双创','科创板','科创AI','科创信息']),
    ('人工智能',['人工智能','AI','智能','机器人','大数据','云计算','软件','计算机','游戏','传媒']),
    ('通信',   ['通信','5G','光模块','电信','卫星','北斗']),
    ('消费',   ['消费','食品','饮料','白酒','酒','家电','旅游','零售','免税','农业','养殖','宠物']),
    ('黄金',   ['黄金','金ETF','贵金属']),
    ('红利',   ['红利','低波','价值','股息','央企','国企']),
    ('港股',   ['港股','恒生','H股','香港']),
    ('海外',   ['纳指','标普','纳斯达克','道琼斯','日经','德国','法国','东南亚','沙特','亚太']),
    ('新能源', ['新能源','光伏','锂电','电池','储能','风电','电网','电力']),
    ('军工',   ['军工','国防','航天','航空','兵器']),
    ('金融',   ['证券','券商','银行','保险','金融','金融科技']),
    ('地产基建',['地产','房地产','基建','建材','钢铁','水泥','工程']),
    ('汽车',   ['汽车','新能源车','智能驾驶','车']),
    ('化工',   ['化工','化学','氟','磷','材料','有色','稀土','铜','铝']),
    ('债券',   ['债券','国债','政金债','可转债','信用债','短融']),
    ('商品',   ['豆粕','原油','能源','商品','有色金属']),
]

def classify_theme(name):
    for theme, kws in THEME_RULES:
        for kw in kws:
            if kw in name:
                return theme
    return '其他'

# ---------------- 网络 ----------------
def fetch_text(url, encoding='utf-8', retries=3, timeout=15):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode(encoding, 'ignore')
        except Exception as e:
            last = e
            time.sleep(0.4 * (i + 1))
    raise last

def fetch_names(codes):
    """腾讯实时接口批量取名称, 一次最多80只"""
    syms = [('sh' if c[0] == '5' else 'sz') + c for c in codes]
    names = {}
    for i in range(0, len(syms), 70):
        batch = syms[i:i+70]
        try:
            raw = fetch_text('https://qt.gtimg.cn/q=' + ','.join(batch), 'gbk')
        except Exception as e:
            print('  [warn] 名称批次失败:', e)
            continue
        for line in raw.strip().split(';'):
            if '=' not in line: continue
            k, v = line.split('=', 1)
            parts = v.strip().strip('"').split('~')
            if len(parts) > 2:
                code = parts[2]
                name = parts[1].replace('ETF', 'ETF')
                names[code] = name
    return names

def fetch_iopv(codes, batch=70):
    """批量拉取 ETF 的 IOPV 实时估值溢价(腾讯行情 qt.gtimg.cn, GBK)。
    字段索引: f[3]=现价, f[77]=IOPV溢价率%(现价/IOPV-1), f[78]=IOPV, f[81]=昨单位净值。
    返回 {code: {'px':现价,'iopv':IOPV,'prem':IOPV溢价%,'nav':昨净值}}; 失败标的留空(前端回退单位净值口径)。
    IOPV 盘中每15秒更新、收盘后定格为当日估值; 用于实盘展示层提醒, 不参与回测闸门(回测仍用单位净值)。
    """
    syms = [('sh' if c[0] == '5' else 'sz') + c for c in codes]
    out = {}
    for i in range(0, len(syms), batch):
        chunk = syms[i:i + batch]
        try:
            raw = fetch_text('https://qt.gtimg.cn/q=' + ','.join(chunk), 'gbk')
        except Exception as e:
            print('  [warn] IOPV批次失败:', e)
            continue
        for line in raw.strip().split(';'):
            if '=' not in line or '"' not in line:
                continue
            v = line.split('"', 2)
            if len(v) < 2:
                continue
            f = v[1].split('~')
            if len(f) < 82:
                continue
            code = f[2]
            def _flt(idx):
                try:
                    x = float(f[idx])
                    return x if x > 0 else None
                except (ValueError, IndexError):
                    return None
            px, iopv, prem, nav = _flt(3), _flt(78), None, _flt(81)
            try:
                pv = float(f[77])
                prem = pv  # 字段77带正负, 可正可负
            except (ValueError, IndexError):
                prem = None
            if px is not None or iopv is not None:
                out[code] = {'px': px, 'iopv': iopv, 'prem': prem, 'nav': nav}
    return out

def fetch_kline(code, limit=300):
    sym = ('sh' if code[0] == '5' else 'sz') + code
    url = f'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,,,{limit},qfq'
    raw = fetch_text(url, 'utf-8')
    d = json.loads(raw)
    node = d.get('data', {}).get(sym, {})
    kl = node.get('qfqday') or node.get('day') or []
    # [date, open, close, high, low, volume]
    out = []
    for row in kl:
        try:
            out.append({'d': row[0], 'c': float(row[2]), 'v': float(row[5])})
        except (ValueError, IndexError):
            continue
    return out

# 指数对比曲线（沪深300/上证50/创业板/中证500/科创50）——用于两条净值曲线的可选基准对比。
# 走腾讯网络 K 线，本地与 GitHub Actions 均可用，不依赖本机通达信数据。
INDEX_SYMBOLS = {
    '沪深300': 'sh000300', '上证50': 'sh000016', '创业板指': 'sz399006',
    '中证500': 'sh000905', '科创50': 'sh000688',
}
def fetch_index_curves(limit=1200):
    out = {}
    for name, sym in INDEX_SYMBOLS.items():
        try:
            url = f'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,,,{limit},qfq'
            d = json.loads(fetch_text(url, 'utf-8', retries=2, timeout=20))
            node = d.get('data', {}).get(sym, {})
            kl = node.get('qfqday') or node.get('day') or []
            curve = {}
            for row in kl:
                try:
                    curve[row[0]] = round(float(row[2]), 3)  # 收盘价
                except (ValueError, IndexError):
                    continue
            if curve:
                out[name] = curve
                print(f'[index] {name}: {len(curve)} 日, {min(curve)} ~ {max(curve)}')
        except Exception as e:
            print(f'[warn] 指数 {name} 抓取失败: {str(e)[:60]}')
    # 兜底：任一指数抓失败就用上次缓存补齐，避免偶发网络抖动导致前端"指数对比"整块消失
    try:
        cache = json.load(open(INDEX_CACHE, encoding='utf-8')) if os.path.exists(INDEX_CACHE) else {}
        for name in INDEX_SYMBOLS:
            if not out.get(name) and cache.get(name):
                out[name] = cache[name]
                print(f'[index] {name}: 网络失败, 用缓存 {len(cache[name])} 日兜底')
    except Exception as e:
        print(f'[warn] 指数缓存读取失败: {str(e)[:60]}')
    # 抓到(或兜底到)数据则刷新缓存
    if out:
        try:
            json.dump(out, open(INDEX_CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
        except Exception as e:
            print(f'[warn] 指数缓存写入失败: {str(e)[:60]}')
    return out

def load_klines(codes, force=False):
    cache = {}
    if os.path.exists(KLINE_CACHE) and not force:
        try:
            cache = json.load(open(KLINE_CACHE, encoding='utf-8'))
        except Exception:
            cache = {}
    today = datetime.now(BJ_TZ).strftime('%Y-%m-%d')
    need = [c for c in codes if force or c not in cache or
            not cache[c] or cache[c][-1]['d'] != today]
    print(f'[data] 共 {len(codes)} 只, 需拉取 {len(need)} 只')
    if need:
        done = 0
        with ThreadPoolExecutor(max_workers=10) as ex:
            futs = {ex.submit(fetch_kline, c): c for c in need}
            for f in as_completed(futs):
                c = futs[f]
                try:
                    kl = f.result()
                    if len(kl) >= 30:
                        cache[c] = kl
                except Exception as e:
                    print(f'  [warn] {c}: {str(e)[:50]}')
                done += 1
                if done % 40 == 0:
                    print(f'  ... {done}/{len(need)}')
        json.dump(cache, open(KLINE_CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
    # 当日实时覆盖: 即便缓存日期已=今天, 也要用实时价刷新当日这根K线,
    # 否则盘中/收盘后重复更新会沿用首次快照(136只被跳过 → RPS 不刷新)。
    _patch_klines_realtime(cache, codes)
    return cache


def _patch_klines_realtime(cache, codes, batch=50):
    """腾讯批量实时接口覆盖当日K线(不动历史)。只覆盖最后一根且日期=今天。"""
    def sym(c):
        return ('sh' if c[0] == '5' else 'sz') + c
    today = datetime.now(BJ_TZ).strftime('%Y-%m-%d')
    rt = {}
    for i in range(0, len(codes), batch):
        chunk = codes[i:i + batch]
        url = 'https://qt.gtimg.cn/q=' + ','.join(sym(c) for c in chunk)
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            raw = urllib.request.urlopen(req, timeout=15).read().decode('gbk', 'ignore')
        except Exception:
            continue
        for line in raw.strip().split('\n'):
            f = line.split('~')
            if len(f) < 37:
                continue
            try:
                rt[f[2]] = {'o': float(f[5]), 'c': float(f[3]),
                            'h': float(f[33]), 'l': float(f[34]), 'v': float(f[36])}
            except (ValueError, IndexError):
                pass
    n = 0
    for c in codes:
        kl = cache.get(c)
        if kl and kl[-1]['d'] == today and c in rt:
            r = rt[c]
            kl[-1].update({'o': r['o'], 'c': r['c'], 'h': r['h'],
                           'l': r['l'], 'v': r['v']})
            n += 1
    if n:
        print(f'[data] 实时覆盖当日K线 {n} 只')
        json.dump(cache, open(KLINE_CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
    return n

# ---------------- RPS 计算 ----------------
def calc_rps(klines, codes):
    """RPS = 全池当日涨幅百分位排名 (0~100)"""
    rets = {c: {} for c in codes}
    for c in codes:
        kl = klines.get(c, [])
        if len(kl) < 2: continue
        for p in PERIODS:
            if len(kl) > p:
                base = kl[-1 - p]['c']
                if base > 0:
                    rets[c][p] = (kl[-1]['c'] / base - 1) * 100
    rps = {c: {} for c in codes}
    for p in PERIODS:
        valid = [(c, rets[c][p]) for c in codes if p in rets[c]]
        valid.sort(key=lambda x: x[1], reverse=True)
        n = len(valid)
        for i, (c, _) in enumerate(valid):
            rps[c][p] = round(100.0 * (n - 1 - i) / max(n - 1, 1), 1)
    return rps, rets

def build_dashboard_snapshots(klines, codes):
    """看板专用逐日RPS截面(与实时区 rankings 完全同源)。
    2026-12-15 修复: 历史日报归档原读 engine_v2 的 rps_history.json(208只长历史池/滞后),
    实时区读 kline_cache(126只池/最新), 两者池子与日期不同 → 同一只票趋势分打架
    (512690 归档缺位 vs 实时902.0)。现统一用 kline_cache + codes(126只)逐日切片重算,
    与 calc_rps 同公式, 保证归档历史与实时区当日同口径。
    返回正序(旧->新)列表: [{date, rps:{code:{str(p):rps}}, px:{code:close}, ma20, high, open}]。
    rps 键为字符串, 与下游 .get('20') 用法一致。"""
    from collections import Counter
    cnt = Counter()
    for c in codes:
        for b in klines.get(c, []):
            cnt[b['d']] += 1
    dates = sorted(d for d, n in cnt.items() if n >= len(codes) * 0.6)
    # code -> {date: bar}, 再按交易日轴对齐成序列(缺失为 None)
    bars = {c: {b['d']: b for b in klines.get(c, [])} for c in codes}
    close = {c: [bars[c].get(d, {}).get('c') for d in dates] for c in codes}
    snaps = []
    for di, d in enumerate(dates):
        rets = {c: {} for c in codes}
        for c in codes:
            cur = close[c][di]
            if cur is None:
                continue
            for p in PERIODS:
                if di - p >= 0 and close[c][di - p]:
                    rets[c][p] = (cur / close[c][di - p] - 1) * 100
        rps = {c: {} for c in codes}
        for p in PERIODS:
            valid = [(c, rets[c][p]) for c in codes if p in rets[c]]
            valid.sort(key=lambda x: x[1], reverse=True)
            n = len(valid)
            for i, (c, _) in enumerate(valid):
                rps[c][str(p)] = round(100.0 * (n - 1 - i) / max(n - 1, 1), 1)
        px = {c: close[c][di] for c in codes if close[c][di] is not None}
        ma20 = {}
        for c in codes:
            if di >= 19:
                window = close[c][di - 19:di + 1]
                if all(x is not None for x in window):
                    ma20[c] = sum(window) / 20
        snaps.append({'date': d, 'rps': rps, 'px': px, 'ma20': ma20,
                      'high': {c: bars[c].get(d, {}).get('h', px.get(c, 0)) for c in codes if c in px},
                      'open': {c: bars[c].get(d, {}).get('o', px.get(c, 0)) for c in codes if c in px}})
    return snaps

def load_history():
    if os.path.exists(HISTORY_JSON):
        try: return json.load(open(HISTORY_JSON, encoding='utf-8'))
        except Exception: pass
    return []

def build_snapshots(history, rps, date, dashboard_snaps=None):
    """历史快照: 用看板同源截面(dashboard_snaps, kline_cache+126池逐日算)回填,
    再叠加当日看板截面, 供 streak / 排名变动跨日回溯。
    2026-12-15: 原读 rps_history.json(旧池/滞后)改为同源, 避免实时区与归档口径打架。"""
    valid = sorted(rps.items(), key=lambda kv: kv[1].get(20, 0), reverse=True)
    cur_snap = {c: {'r20': v.get(20, 0), 'rank': i + 1}
                for i, (c, v) in enumerate(valid)}

    rebuilt = []
    # 优先用看板同源截面回填(d < 当日), 与归档完全同口径
    if dashboard_snaps:
        for day in dashboard_snaps:
            d = day.get('date')
            if not d or d >= date:   # 当日及以后用看板截面
                continue
            rv = day.get('rps', {})
            order = sorted(rv.items(), key=lambda kv: kv[1].get('20', 0), reverse=True)
            snap = {c: {'r20': v.get('20', 0), 'rank': i + 1}
                    for i, (c, v) in enumerate(order)}
            rebuilt.append({'date': d, 'snap': snap})
    # 退回 rps_history.json(兼容旧调用/无同源截面时)
    if not rebuilt and os.path.exists(RPS_HIST_JSON):
        try:
            daily = json.load(open(RPS_HIST_JSON, encoding='utf-8'))
            for day in daily:
                d = day.get('date')
                if not d or d >= date:
                    continue
                rv = day.get('rps', {})
                order = sorted(rv.items(), key=lambda kv: kv[1].get('20', 0), reverse=True)
                snap = {c: {'r20': v.get('20', 0), 'rank': i + 1}
                        for i, (c, v) in enumerate(order)}
                rebuilt.append({'date': d, 'snap': snap})
        except Exception as e:
            print(f'[warn] rps_history 回填失败: {e}')
    # 若回填失败, 退回旧 history.json 的手工累积快照
    if not rebuilt:
        rebuilt = [h for h in history if h.get('date') != date]
    rebuilt.append({'date': date, 'snap': cur_snap})
    rebuilt = rebuilt[-120:]
    json.dump(rebuilt, open(HISTORY_JSON, 'w', encoding='utf-8'), ensure_ascii=False)
    return rebuilt

def calc_streaks(history, code, cur_rank, cur_r20):
    """连续强势天数: rps20>=90 且持续; top10Streak: 连续前10"""
    streak = 0
    top10 = 0
    for h in reversed(history[:-1]):
        s = h.get('snap', {}).get(code)
        if not s or s.get('r20', 0) < 90: break
        streak += 1
    for h in reversed(history[:-1]):
        s = h.get('snap', {}).get(code)
        if not s or s.get('rank', 999) > 10: break
        top10 += 1
    if cur_r20 >= 90: streak += 1
    if cur_rank <= 10: top10 += 1
    return streak, top10

def trend_score(rpsv, streak, top10):
    """趋势分（全看板统一口径，与回测选股/买入信号/候选榜完全一致）
       = RPS20 × 连续(RPS20>=90)天数 + RPS20 × 连续前10天数 × 0.5
       2026-12-13: 原八周期口径(八周期RPS之和+强势×6+前10×4)废弃，统一到策略口径。"""
    r20 = rpsv.get(20, rpsv.get('20', 0))
    return round(r20 * streak + r20 * top10 * 0.5, 1)

def phase_signal(streak, rank, r20):
    """后端 RPS20 固定口径的阶段判定（前端强度榜另按所选周期用 JS 重算，二者阈值保持一致）
    2026-12-14 清理：移除未使用的 rank_move 形参（前端 sigPhase 同为三参数）。"""
    if r20 < 60:
        return '下跌趋势', f'RPS20={r20}', '回避', f'RPS20={r20}，强势天数={streak}天'
    if r20 >= 90 and streak >= 10:
        return '主升浪', f'连续强势：{streak} 天', '持有', '强势≥10天且RPS20≥90，进入主升浪'
    if r20 >= 90 and streak >= 3:
        return '启动期', f'连续强势：{streak} 天', '建仓', '连续强势≥3天且RPS20≥90，进入启动观察'
    if r20 >= 80:
        return '观察期', f'连续强势：{streak} 天', '观察', '强度尚可，但连续性不足'
    if rank <= 20:
        return '分歧期', 'RPS 60–80 但仍在前 20', '观察', '强度回落，待确认'
    return '退潮期', '跌出前 20', '回避', '跌出前20，趋势退潮'

# ---------------- 主流程 ----------------
def main():
    force = '--force' in sys.argv
    print('=== ETF RPS 看板生成 ===')
    codes = json.load(open(CODES_JSON, encoding='utf-8'))
    names = fetch_names(codes)
    klines = load_klines(codes, force)
    rps, rets = calc_rps(klines, codes)
    # 交易日取全池最后日期的众数, 避免单只拉取失败(如 HTTP 501)时误回退到"今天"
    from collections import Counter
    _lasts = [v[-1]['d'] for v in klines.values() if v]
    date = Counter(_lasts).most_common(1)[0][0] if _lasts else datetime.now(BJ_TZ).strftime('%Y-%m-%d')
    history = load_history()
    # 看板同源逐日截面(kline_cache+126池逐日切片): 归档/强度榜/实时streak 共用这一份,
    # 杜绝 rps_history.json(旧池/滞后)与实时区口径打架。生成一次, 下游复用。
    dashboard_snaps = build_dashboard_snapshots(klines, codes)
    history = build_snapshots(history, rps, date, dashboard_snaps)

    rows = []
    for c in codes:
        rpsv = rps.get(c, {})
        r20 = rpsv.get(20, 0)
        rank = 0
        ordered = sorted(codes, key=lambda x: rps.get(x, {}).get(20, 0), reverse=True)
        rank = ordered.index(c) + 1
        streak, top10 = calc_streaks(history, c, rank, r20)
        name = names.get(c, c)
        # 排名变动 (相对上一交易日)
        prev = None
        for h in reversed(history[:-1]):
            s = h.get('snap', {}).get(c)
            if s: prev = s.get('rank'); break
        move = (prev - rank) if prev else 0
        phase, pnote, sig, snote = phase_signal(streak, rank, r20)
        rows.append({
            'code': c, 'name': name, 'theme': classify_theme(name),
            'rank': rank, 'rankMove': move,
            'rps': rpsv, 'ret': {str(p): round(rets[c].get(p, 0), 2) for p in PERIODS},
            'streak': streak, 'top10Streak': top10,
            'trendScore': trend_score(rpsv, streak, top10),
            'phase': phase, 'phaseNote': pnote, 'signal': sig, 'signalNote': snote,
        })
    rows.sort(key=lambda r: r['rank'])

    # 市场温度
    top10avg = round(sum(r['rps'].get(20, 0) for r in rows[:10]) / 10, 1)
    count90 = sum(1 for r in rows if r['rps'].get(20, 0) >= 90)
    count80 = sum(1 for r in rows if r['rps'].get(20, 0) >= 80)
    count50 = sum(1 for r in rows if r['rps'].get(20, 0) >= 50)
    temp = round(top10avg * 0.6 + min(count90 / 20 * 100, 100) * 0.4)
    if temp >= 88: pos, risk, action = 90, '低', '持有为主'
    elif temp >= 74: pos, risk, action = 70, '中', '谨慎持有'
    elif temp >= 58: pos, risk, action = 30, '偏高', '控制仓位'
    else: pos, risk, action = 0, '高', '空仓观察'

    # 主线聚合 (RPS20 前12)
    from collections import Counter
    top12 = rows[:12]
    theme_cnt = Counter(r['theme'] for r in top12)
    mainlines = [t for t, _ in theme_cnt.most_common(3)]
    # 每个主线的成分ETF(前12内), 用于说清"其他"等兜底分类
    mainline_members = {}
    for t in mainlines:
        mainline_members[t] = [{'code': r['code'], 'name': r['name']} for r in top12 if r['theme'] == t]

    # 短线共振候选
    resonance = [r for r in rows if r['rps'].get(3,0)>=90 and r['rps'].get(5,0)>=85 and r['rps'].get(10,0)>=80]
    short_themes = []
    for r in sorted(resonance, key=lambda x: x['rps'][3], reverse=True):
        if r['theme'] not in short_themes: short_themes.append(r['theme'])
    short_themes = short_themes[:3]
    # 短线异动主题的成分 ETF：只列真正触发该主题共振的标的（resonance 中属于该主题的），
    # 按 RPS3 降序。2026-12-14 改：原来取"池内该主题 RPS20 前5"，常不含触发异动的那几只，点开看不到异动原因。
    short_term_members = {}
    for t in short_themes:
        members = [x for x in resonance if x['theme'] == t]
        members.sort(key=lambda x: x['rps'].get(3, 0), reverse=True)
        short_term_members[t] = [
            {'code': r['code'], 'name': r['name']}
            for r in members
        ]

    # 潜伏观察 / 确认介入
    # 2026-12-14 修正：
    #  - 确认池加 R20>=80 门槛（原无门槛，混入强度榜判"回避"的 R20<60 标的，与"确认介入"名不符实；
    #    同时因 watch 要求 R20<60、confirm 要求 R20>=80，两池互斥，原有重叠标的自然消除）。
    #  - 两池均改按短周期 RPS 排序（原按趋势分，而趋势分吃 R20：watch 因 R20<60 恒为0分排序失效，
    #    confirm 按趋势分排与"看短周期共振"的筛选口径拧着）。watch 按 RPS5、confirm 按 RPS3。
    watch = [r for r in rows if r['rps'].get(5,0)>=85 and r['rps'].get(10,0)>=70 and r['rps'].get(20,0)<60]
    confirm = [r for r in resonance if r['rps'].get(20,0)>=80]
    watch.sort(key=lambda r: r['rps'].get(5, 0), reverse=True)
    confirm.sort(key=lambda r: r['rps'].get(3, 0), reverse=True)

    # 主题地图
    tmap = []
    for t, cnt in Counter(r['theme'] for r in rows[:40]).most_common(10):
        avg = round(sum(r['rps'].get(20,0) for r in rows[:40] if r['theme']==t)/cnt, 1)
        tmap.append({'theme': t, 'count': cnt, 'avgRps20': avg, 'width': round(cnt/40*100)})

    # 主线变化: 对比上一交易日主线前三, 逐条给出方向
    # 箭头规则(沿用A股涨红跌绿): ↑红色=新晋/排名上升, ↓绿色=跌出/排名下降, →灰色=仍在且排名不变
    prev_main = None
    for h in reversed(history[:-1]):
        snap = h.get('snap', {})
        if snap:
            prev_order = sorted(snap.items(), key=lambda kv: kv[1].get('r20',0), reverse=True)[:12]
            pc = Counter(classify_theme(names.get(c, c)) for c, _ in prev_order)
            prev_main = [t for t, _ in pc.most_common(3)]
            break
    weekly = []
    if prev_main:
        # 今日主线: 逐个标注方向
        for t in mainlines:
            if t not in prev_main:
                weekly.append({'t': t, 'dir': 'new'})          # 新晋前三 -> 红↑
            else:
                now_i, prev_i = mainlines.index(t), prev_main.index(t)
                if now_i < prev_i: weekly.append({'t': t, 'dir': 'up'})     # 排名上升 -> 红↑
                elif now_i > prev_i: weekly.append({'t': t, 'dir': 'down'}) # 排名下降 -> 绿↓
                else: weekly.append({'t': t, 'dir': 'flat'})                # 排名不变 -> 灰→
        # 昨日在前三、今日跌出
        for t in prev_main:
            if t not in mainlines:
                weekly.append({'t': t, 'dir': 'out'})          # 跌出前三 -> 绿↓
    else:
        # 无上一交易日快照: 今日主线按"持平"展示, 不再显示空泛的"无变化"
        for t in mainlines:
            weekly.append({'t': t, 'dir': 'flat'})

    # 数据时间戳: 抓取时刻 + 是否盘中动态K线(未收盘)。date 为全池K线最新交易日众数。
    # 用北京时间(UTC+8), 与A股交易时段一致, 云端UTC runner也显示正确
    now = datetime.now(BJ_TZ)
    fetched_at = now.strftime('%Y-%m-%d %H:%M:%S')
    _is_trade_time = (now.weekday() < 5 and
                      (now.hour * 60 + now.minute) >= 9 * 60 + 30 and
                      (now.hour * 60 + now.minute) < 15 * 60)
    is_live = bool(date == now.strftime('%Y-%m-%d') and _is_trade_time)

    def _data_note():
        if is_live:
            return '盘中动态数据（未收盘，收盘后会变化）'
        if date == now.strftime('%Y-%m-%d'):
            return '当日收盘数据'
        # 隔夜/周末(距今≤3天)显示隔夜, 真正久远的历史数据仍标历史
        try:
            gap_days = (now.date() - datetime.strptime(date, '%Y-%m-%d').date()).days
        except Exception:
            gap_days = 99
        return '最近交易日数据（隔夜）' if gap_days <= 3 else '历史交易日数据'

    payload = {
        'today': date, 'date': date,
        'dataStamp': {
            'fetchedAt': fetched_at,
            'dataDate': date,
            'isLive': is_live,
            'note': _data_note(),
        },
        'market': {
            'status': '强趋势' if temp>=88 else ('趋势' if temp>=74 else ('震荡' if temp>=58 else '弱势')),
            'temperature': temp, 'position': pos, 'top10AvgRps': top10avg,
            'count90': count90, 'count80': count80, 'count50': count50,
            'risk': risk, 'action': action,
            'statusRule': f'市场温度={temp}：前10平均 RPS {top10avg} × 60% + RPS 90+数量 {count90} 只折算 × 40%',
            'positionRule': '仓位按市场温度分档：≥88 为 90%，74-87 为 70%，58-73 为 30%，低于 58 为空仓观察',
        },
        'decision': {
            'mainlines': mainlines, 'mainlineMembers': mainline_members,
            'action': action, 'position': pos, 'risk': risk,
            'topName': rows[0]['name'] if rows else '', 'topStreak': rows[0]['streak'] if rows else 0,
            'shortTermMainlines': short_themes, 'shortTermMembers': short_term_members,
            'weeklyChanges': weekly,
            'prevMainlines': prev_main or [],
            'mainlineRule': '中期主线按 RPS20 前 12 的主题聚合；主题按 ETF 名称关键词归类，非申万行业；“其他”为未命中关键词的兜底类',
            'mainlineChangeRule': '箭头对比上一交易日主线前三：红↑=新晋/排名上升，绿↓=跌出/排名下降，灰→=仍在前三且排名不变',
            'shortTermRule': '短线异动主线按 RPS3/5/10 共振候选中 RPS3 领先的不同主题取前三；下方成分＝该主题中真正触发共振的标的（R3≥90/R5≥85/R10≥80），按 RPS3 降序',
        },
        'earlyAlerts': {
            'watch': watch[:6], 'confirm': confirm[:8],
            'watchRule': '潜伏观察：RPS5≥85 且 RPS10≥70，但 RPS20<60（中期趋势尚未形成，早于趋势的早期观察、非买入信号），按 RPS5 降序、无趋势分评分',
            'confirmRule': '确认介入：RPS3≥90、RPS5≥85、RPS10≥80 且 RPS20≥80（短线三周期同时达标，中期已转强；RPS20<60 的回避标的不纳入），按 RPS3 降序、无趋势分评分。此处「共振」=三条阈值同时满足，与强度榜按「≥90 周期个数」数的共振是两套口径',
        },
        'leaders': rows[:8], 'rankings': rows, 'marketMap': tmap,
        'history': [{'date': h['date'], 'title': h['date']+' ETF RPS 日报'} for h in reversed(history)],
        'poolSize': len(codes),
    }
    # 真实收盘价映射(列式压缩)：供「区间末持有卡」按真实个券价格算浮盈/现价，
    # 不用账户权益曲线反推(那会把账户综合收益当成个券浮盈, 现价也会失真)。
    # 列式 {d:[日期轴], c:{code:[价格数组]}} 共享日期key，比行式 {code:{date:px}} 省约65%。
    _px_codes = [c for c, bars in klines.items() if isinstance(bars, list) and bars]
    _px_dates = sorted({b['d'] for c in _px_codes for b in klines[c] if b.get('d')})
    _px_idx = {d: i for i, d in enumerate(_px_dates)}
    _px_col = {}
    for c in _px_codes:
        arr = [None] * len(_px_dates)
        for b in klines[c]:
            j = _px_idx.get(b.get('d'))
            if j is not None and b.get('c'):
                arr[j] = b['c']
        _px_col[c] = arr
    payload['pxMap'] = {'d': _px_dates, 'c': _px_col}
    # 净值最新日期：供溢价徽章旁标注「净值截至 X 日」，提示溢价口径的数据新鲜度。
    try:
        _navdates = [d for v in json.load(open(os.path.join(DATA, 'nav_all.json'), encoding='utf-8')).values()
                     if isinstance(v, dict) and v for d in v]
        payload['navDate'] = max(_navdates) if _navdates else None
    except Exception:
        payload['navDate'] = None
    # IOPV 快照(收盘定格): 供买入信号卡/明日候选表/实时判定区展示「实时溢价」与明日候选闸门。
    # 历史回测闸门 premium 仍用单位净值(nav_all.json), 口径不变; 仅最新截面用 IOPV。
    try:
        _iopv_map = fetch_iopv(codes)
        payload['iopvMap'] = _iopv_map
        _hit = sum(1 for v in _iopv_map.values() if v.get('prem') is not None)
        print(f'  [IOPV] 抓取 {len(_iopv_map)}/{len(codes)} 只, 溢价字段有效 {_hit} 只')
    except Exception as _e:
        print('  [warn] IOPV 快照失败(前端刷新可回退):', _e)
        payload['iopvMap'] = {}
    _iopv_map = payload.get('iopvMap') or {}
    def _iopv_premium(code):
        """现价/IOPV-1(%); 字段77缺失时用 px/iopv 现算, 无 IOPV 返回None。"""
        iv = _iopv_map.get(code, {})
        prem = iv.get('prem')
        if prem is None and iv.get('px') and iv.get('iopv'):
            prem = (iv['px'] / iv['iopv'] - 1) * 100
        return round(prem, 2) if prem is not None else None
    # 注入回测/归档数据
    replay_path = os.path.join(DATA, 'replay_cache.json')
    rps_hist_path = os.path.join(DATA, 'rps_history.json')
    # 溢价补算：给待买信号(pending)附信号日溢价, 供买入信号卡直接展示「本ETF溢价X%」。
    # 口径=信号日收盘价/当日单位净值−1(same, 与实盘闸门一致), 净值/价格缺失则留空。
    import bisect as _bisect
    _nav_path = os.path.join(DATA, 'nav_all.json')
    _navmap = json.load(open(_nav_path, encoding='utf-8')) if os.path.exists(_nav_path) else {}
    def _premium_of(code, sig_date):
        if not code or not sig_date or code not in _navmap:
            return None
        vals = _navmap[code]
        ds = sorted(vals.keys()); i = _bisect.bisect_right(ds, sig_date) - 1
        if i < 0: return None
        nav = vals[ds[i]]
        bars = {b['d']: b for b in klines.get(code, [])}
        bar = bars.get(sig_date)
        if not bar or not bar.get('c') or not nav or nav <= 0:
            return None
        return round((bar['c'] / nav - 1) * 100, 2)
    def _fix_names(obj):
        """补全 replay 缓存展示字段: name==code 时用 names 补名称; pending 附信号日溢价。
        仅改展示字段, 不动任何信号/收益。"""
        if not isinstance(obj, dict):
            return obj
        for key in ('holding', 'pending'):
            x = obj.get(key)
            if isinstance(x, dict) and x.get('code') and x.get('name') == x.get('code'):
                x['name'] = names.get(x['code'], x['code'])
        # 列表型展示字段: name==code 的历史遗留, 统一用 names 补 ETF 名称
        # 覆盖 候选表/交易明细/溢价剔除/追高拦截/高开放弃 明细, 避免看板任何位置出现"代码 代码"
        for key in ('candidates', 'buyableCandidates', 'trades',
                    'premiumFiltered', 'run10Blocked', 'skippedGaps'):
            lst = obj.get(key)
            if isinstance(lst, list):
                for x in lst:
                    if isinstance(x, dict) and x.get('code') and x.get('name') == x.get('code'):
                        x['name'] = names.get(x['code'], x['code'])
        # 嵌套: 昨日榜一 curTop
        _pt = obj.get('prevTop1')
        _ct = _pt.get('curTop') if isinstance(_pt, dict) else None
        if isinstance(_ct, dict) and _ct.get('code') and _ct.get('name') == _ct.get('code'):
            _ct['name'] = names.get(_ct['code'], _ct['code'])
        p = obj.get('pending')
        if isinstance(p, dict) and p.get('code'):
            sd = p.get('signalDate') or p.get('sigDate') or p.get('date')
            pr = _premium_of(p['code'], sd)
            if pr is not None:
                p['premium'] = pr
        # 明日候选(buyableCandidates): 同为溢价≤5%过滤后的可下单候选, 补信号日溢价供前端核验闸门。
        # 信号日 = candidateDate(截面日); 净值缺失则留空(不过滤口径)。2026-12-14 补。
        bc = obj.get('buyableCandidates')
        if isinstance(bc, list):
            cd = obj.get('candidateDate')
            for x in bc:
                if isinstance(x, dict) and x.get('code'):
                    pr = _premium_of(x['code'], cd)
                    if pr is not None:
                        x['premium'] = pr
        return obj
    if os.path.exists(replay_path):
        try: payload['replay'] = _fix_names(json.load(open(replay_path, encoding='utf-8')))
        except Exception: payload['replay'] = None
    else:
        payload['replay'] = None
    replay_gap_path = os.path.join(DATA, 'replay_gap_cache.json')
    if os.path.exists(replay_gap_path):
        try: payload['replayGap'] = _fix_names(json.load(open(replay_gap_path, encoding='utf-8')))
        except Exception: payload['replayGap'] = None
    else:
        payload['replayGap'] = None
    # T日收盘(前视理想)+70/2档(2026-12-22用户拍板替换原T日收盘档, 仅理论上限参考、不可实盘)
    replay_tclose_path = os.path.join(DATA, 'replay_tclose_cache.json')
    if os.path.exists(replay_tclose_path):
        try: payload['replayTclose'] = _fix_names(json.load(open(replay_tclose_path, encoding='utf-8')))
        except Exception: payload['replayTclose'] = None
    else:
        payload['replayTclose'] = None
    # 70/2 候选副标签缓存(2026-12-22新增): 与 orig/gap 同源, 仅多一条"持仓RPS20<70连续2日卖出", 未上线
    for _key, _fn in [('replayOrig702', 'replay_orig_702.json'),
                      ('replayGap702', 'replay_gap_702.json')]:
        _p = os.path.join(DATA, _fn)
        if os.path.exists(_p):
            try: payload[_key] = _fix_names(json.load(open(_p, encoding='utf-8')))
            except Exception: payload[_key] = None
        else:
            payload[_key] = None
    # T日收盘+信号换仓(前视理想)档: 在T_close档基础上加"当日买入候选≠持仓即同日收盘切换", 原风控优先。
    replay_switch_path = os.path.join(DATA, 'replay_switch_cache.json')
    if os.path.exists(replay_switch_path):
        try: payload['replaySwitch'] = _fix_names(json.load(open(replay_switch_path, encoding='utf-8')))
        except Exception: payload['replaySwitch'] = None
    else:
        payload['replaySwitch'] = None
    # RPS轮动买卖信号实时判定（纯展示层，由 rotation_live_signal.py 只读生成）
    rotation_live_path = os.path.join(DATA, 'rotation_live_signals.json')
    payload['rotationLiveSignals'] = None
    if os.path.exists(rotation_live_path):
        try: payload['rotationLiveSignals'] = json.load(open(rotation_live_path, encoding='utf-8'))
        except Exception as e: print(f'[rotation_live] 读取失败: {e}')
    # 「持仓组合回测」「信号胜率统计」两个模块已移除，不再读取对应缓存
    if dashboard_snaps:
        try:
            # 2026-12-15 统一数据源: 归档改用看板同源截面(与实时区 rankings 同池/同K线/同公式),
            # 原 rps_history.json 为旧池(208只长历史)且滞后, 导致同票趋势分与实时区打架
            # (512690 归档缺位 vs 实时902.0)。dashboard_snaps 由 build_dashboard_snapshots 生成。
            snaps = dashboard_snaps
            # 归档: 每个交易日按【趋势分】取全池前10 + 日期, 供历史日报归档回看
            # 2026-12-13: 每行补 trend(趋势分, 全看板统一为策略口径=候选榜/买入信号口径) / ret10 / ret20(收盘价涨幅)
            # 2026-12-13: 取数从"RPS20前10"改为"全池趋势分前10", 与候选榜/买入信号完全同口径;
            #   这样趋势分高但 RPS20 未进前10的标的(如159599)不再漏掉, 且归档行号可与候选榜"昨N"对照。
            archive = []
            # 预计算每日 code->RPS20名次, 供趋势分中的"连续前10天数"使用
            _day_order = [sorted(s['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)
                          for s in snaps]
            _day_rank = [{c: i + 1 for i, (c, _v) in enumerate(order)} for order in _day_order]
            # 每日 RPS20 前5集合(买入信号"连续3日进前5"判定用), 与 engine_v2.precompute_trend 同口径
            _day_top5 = [set(c for c, _v in order[:5]) for order in _day_order]
            # 每日全池趋势分表(买入信号归档复用, 避免二次 O(n²) 计算)
            trend_by_day = []

            def _arch_streaks(si, code):
                """截至第si个快照(含当日)的连续强势/连续前10天数。
                2026-12-15 统一口径: 与实时区 calc_streaks 完全一致——
                历史从 si-1 往前数, 当日(si)单独判断是否+1。原实现把当日算在
                循环里, 导致当日 rank>10 时 t10 被多算/少算(如512690当日rank12)。"""
                st = t10 = 0
                for j in range(si - 1, -1, -1):
                    if snaps[j]['rps'].get(code, {}).get('20', 0) >= 90:
                        st += 1
                    else:
                        break
                for j in range(si - 1, -1, -1):
                    if _day_rank[j].get(code, 999) <= 10:
                        t10 += 1
                    else:
                        break
                if snaps[si]['rps'].get(code, {}).get('20', 0) >= 90:
                    st += 1
                if _day_rank[si].get(code, 999) <= 10:
                    t10 += 1
                return st, t10

            for si, s in enumerate(snaps):
                # 全池逐只算趋势分(与候选榜/买入信号同口径), 再按趋势分取前10
                scored = []
                _tmap = {}
                for c, v in s['rps'].items():
                    rps_int = {int(k): x for k, x in v.items()}
                    st, t10 = _arch_streaks(si, c)
                    t = trend_score(rps_int, st, t10)
                    _tmap[c] = t
                    scored.append((t, c, v, st, t10))
                trend_by_day.append(_tmap)
                scored.sort(key=lambda x: (-x[0], -x[2].get('20', 0)))
                rows = []
                for trend, c, v, st, t10 in scored[:10]:
                    px = s.get('px', {})
                    p_now = px.get(c)
                    p10 = snaps[si - 10].get('px', {}).get(c) if si >= 10 else None
                    p20 = snaps[si - 20].get('px', {}).get(c) if si >= 20 else None
                    ret10 = round((p_now / p10 - 1) * 100, 2) if p_now and p10 else None
                    ret20 = round((p_now / p20 - 1) * 100, 2) if p_now and p20 else None
                    rows.append({'code': c, 'name': names.get(c, c),
                                 'theme': classify_theme(names.get(c, c)),
                                 'rps': v, 'trend': trend, 'ret10': ret10, 'ret20': ret20,
                                 'streak': st, 'top10d': t10})
                # scored 已按趋势分倒序(同分再按 RPS20 倒序), rows 沿用该顺序
                archive.append({'date': s['date'], 'rows': rows})
            # 只保留近一个月归档(2026-12-13精简: 原471天占825KB, 用户要求近一个月)。
            # 以最新归档日为基准往前30自然日(约23个交易日), 前端"历史归档"可回看最近一个月日报。
            if archive:
                _arc_last = datetime.strptime(archive[-1]['date'], '%Y-%m-%d')
                _arc_cut = _arc_last - timedelta(days=30)
                payload['archive'] = [a for a in reversed(archive)
                                      if datetime.strptime(a['date'], '%Y-%m-%d') >= _arc_cut]
            else:
                payload['archive'] = []

            # ===== 一致性守卫(2026-12-15) =====
            # 归档最新日 与 实时区 rankings 必须同口径: 同代码 r20/streak/top10/trend 全等。
            # 任一项不符立即抛错中止生成, 防止再次出现"归档与实时区打架"却静默上线。
            _last_arc = payload['archive'][0] if payload['archive'] else None
            _rank_map = {r['code']: r for r in payload['rankings']}
            if _last_arc and _last_arc['date'] == date and _rank_map:
                for ar in _last_arc['rows']:
                    rk = _rank_map.get(ar['code'])
                    if not rk:
                        continue
                    _a20 = ar['rps'].get('20', ar['rps'].get(20, 0))
                    _r20 = rk['rps'].get(20, rk['rps'].get('20', 0))
                    _checks = [
                        ('r20', _a20, _r20),
                        ('streak', ar.get('streak'), rk.get('streak')),
                        ('top10d/streak', ar.get('top10d'), rk.get('top10Streak')),
                        ('trend/trendScore', ar.get('trend'), rk.get('trendScore')),
                    ]
                    for _f, _av, _rv in _checks:
                        if _av is None or _rv is None or abs(float(_av) - float(_rv)) > 0.05:
                            raise AssertionError(
                                f'[一致性守卫失败] 归档最新日 {date} 与实时区 rankings 不一致: '
                                f'{ar["code"]}({ar["name"]}) {_f}: 归档={_av} 实时={_rv}。'
                                f'已中止生成, 禁止带分歧上线。')
                print(f'[一致性守卫] OK: 归档最新日 {date} 前10 与实时区 rankings 的 '
                      f'r20/streak/top10/trend 全部一致')

            # ===== 买入信号归档(近30交易日, 与实盘 rotation_live_signal.py 同口径) =====
            # 每个交易日按完整买入条件(RPS20>95/RPS60>80/连续3日进前5)筛合格候选,
            # 取趋势分第一为当日信号标的; 溢价>5%剔除顺延, 前10日涨幅>15%则信号作废(不顺延)。
            # 只记近30个交易日, 供前端"买入信号归档"回看历史每日该买谁/为何被废。
            _RUN10_LIMIT = 15.0
            def _prem_at(code, si, d, use_iopv=False):
                # 2026-12-21 用户拍板: 归档最新一日溢价改用实时 IOPV(现价/IOPV-1),
                # 与实盘判定卡当日口径一致; 历史日无 IOPV 存档仍用单位净值(滞后, 仅回溯参考)。
                # IOPV 缺失回退单位净值。
                if use_iopv:
                    prem = _iopv_premium(code)
                    if prem is not None:
                        return prem
                if code not in _navmap: return None
                vals = _navmap[code]; ds = sorted(vals.keys())
                k = _bisect.bisect_right(ds, d) - 1
                if k < 0: return None
                nav = vals[ds[k]]
                px = snaps[si].get('px', {}).get(code)
                if not px or not nav or nav <= 0: return None
                return round((px / nav - 1) * 100, 2)
            # 按日期归档: 每天列出全部合格信号(RPS20>95/RPS60>80/连续≥3日前5/溢价≤5%),
            # 按趋势分倒序; 前10日涨幅>15%的标 blocked(追高作废); 当天无合格则 signals=[]。
            _sigarc = []
            _sn = len(snaps)
            for si in range(max(0, _sn - 30), _sn):
                s = snaps[si]; d = s['date']
                qual = []
                for c, rv in s['rps'].items():
                    if rv.get('20', 0) <= 95 or rv.get('60', 0) <= 80:
                        continue
                    s5 = 0
                    for j in range(si, -1, -1):
                        if c in _day_top5[j]: s5 += 1
                        else: break
                    if s5 < 3: continue
                    qual.append((trend_by_day[si].get(c, 0), c, s5, rv))
                qual.sort(key=lambda x: (-x[0], x[1]))
                signals = []; premium_dropped = 0
                _is_latest = (si == _sn - 1)  # 最新一日用实时 IOPV, 历史日用单位净值
                for t, c, s5, rv in qual:
                    pp = _prem_at(c, si, d, use_iopv=_is_latest)
                    if pp is not None and pp > 5.0:
                        premium_dropped += 1
                        continue  # 溢价>5% 剔除, 不进归档
                    runup = None
                    if si >= 10:
                        p1 = snaps[si].get('px', {}).get(c)
                        p0 = snaps[si-10].get('px', {}).get(c)
                        if p1 and p0 and p0 > 0:
                            runup = round((p1 / p0 - 1) * 100, 2)
                    blocked = bool(runup is not None and runup > _RUN10_LIMIT)
                    signals.append({
                        'code': c, 'name': names.get(c, c),
                        'theme': classify_theme(names.get(c, c)),
                        'trend': t, 'r20': round(rv.get('20', 0), 1),
                        'r60': round(rv.get('60', 0), 1), 'streak5': s5,
                        'runup10': runup, 'blocked': blocked})
                _sigarc.append({
                    'date': d, 'signals': signals,
                    'qualified': len(qual), 'premiumDropped': premium_dropped,
                    'premSrc': 'IOPV' if _is_latest else '净值'})
            payload['signalArchive'] = list(reversed(_sigarc))  # 最新在前
            payload['signalArchiveLimit'] = _RUN10_LIMIT

            # ===== 明日候选表溢价闸门改为 IOPV 口径(2026-12-24 用户拍板) =====
            # 背景: 历史回放/回测用单位净值(nav_all.json), 收盘后 T 日净值常晚于 CI 入库,
            # 用 T-1 净值会算出"伪溢价"(如 159530 1.424/1.3394-1=+6.31%)把合格标的误剔除。
            # 现只对最新截面的"明日候选"表(buyableCandidates)改用 IOPV 溢价闸门,
            # 与实盘买入信号卡 / signalArchive 最新日同口径; IOPV 缺失才回退单位净值。
            # 历史回放收益/交易明细/溢价剔除明细完全不动, 避免污染历史回测结果。
            _si_last = len(snaps) - 1
            _last_date = snaps[_si_last]['date']
            def _streak5_at(si, code):
                n = 0
                for j in range(si, -1, -1):
                    if code in _day_top5[j]:
                        n += 1
                    else:
                        break
                return n
            def _qual_iopv_at(si):
                r = snaps[si]['rps']
                order = sorted(trend_by_day[si].items(), key=lambda kv: (-kv[1], kv[0]))
                out = []
                for c, score in order:
                    rv = r.get(c, {})
                    if rv.get('20', 0) <= 95 or rv.get('60', 0) <= 80:
                        continue
                    s5 = _streak5_at(si, c)
                    if s5 < 3:
                        continue
                    ip = _iopv_premium(c)
                    pr = ip if ip is not None else _premium_of(c, snaps[si]['date'])
                    if pr is not None and pr > 5.0:
                        continue
                    out.append((c, score, s5, pr, ip is not None))
                return out
            _qual_last = _qual_iopv_at(_si_last)
            _prev_order = sorted(trend_by_day[_si_last - 1].items(),
                                 key=lambda kv: (-kv[1], kv[0])) if _si_last >= 1 else []
            _prev_rank = {c: i for i, (c, _) in enumerate(_prev_order, 1)}
            _qset = {x[0] for x in _qual_last}
            for _key in ('replay', 'replayGap', 'replayTclose',
                         'replayOrig702', 'replayGap702', 'replaySwitch'):
                _obj = payload.get(_key)
                if not isinstance(_obj, dict) or _obj.get('candidateDate') != _last_date:
                    continue
                _entries = []
                for _rank, (c, score, s5, pr, from_iopv) in enumerate(_qual_last[:5], 1):
                    rv = snaps[_si_last]['rps'].get(c, {})
                    _entries.append({
                        'code': c, 'name': names.get(c, c), 'rank': _rank,
                        'prevRank': _prev_rank.get(c),
                        'score': round(score, 1),
                        'r20': rv.get('20', 0), 'r60': rv.get('60', 0),
                        'buyOk': True, 'streak5': s5,
                        'inTop5': c in _day_top5[_si_last],
                        'premium': pr, 'premiumSrc': 'IOPV' if from_iopv else '净值',
                        'navPremium': _premium_of(c, _last_date),
                    })
                _obj['buyableCandidates'] = _entries
                _obj['buyablePremiumSrc'] = ('IOPV' if any(e['premiumSrc'] == 'IOPV' for e in _entries)
                                             else '净值')
                for _x in (_obj.get('candidates') or []):
                    if isinstance(_x, dict) and _x.get('code'):
                        _x['buyOk'] = _x['code'] in _qset
            print(f'[明日候选] IOPV 闸门: 合格 {len(_qual_last)} 只, '
                  f'榜首 {_qual_last[0][0] if _qual_last else "无"}, '
                  f'IOPV 有效 {sum(1 for c in _qset if _iopv_premium(c) is not None)}/{len(_qset)}')

            # ===== 一致性守卫2(2026-12-15 彻底派) =====
            # 实盘信号判定卡(rotationLiveSignals, 已改用 unified_snaps 同源截面) 与
            # 买入信号归档(signalArchive, 同源) 必须结论一致, 防止两套代码再次分歧上线。
            # 语义差异: 实盘卡有"持仓中不切换"和"pending待买入"两种锁定态, 此时 buy 的
            #   code 不代表当日新截面第一; 这两种态只校验日期, 不强制比对 code。
            _rls = payload.get('rotationLiveSignals')
            _sa = payload.get('signalArchive') or []
            if _rls and _sa:
                _sa0 = _sa[0]
                if _rls.get('date') != _sa0.get('date'):
                    _g2_msg = (f'[一致性守卫2] 实盘判定卡日期={_rls.get("date")} vs '
                               f'买入信号归档日期={_sa0.get("date")} 不一致')
                    if is_live:
                        # 2026-12-17: 盘中判定卡依赖前一日replay缓存, 日期滞后于当日
                        # 盘中现算的归档是预期现象, 软告警放行, 避免连累 archive/rankArchive。
                        print(_g2_msg + ' —— 盘中判定卡滞后, 软告警放行(收盘后会重算对齐)。')
                    else:
                        raise AssertionError(_g2_msg + ', 禁止带分歧上线。')
                _rbuy = _rls.get('buy') or {}
                _is_locked = bool(_rbuy.get('isPending') or _rbuy.get('isHolding'))
                if not _is_locked:
                    _rcode = _rbuy.get('code')
                    _sigs = _sa0.get('signals') or []
                    _scode = _sigs[0]['code'] if _sigs else None
                    if _rcode != _scode:
                        raise AssertionError(
                            f'[一致性守卫2失败] 实盘判定卡截面第一={_rcode} vs '
                            f'买入信号归档第一={_scode}({_sa0.get("date")}) 不一致, 禁止上线。')
                    if _rcode and _sigs:
                        _rscore = _rbuy.get('score') or 0
                        _sscore = _sigs[0].get('trend') or 0
                        if abs(float(_rscore) - float(_sscore)) > 0.1:
                            raise AssertionError(
                                f'[一致性守卫2失败] 实盘判定卡趋势分={_rscore} vs '
                                f'买入信号归档趋势分={_sscore}({_rcode}) 不一致, 禁止上线。')
                print(f'[一致性守卫2] OK: 实盘判定卡日期={_rls.get("date")} 与买入信号归档'
                      f'({"持仓/待买锁定态,仅校验日期" if _is_locked else "截面第一+趋势分全部一致"})')
            # 强度榜专用: 全池全周期RPS历史(供前端按选中周期算强势天数/排名升降/共振)。
            # 压缩存储: c=全局code表, d=日期表(最新在前), v[日][codeIdx]=[8周期RPS×10取整],
            # 缺失为null。相比逐日对象省约63%体积。前端 unzipRankArchive() 还原。
            _per = ('3', '5', '10', '20', '50', '60', '120', '250')
            snaps_asc = snaps  # rps_history.json 为正序(旧->新)
            all_codes = sorted({c for s in snaps_asc for c in s['rps']})
            ci = {c: i for i, c in enumerate(all_codes)}
            dates_c = [s['date'] for s in snaps_asc]
            vals_c = []
            for s in snaps_asc:
                row = [None] * len(all_codes)
                for c, v in s['rps'].items():
                    row[ci[c]] = [round(v.get(k, 0) * 10) for k in _per]
                vals_c.append(row)
            # 前端要最新在前, 反转日期与值。
            # 精简(2026-12-13): 只留最近60天——强度榜streak连续强势一般<30天,排名变动只需2天,
            # 原471天占2.07MB, 60天约270KB, 功能无损失。
            _KEEP = 60
            payload['rankArchive'] = {'c': all_codes,
                                      'd': list(reversed(dates_c))[:_KEEP],
                                      'v': list(reversed(vals_c))[:_KEEP]}
        except Exception as _arc_err:
            # 2026-12-17 修复: 盘中CI生成时, 实盘判定卡(rotationLiveSignals)依赖前一日
            # replay缓存, 日期滞后于当日盘中现算的 signalArchive, 守卫2 的日期一致性断言
            # 会抛错。旧逻辑在此无条件执行 payload['archive']=[] 把上方已生成好的归档清空,
            # 导致线上"历史日报归档"整块消失。改为: 保留已生成归档, 仅打印告警。
            # 收盘后口径一致不会触发; 盘中即便触发也只是归档与判定卡短暂错日, 归档本身有效。
            print(f'[归档生成告警] {type(_arc_err).__name__}: {_arc_err} —— 已保留当前归档数据, 不清空')
            if not payload.get('archive'):
                payload['archive'] = []
    else:
        payload['archive'] = []
    # 注入动量轮动回测结果
    payload['momentum'] = load_momentum_results(names)
    # 注入指数对比曲线（可选基准，抓取失败则为空、前端自动隐藏）
    payload['indexCurves'] = fetch_index_curves()
    html = render_html(payload)
    with open(OUTPUT, 'w', encoding='utf-8') as f:
        f.write(html)
    print(f'[done] {date} | 池 {len(codes)} 只 | 温度 {temp} | 主线 {mainlines}')
    print(f'[done] 输出: {OUTPUT} ({os.path.getsize(OUTPUT)//1024} KB)')

# ---------------- 动量轮动回测结果注入 ----------------
MOM_RESULTS = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', 'etf_momentum_rotation', 'results'))
MOM_GAP_RESULTS = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', 'etf_momentum_rotation', 'results_gap1'))
MOM_TCLOSE_RESULTS = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', 'etf_momentum_rotation', 'results_tclose'))
MOM_SWITCH_RESULTS = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', 'etf_momentum_rotation', 'results_switch'))


def _nofee_perf_from_curve(raw_curve, trades):
    """用无费权益序列重算收益类绩效指标（与前端 buildNoFeeCurve 同口径）。
    成交日加回佣金+滑点(SLIP=0.0005)，再按 PerformanceAnalyzer 公式算指标。
    只覆盖6个收益类指标；交易类(胜率/盈亏比/次数/持仓天数等)保持原报告口径。
    """
    import math, re
    if not raw_curve or len(raw_curve) < 2:
        return {}
    fee, nb = {}, {}
    for t in (trades or []):
        d = t[1] if isinstance(t, (list, tuple)) and len(t) > 1 else None
        detail = t[6] if isinstance(t, (list, tuple)) and len(t) > 6 else ''
        res = t[5] if isinstance(t, (list, tuple)) and len(t) > 5 else ''
        if res != 'OK' or not d:
            continue
        m = re.search(r'fee=([\d.]+)', str(detail))
        fee[d] = fee.get(d, 0) + (float(m.group(1)) if m else 0)
        nb[d] = nb.get(d, 0) + 1
    SLIP = 0.0005
    eq = 1.0
    series = []
    for i, p in enumerate(raw_curve):
        if i > 0:
            r = p['eq'] / raw_curve[i - 1]['eq'] if raw_curve[i - 1]['eq'] else 1
            n = nb.get(p['d'], 0)
            if n:
                fr = fee.get(p['d'], 0) / raw_curve[i - 1]['eq'] + n * SLIP
                if 0 < fr < 0.2:
                    r = r / (1 - fr)
            eq *= r
        series.append(eq)
    n = len(series) - 1
    rets = [series[i] / series[i - 1] - 1 for i in range(1, len(series))]
    total = series[-1] - 1
    years = n / 252.0
    ann = (1 + total) ** (1 / years) - 1 if years > 0 and total > -1 else -1
    mean = sum(rets) / n if n else 0
    var = sum((r - mean) ** 2 for r in rets) / (n - 1) if n > 1 else 0
    vol = math.sqrt(var) * math.sqrt(252)
    sharpe = mean * 252 / vol if vol > 0 else 0
    peak = series[0]; mdd = 0.0
    for v in series:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    calmar = ann / abs(mdd) if mdd < 0 else 0
    return {'累计收益率': round(total * 100, 2), '年化收益率': round(ann * 100, 2),
            '最大回撤': round(mdd * 100, 2), '夏普比率': round(sharpe, 3),
            '卡玛比率': round(calmar, 3), '年化波动率': round(vol * 100, 2)}


def _apply_nofee_perf(perf, raw_curve, trades):
    """把无费收益类指标覆盖到 perf([[名称,数值],...])。"""
    nf = _nofee_perf_from_curve(raw_curve, trades)
    if not nf:
        return perf
    out = []
    for name, val in perf:
        out.append([name, nf.get(name, val)])
    return out


def _parse_perf_md(md_path):
    """从 performance_report.md 解析绩效指标为 [[名称, 数值], ...]"""
    import re
    perf = []
    if not os.path.exists(md_path):
        return perf
    try:
        md = open(md_path, encoding='utf-8').read()
        sec = re.split(r'## 绩效指标（\d+项）', md)
        if len(sec) > 1:
            body = sec[1].split('##')[0]
            for line in body.splitlines():
                m = re.match(r'\|\s*([^|]+?)\s*\|\s*([-\d.]+)\s*\|', line)
                if m and m.group(1) not in ('指标', '---'):
                    perf.append([m.group(1), float(m.group(2))])
    except Exception as e:
        print(f'[momentum] 解析绩效报告失败: {e}')
    return perf


def load_gap1_results(names=None):
    """读取 results_gap1/（高开>1%不买版）的绩效、曲线、规避次数、成交明细。"""
    import csv, json, time
    names = names or {}
    out = {'available': False, 'perf': [], 'curve': {}, 'skipped': 0,
           'skipped_detail': [], 'stamp': '', 'buys': 0, 'trades': [],
           'holding': None}
    if not os.path.isdir(MOM_GAP_RESULTS):
        return out
    out['available'] = True
    out['perf'] = _parse_perf_md(os.path.join(MOM_GAP_RESULTS, 'performance_report.md'))
    # 净值曲线 {date: 归一化前 equity}（末日持仓快照在 trades 解析之后补，见下方）
    dp = os.path.join(MOM_GAP_RESULTS, 'daily_positions.csv')
    if os.path.exists(dp):
        try:
            rows_dp = list(csv.DictReader(open(dp, encoding='utf-8-sig')))
            for r in rows_dp:
                try:
                    out['curve'][r['date']] = round(float(r['equity']), 2)
                except Exception:
                    pass
            out['_dp_last'] = rows_dp[-1] if rows_dp else None  # 暂存末行，供 holding 反推
        except Exception as e:
            print(f'[momentum] 解析高开版曲线失败: {e}')
    # 高开版成交明细（与基准版同格式，供交易明细区切换对比）
    tr = os.path.join(MOM_GAP_RESULTS, 'trade_records.csv')
    if os.path.exists(tr):
        try:
            with open(tr, encoding='utf-8-sig') as f:
                rows = list(csv.DictReader(f))
            rows.reverse()  # 最新在前
            for r in rows:
                code = r.get('code', '')
                out['trades'].append([
                    r.get('signal_date', ''), r.get('exec_date', ''),
                    r.get('action', ''), code, names.get(code, code),
                    r.get('result', ''), r.get('detail', '')])
        except Exception as e:
            print(f'[momentum] 解析高开版成交明细失败: {e}')
    # 末日持仓快照（trades 已就绪，与基准版同口径反推买入价/建仓日/评分）
    last = out.pop('_dp_last', None)
    if last:
        code = (last.get('code') or '').strip()
        eq = float(last.get('equity') or 0)
        sh = float(last.get('shares') or 0)
        if code and code != 'CASH':
            buy_px = buy_date = buy_score = None
            # out['trades'] 已反转为最新在前；不要再 reversed()，否则取到最早一次同标的买入
            for tr in out['trades']:
                if tr[2] == 'BUY_STOCK' and tr[3] == code and tr[5] == 'OK':
                    import re as _re
                    m = _re.search(r'px=([\d.]+)', tr[6])
                    if m: buy_px = float(m.group(1))
                    buy_date = tr[1]
                    ms = _re.search(r'score=([\d.]+)', tr[6])
                    if ms: buy_score = float(ms.group(1))
                    break
            out['holding'] = {'code': code, 'name': names.get(code, code),
                              'date': last['date'], 'equity': round(eq, 2),
                              'buyPx': buy_px, 'buyDate': buy_date,
                              'buyScore': buy_score, 'shares': round(sh, 2),
                              'state': last.get('state', '')}
        else:
            out['holding'] = {'code': 'CASH', 'name': '空仓（持币）',
                              'date': last['date'], 'equity': round(eq, 2),
                              'buyPx': None, 'shares': 0,
                              'state': last.get('state', '')}
    sj = os.path.join(MOM_GAP_RESULTS, 'gap1_summary.json')
    if os.path.exists(sj):
        try:
            d = json.load(open(sj, encoding='utf-8'))
            out['skipped'] = d.get('skipped_count', 0)
            out['buys'] = d.get('buys', 0)
            out['skipped_detail'] = d.get('skipped', [])
            # 前10日涨幅>15%拦截明细（2026-12-12 拍板落地，与高开过滤叠加）
            out['run10_limit'] = d.get('run10_limit', 0)
            out['run10_blocked'] = d.get('run10_blocked', [])
            out['run10_blocked_count'] = d.get('run10_blocked_count', 0)
        except Exception:
            pass
    # 绩效卡收益类指标统一无费口径（与净值曲线一致）：高开版 curve 是 {date:eq} 字典
    try:
        gc = [{'d': d, 'eq': eq} for d, eq in sorted((out.get('curve') or {}).items())]
        out['perf'] = _apply_nofee_perf(out['perf'], gc, out['trades'])
    except Exception as e:
        print(f'[momentum] 高开版无费绩效覆盖失败: {e}')
    try:
        out['stamp'] = time.strftime('%Y-%m-%d %H:%M:%S',
            time.localtime(os.path.getmtime(os.path.join(MOM_GAP_RESULTS, 'performance_report.md'))))
    except Exception:
        pass
    return out


def load_tclose_results(names=None):
    """读取 results_tclose/（基准+T日收盘 前视理想参考档）的绩效/曲线/成交明细/持仓。
    结构与 gap1 一致，供动量区作为参考备用档叠加曲线+切换明细。买入日期已记信号日T。"""
    import csv, json as _json, time as _time, re as _re
    names = names or {}
    out = {'available': False, 'perf': [], 'curve': {}, 'trades': [],
           'holding': None, 'stamp': '', 'name': '基准+T日收盘（前视理想）'}
    if not os.path.isdir(MOM_TCLOSE_RESULTS):
        return out
    out['available'] = True
    md = os.path.join(MOM_TCLOSE_RESULTS, 'performance_report.md')
    out['perf'] = _parse_perf_md(md)
    dp = os.path.join(MOM_TCLOSE_RESULTS, 'daily_positions.csv')
    last_row = None
    if os.path.exists(dp):
        try:
            rows = list(csv.DictReader(open(dp, encoding='utf-8-sig')))
            for r in rows:
                try:
                    out['curve'][r['date']] = round(float(r['equity']), 2)
                except Exception:
                    pass
            last_row = rows[-1] if rows else None
        except Exception as e:
            print(f'[momentum-tclose] 解析曲线失败: {e}')
    tr = os.path.join(MOM_TCLOSE_RESULTS, 'trade_records.csv')
    if os.path.exists(tr):
        try:
            rows = list(csv.DictReader(open(tr, encoding='utf-8-sig')))
            rows.reverse()
            for r in rows:
                code = r.get('code', '')
                out['trades'].append([
                    r.get('signal_date', ''), r.get('exec_date', ''),
                    r.get('action', ''), code, names.get(code, code),
                    r.get('result', ''), r.get('detail', '')])
        except Exception as e:
            print(f'[momentum-tclose] 解析成交明细失败: {e}')
    # 末日持仓反推（与基准/高开同口径）
    if last_row:
        code = (last_row.get('code') or '').strip()
        try: eq = float(last_row.get('equity') or 0)
        except Exception: eq = 0
        try: sh = float(last_row.get('shares') or 0)
        except Exception: sh = 0
        if code and code != 'CASH':
            buy_px = buy_date = buy_score = None
            # out['trades'] 已反转为最新在前（与基准版相反），直接取首笔即最近一次买入
            for t in out['trades']:
                if t[2] == 'BUY_STOCK' and t[3] == code and t[5] == 'OK':
                    m = _re.search(r'px=([\d.]+)', t[6])
                    if m: buy_px = float(m.group(1))
                    buy_date = t[1]  # T_close 档买入日期记信号日T
                    ms = _re.search(r'score=([\d.]+)', t[6])
                    if ms: buy_score = float(ms.group(1))
                    break
            out['holding'] = {'code': code, 'name': names.get(code, code),
                              'date': last_row['date'], 'equity': round(eq, 2),
                              'buyPx': buy_px, 'buyDate': buy_date,
                              'buyScore': buy_score, 'shares': round(sh, 2),
                              'state': last_row.get('state', '')}
        else:
            out['holding'] = {'code': 'CASH', 'name': '空仓（持币）',
                              'date': last_row['date'], 'equity': round(eq, 2),
                              'buyPx': None, 'shares': 0, 'state': last_row.get('state', '')}
    sj = os.path.join(MOM_TCLOSE_RESULTS, 'tclose_summary.json')
    if os.path.exists(sj):
        try:
            d = _json.load(open(sj, encoding='utf-8'))
            out['name'] = d.get('name', out['name'])
            out['mode'] = d.get('mode', 'T_close')
            out['buys'] = d.get('buys', 0)
        except Exception:
            pass
    # 无费绩效口径覆盖（curve={date:eq}）
    try:
        tc = [{'d': d, 'eq': eq} for d, eq in sorted((out.get('curve') or {}).items())]
        out['perf'] = _apply_nofee_perf(out['perf'], tc, out['trades'])
    except Exception as e:
        print(f'[momentum-tclose] 无费绩效覆盖失败: {e}')
    try:
        out['stamp'] = _time.strftime('%Y-%m-%d %H:%M:%S',
            _time.localtime(os.path.getmtime(md)))
    except Exception:
        pass
    return out


def load_switch_results(names=None):
    """读取 results_switch/（基准+T日收盘+信号换仓 前视理想参考档）的绩效/曲线/成交明细/持仓。
    结构同 load_tclose_results，供动量区作为又一参考备用档叠加曲线+切换明细。买入日期记信号日T。"""
    import csv, json as _json, time as _time, re as _re
    names = names or {}
    out = {'available': False, 'perf': [], 'curve': {}, 'trades': [],
           'holding': None, 'stamp': '', 'name': '基准+T日收盘+信号换仓（前视理想）'}
    if not os.path.isdir(MOM_SWITCH_RESULTS):
        return out
    out['available'] = True
    md = os.path.join(MOM_SWITCH_RESULTS, 'performance_report.md')
    out['perf'] = _parse_perf_md(md)
    dp = os.path.join(MOM_SWITCH_RESULTS, 'daily_positions.csv')
    last_row = None
    if os.path.exists(dp):
        try:
            rows = list(csv.DictReader(open(dp, encoding='utf-8-sig')))
            for r in rows:
                try:
                    out['curve'][r['date']] = round(float(r['equity']), 2)
                except Exception:
                    pass
            last_row = rows[-1] if rows else None
        except Exception as e:
            print(f'[momentum-switch] 解析曲线失败: {e}')
    tr = os.path.join(MOM_SWITCH_RESULTS, 'trade_records.csv')
    if os.path.exists(tr):
        try:
            rows = list(csv.DictReader(open(tr, encoding='utf-8-sig')))
            rows.reverse()
            for r in rows:
                code = r.get('code', '')
                out['trades'].append([
                    r.get('signal_date', ''), r.get('exec_date', ''),
                    r.get('action', ''), code, names.get(code, code),
                    r.get('result', ''), r.get('detail', '')])
        except Exception as e:
            print(f'[momentum-switch] 解析成交明细失败: {e}')
    if last_row:
        code = (last_row.get('code') or '').strip()
        try: eq = float(last_row.get('equity') or 0)
        except Exception: eq = 0
        try: sh = float(last_row.get('shares') or 0)
        except Exception: sh = 0
        if code and code != 'CASH':
            buy_px = buy_date = buy_score = None
            # out['trades'] 已反转为最新在前（与基准版相反），直接取首笔即最近一次买入
            for t in out['trades']:
                if t[2] == 'BUY_STOCK' and t[3] == code and t[5] == 'OK':
                    m = _re.search(r'px=([\d.]+)', t[6])
                    if m: buy_px = float(m.group(1))
                    buy_date = t[1]  # 前视档买入日期记信号日T
                    ms = _re.search(r'score=([\d.]+)', t[6])
                    if ms: buy_score = float(ms.group(1))
                    break
            out['holding'] = {'code': code, 'name': names.get(code, code),
                              'date': last_row['date'], 'equity': round(eq, 2),
                              'buyPx': buy_px, 'buyDate': buy_date,
                              'buyScore': buy_score, 'shares': round(sh, 2),
                              'state': last_row.get('state', '')}
        else:
            out['holding'] = {'code': 'CASH', 'name': '空仓（持币）',
                              'date': last_row['date'], 'equity': round(eq, 2),
                              'buyPx': None, 'shares': 0, 'state': last_row.get('state', '')}
    sj = os.path.join(MOM_SWITCH_RESULTS, 'switch_summary.json')
    if os.path.exists(sj):
        try:
            d = _json.load(open(sj, encoding='utf-8'))
            out['name'] = d.get('name', out['name'])
            out['mode'] = d.get('mode', 'T_close_switch')
            out['buys'] = d.get('buys', 0)
            out['switchExits'] = d.get('switchExits', 0)
        except Exception:
            pass
    try:
        tc = [{'d': d, 'eq': eq} for d, eq in sorted((out.get('curve') or {}).items())]
        out['perf'] = _apply_nofee_perf(out['perf'], tc, out['trades'])
    except Exception as e:
        print(f'[momentum-switch] 无费绩效覆盖失败: {e}')
    try:
        out['stamp'] = _time.strftime('%Y-%m-%d %H:%M:%S',
            _time.localtime(os.path.getmtime(md)))
    except Exception:
        pass
    return out


def load_momentum_results(names=None):
    """读取独立工程 results/ 的回测产出，精简后注入看板。
    - 绩效指标：从 performance_report.md 解析
    - 交易明细：trade_records.csv 全量(154条)
    - 每日排名：daily_ranking.csv 只取每交易日 Top10
    - 曲线图：前端内联 SVG 绘制(原 base64 内嵌三图已移除, 无前端引用)
    """
    names = names or {}
    empty = {'available': False, 'perf': [], 'trades': [], 'ranking': {},
             'charts': {}, 'contrib': [], 'stamp': '', 'curve': [],
             'holding': None, 'candidates': []}
    if not os.path.isdir(MOM_RESULTS):
        return empty
    import csv, re
    out = {'available': True, 'perf': [], 'trades': [], 'ranking': {},
           'contrib': [], 'stamp': '', 'curve': [],
           'holding': None, 'candidates': []}
    # 绩效指标 + 贡献
    md_path = os.path.join(MOM_RESULTS, 'performance_report.md')
    out['perf'] = _parse_perf_md(md_path)
    if os.path.exists(md_path):
        try:
            md = open(md_path, encoding='utf-8').read()
            sec2 = md.split('## 各ETF收益贡献')
            if len(sec2) > 1:
                body2 = sec2[1].split('##')[0]
                for line in body2.splitlines():
                    m = re.match(r'\|\s*(\d{6})\s*\|\s*([-\d.]+)\s*\|', line)
                    if m:
                        code = m.group(1)
                        out['contrib'].append([code, names.get(code, code), float(m.group(2))])
        except Exception as e:
            print(f'[momentum] 解析绩效报告失败: {e}')
    # 交易明细
    tr_path = os.path.join(MOM_RESULTS, 'trade_records.csv')
    if os.path.exists(tr_path):
        try:
            with open(tr_path, encoding='utf-8-sig') as f:
                rows = list(csv.DictReader(f))
            rows.reverse()  # 最新交易排在最前
            for r in rows:
                code = r.get('code', '')
                out['trades'].append([
                    r.get('signal_date', ''), r.get('exec_date', ''),
                    r.get('action', ''), code, names.get(code, code),
                    r.get('result', ''), r.get('detail', '')])
        except Exception as e:
            print(f'[momentum] 解析交易明细失败: {e}')
    # 每日排名 Top10
    rk_path = os.path.join(MOM_RESULTS, 'daily_ranking.csv')
    if os.path.exists(rk_path):
        try:
            # 用动量同源 kline_long 收盘价算 10 日涨幅%(与 m1=20日涨幅同口径)。
            # row: [rank, code, name, score, m1*100, abs_ok, theme, ret10]
            _klm = None
            if os.path.exists(KLINE_LONG):
                _klall = json.load(open(KLINE_LONG, encoding='utf-8'))
                _klm = {c: {b['d']: i for i, b in enumerate(bars)}
                        for c, bars in _klall.items() if bars}
            else:
                _klall = {}

            def _ret10_of(d, c):
                if _klm is None or c not in _klm or d not in _klm[c]:
                    return None
                bars = _klall[c]
                i = _klm[c][d]
                if i < 10 or not bars[i - 10]['c']:
                    return None
                return round((bars[i]['c'] / bars[i - 10]['c'] - 1) * 100, 2)

            rank = {}
            with open(rk_path, encoding='utf-8-sig') as f:
                for r in csv.DictReader(f):
                    d, c = r.get('date', ''), r.get('code', '')
                    if not d or int(r.get('rank', 999)) > 10:
                        continue
                    nm = names.get(c, c)
                    rank.setdefault(d, []).append([
                        int(r['rank']), c, nm, float(r['score']),
                        round(float(r['m1']) * 100, 2), int(r.get('abs_ok', 0)),
                        classify_theme(nm), _ret10_of(d, c)])
            # 精简(2026-12-13): 每日排名快照只留近一个月(30自然日,约23交易日)。
            # 原471天约192KB; 明日候选只用末日、昨日榜首只用末2日, 均在近月内, 不受影响。
            if rank:
                _rk_last = max(rank.keys())
                _rk_cut = (datetime.strptime(_rk_last, '%Y-%m-%d') - timedelta(days=30)).strftime('%Y-%m-%d')
                rank = {d: v for d, v in rank.items() if d >= _rk_cut}
            out['ranking'] = rank
        except Exception as e:
            print(f'[momentum] 解析每日排名失败: {e}')
    # 净值曲线（daily_positions.csv → {date, eq}）
    dp_path = os.path.join(MOM_RESULTS, 'daily_positions.csv')
    if os.path.exists(dp_path):
        try:
            with open(dp_path, encoding='utf-8-sig') as f:
                for r in csv.DictReader(f):
                    try: eq = float(r['equity'])
                    except Exception: continue
                    try: sh = float(r.get('shares') or 0)
                    except Exception: sh = 0
                    out['curve'].append({'d': r['date'], 'eq': round(eq, 2),
                                         'code': r.get('code', ''),
                                         'state': r.get('state', ''),
                                         'shares': round(sh, 2)})
        except Exception as e:
            print(f'[momentum] 解析净值曲线失败: {e}')
    # 当前持仓 = 末日持仓快照
    if out['curve']:
        last = out['curve'][-1]
        init = out['curve'][0]['eq'] or 1
        if last['code'] and last['code'] != 'CASH':
            code = last['code']
            # 找该持仓最近一次买入：成交日/含滑点价/建仓评分
            buy_px, buy_date, buy_score = None, None, None
            for t in reversed(out['trades']):
                if t[2] == 'BUY_STOCK' and t[3] == code and t[5] == 'OK':
                    import re as _re
                    m = _re.search(r'px=([\d.]+)', t[6])
                    if m: buy_px = float(m.group(1))
                    buy_date = t[1]  # exec_date = 实际成交日
                    ms = _re.search(r'score=([\d.]+)', t[6])
                    if ms: buy_score = float(ms.group(1))
                    break
            out['holding'] = {'code': code, 'name': names.get(code, code),
                              'date': last['d'], 'equity': last['eq'],
                              'buyPx': buy_px, 'buyDate': buy_date,
                              'buyScore': buy_score, 'shares': last.get('shares'),
                              'state': last['state']}
        else:
            out['holding'] = {'code': 'CASH', 'name': '空仓（持币）',
                              'date': last['d'], 'equity': last['eq'],
                              'buyPx': None, 'shares': 0,
                              'state': last['state']}
    # 明日候选 = 末日排名中 abs_ok=1 的前5（按 rank 排序）
    last_date = out['curve'][-1]['d'] if out['curve'] else None
    if last_date and last_date in out['ranking']:
        rows_sorted = sorted(out['ranking'][last_date], key=lambda x: x[0])
        for row in rows_sorted:
            if row[5]:  # abs_ok
                out['candidates'].append({'rank': row[0], 'code': row[1],
                                          'name': row[2], 'score': row[3],
                                          'm1': row[4]})
            if len(out['candidates']) >= 5:
                break
    # 昨日"真正可下单候选"(abs_ok=1)榜首今日去向: 供看板标记掉队/蝉联
    # ranking 已是每日Top10(含abs_ok), 取倒数第二日 abs_ok=1 里 rank 最小的做昨日榜首,
    # 再到今日 abs_ok=1 列表里查名次(不再满足=掉队)。纯展示层, 不改回测。
    out['prevTop1'] = None
    rk_dates = sorted(out['ranking'])
    if len(rk_dates) >= 2:
        pd, cd = rk_dates[-2], rk_dates[-1]
        buy_prev = sorted([x for x in out['ranking'][pd] if x[5]], key=lambda x: x[0])
        buy_cur = sorted([x for x in out['ranking'][cd] if x[5]], key=lambda x: x[0])
        if buy_prev:
            pc, pr, psc = buy_prev[0][1], buy_prev[0][0], buy_prev[0][3]
            cur_rank = next((i for i, x in enumerate(buy_cur, 1) if x[1] == pc), None)
            cur_score = next((x[3] for x in out['ranking'][cd] if x[1] == pc), None)
            out['prevTop1'] = {
                'code': pc, 'name': names.get(pc, pc),
                'prevDate': pd, 'curDate': cd,
                'prevScore': round(psc, 1), 'prevRank': pr,
                'curRank': cur_rank,
                'curScore': round(cur_score, 1) if cur_score is not None else None,
                'status': ('out' if cur_rank is None else
                           'hold' if cur_rank == 1 else 'dropped'),
            }
    # 【2026-12-13 精简】三张图 base64 内嵌已移除：前端早已改用内联SVG绘制曲线,
    # charts 字段无任何前端引用, 属死数据(约189KB)。原始PNG仍在 results/ 目录。
    # 数据时间
    try:
        import time
        out['stamp'] = time.strftime('%Y-%m-%d %H:%M:%S',
            time.localtime(os.path.getmtime(md_path)))
    except Exception:
        pass
    # 高开1%过滤版对照数据
    out['gap1'] = load_gap1_results(names)
    # 基准+T日收盘（前视理想）参考备用档（2026-12-18 加，与基准同源、含前视不可实盘）
    out['tclose'] = load_tclose_results(names)
    # 基准+T日收盘+信号换仓（前视理想）参考备用档（2026-12-19 加，T_close档再叠加信号切换）
    out['switch'] = load_switch_results(names)
    # 买卖信号实时判定（纯展示层，由 live_signal.py 只读生成，不改回测口径）
    rps_data = os.path.normpath(os.path.join(MOM_RESULTS, '..', '..', 'etf_rps', 'data'))
    ls_path = os.path.join(rps_data, 'live_signals.json')
    out['liveSignals'] = None
    if os.path.exists(ls_path):
        try:
            out['liveSignals'] = json.load(open(ls_path, encoding='utf-8'))
        except Exception as e:
            print(f'[momentum] 读取实时判定失败: {e}')
    # 绩效卡收益类指标统一无费口径（与净值曲线一致）：基准版 curve 已是 [{d,eq}] 列表
    try:
        out['perf'] = _apply_nofee_perf(out['perf'], out['curve'], out['trades'])
    except Exception as e:
        print(f'[momentum] 基准版无费绩效覆盖失败: {e}')
    return out


# ---------------- HTML 渲染 ----------------
def render_html(d):
    import html as _html
    data_json = json.dumps(d, ensure_ascii=False).replace('</', '<\\/')
    html = HTML_TPL.replace('__DATA__', data_json)
    # 2026-12-20: 内嵌「ETF卖出条件计算器(个人成本版)」到 主题地图 与 历史日报归档 之间。
    #   计算器是自带 :root/.up/.down 样式的完整 HTML, 直接内联会污染看板, 故整页放进 iframe
    #   srcdoc 隔离样式与脚本; 用 html.escape 转义后作为属性值, 保持单文件 + 离线可看。
    _calc_path = os.path.join(BASE, 'sell_calculator_src.html')
    try:
        with open(_calc_path, encoding='utf-8') as _f:
            _calc_esc = _html.escape(_f.read(), quote=True)
    except Exception as _e:
        print(f'[WARN] 计算器源文件读取失败, 内嵌区将显示缺失提示: {_e}')
        _calc_esc = '<div style="padding:24px;color:#c0392b">计算器源文件缺失（sell_calculator_src.html）</div>'
    html = html.replace('__CALC_SRCDOC__', _calc_esc)
    # 免责声明里的池数量为动态值，避免换池后文案与实际池不符
    ps = d.get('poolSize', 0)
    html = html.replace('当前池 138 只为存续 ETF', f'当前池 {ps} 只为存续 ETF')
    html = html.replace('全池138只', f'全池{ps}只')
    return html

HTML_TPL = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ETF RPS 趋势轮动看板</title>
<style>
:root{--bg:#f5f5f7;--panel:#fff;--ink:#18181b;--muted:#71717a;--line:#e4e4e7;--red:#b91c1c;--green:#047857;--blue:#2563eb;--gold:#b45309}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font-family:Inter,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;-webkit-font-smoothing:antialiased}
.shell{width:min(100%,1100px);margin:0 auto;padding:18px 14px 80px}
.hero{display:flex;flex-wrap:wrap;align-items:baseline;gap:10px;margin-bottom:14px}
.eyebrow{color:var(--red);font-size:11px;font-weight:800;letter-spacing:.12em;width:100%}
h1{font-size:26px;margin:0;font-weight:800}
.meta{color:var(--muted);font-size:12px}
.live-tip{width:100%;background:#fffbeb;border:1px solid #fde68a;border-radius:10px;padding:9px 12px;color:#7c5a16;font-size:12px;line-height:1.6;margin-top:2px}
.live-tip b{color:var(--gold)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:14px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:13px;box-shadow:0 4px 14px rgba(0,0,0,.04)}
.card .lab{color:var(--muted);font-size:11px;font-weight:700}
.card .big{font-size:26px;font-weight:900;margin-top:4px;line-height:1}
.card .sub{font-size:11px;color:var(--muted);margin-top:6px}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:16px;margin-bottom:14px;box-shadow:0 4px 14px rgba(0,0,0,.04)}
.panel h2{font-size:16px;margin:0 0 12px;font-weight:800}
.tags{display:flex;flex-wrap:wrap;gap:8px}
.tag{background:#fef2f2;border:1px solid #fecaca;color:var(--red);padding:5px 11px;border-radius:999px;font-size:12px;font-weight:700}
.tag.b{background:#eff6ff;border-color:#bfdbfe;color:var(--blue)}
.tag.g{background:#ecfdf5;border-color:#a7f3d0;color:var(--green)}
.tag.y{background:#fffbeb;border-color:#fde68a;color:var(--gold)}
.tag.n{background:#f4f4f5;border-color:#e4e4e7;color:var(--muted)}
.ml-tags .tag{cursor:help}
.ml-members{font-size:11px;color:var(--muted);line-height:1.7;margin-top:5px}
.ml-members b{color:var(--ink)}
.ml-members .fallback{color:var(--gold)}
.chg-tag{display:inline-flex;align-items:center;gap:6px;background:#fff;border:1px solid var(--line);border-radius:999px;padding:5px 11px;font-size:12px;font-weight:700;cursor:help}
.chg-tag .arw{font-size:14px;font-weight:900;line-height:1}
.tabs{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}
.tab{padding:6px 12px;border:1px solid var(--line);border-radius:8px;background:#fff;cursor:pointer;font-size:12px;font-weight:700;color:var(--muted)}
.tab.on{background:var(--ink);color:#fff;border-color:var(--ink)}
table{width:100%;border-collapse:collapse;font-size:12px}
th{text-align:left;color:var(--muted);font-weight:700;padding:8px 6px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:8px 6px;border-bottom:1px solid #f4f4f5;white-space:nowrap}
tr:hover td{background:#fafafa}
.up{color:var(--red);font-weight:800}.down{color:var(--green);font-weight:800}
.code{color:var(--muted);font-size:11px}
.sig{padding:2px 7px;border-radius:5px;font-size:11px;font-weight:800}
.sig-建仓{background:#fef2f2;color:var(--red)}.sig-观察{background:#fffbeb;color:var(--gold)}.sig-回避{background:#f4f4f5;color:var(--muted)}.sig-作废{background:#7f1d1d;color:#fff}
.note{color:var(--muted);font-size:11px;line-height:1.6;margin-top:10px}
/* ===== ETF 强度榜 · 仿 yaodong 设计系统 ===== */
.rank-head{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
.rt-sw{display:inline-flex;gap:3px;border-radius:999px;background:#f4f4f5;padding:4px;box-shadow:inset 0 0 0 1px #e4e4e7}
.rt-sw button{border:0;border-radius:999px;background:transparent;color:var(--muted);cursor:pointer;font:inherit;font-size:12px;font-weight:700;padding:7px 14px;transition:background .16s,color .16s,box-shadow .16s}
.rt-sw button.on{background:#fff;color:var(--ink);box-shadow:0 1px 3px rgba(0,0,0,.10)}
.rank-intro{display:grid;gap:7px;padding:13px 2px 12px;color:var(--muted);font-size:13px;line-height:1.6}
.rank-intro b{color:var(--ink);font-size:15px;font-weight:800}
.res-legend{position:relative;display:flex;flex-wrap:wrap;gap:7px 14px;align-items:center}
.res-legend .lg{display:inline-flex;align-items:center;gap:5px;font-size:12px}
.legend-dot{display:inline-block;width:10px;height:10px;border-radius:999px}
.legend-dot.strong{background:#ef5d7e}.legend-dot.medium{background:#f5c451}.legend-dot.light{background:#3b82f6}
.head-tip{display:inline-flex;align-items:center;cursor:help;color:var(--muted);border-bottom:1px dotted var(--muted)}
.head-tip::after{content:"?";display:inline-flex;align-items:center;justify-content:center;width:13px;height:13px;margin-left:3px;border-radius:999px;background:#eef2f7;color:var(--muted);font-size:9px;font-weight:950}
.tip-box{display:none;position:absolute;left:0;top:calc(100% + 8px);z-index:8;max-width:min(360px,88vw);border:1px solid var(--line);border-radius:10px;background:#fff;box-shadow:0 16px 36px rgba(0,0,0,.14);color:#3f3f46;font-size:12px;font-weight:400;line-height:1.65;padding:11px 13px;white-space:normal}
.head-tip:hover .tip-box,.res-legend:hover .tip-box{display:block}
.rank-tabs{display:flex;gap:7px;overflow-x:auto;padding:12px 0;border-bottom:1px solid var(--line)}
.rank-tabs button{flex:0 0 auto;min-width:62px;border:1px solid var(--line);border-radius:10px;background:#fff;color:#3f3f46;cursor:pointer;font:inherit;font-size:13px;font-weight:700;padding:8px 11px;box-shadow:0 1px 2px rgba(0,0,0,.04);transition:.15s}
.rank-tabs button.on{border-color:var(--ink);background:var(--ink);color:#fff;box-shadow:0 5px 14px rgba(0,0,0,.16)}
.table-scroll{overflow-x:auto}
.rank-table{width:100%;min-width:720px;border-collapse:collapse;table-layout:fixed;background:#fff}
.rank-table th,.rank-table td{border:1px solid var(--line);padding:9px 7px;text-align:right;font-size:13px;font-weight:600}
.rank-table th{background:#f4f4f5;color:#334155;font-weight:700}
.rank-table th.left,.rank-table td.left{text-align:left}
.rank-table .rank-col{width:44px;text-align:center}
.rank-table .code-col{width:76px}
.rank-table .name-col{width:172px}
.rank-table .rps-col{width:80px}
.rank-table .streak-col{width:86px;text-align:center}
.rank-table .signal-col{width:78px;text-align:center}
.rank-table .phase-col{width:84px;text-align:center}
.rank-table .score-col{width:80px}
.rank-table .live-col{width:96px}
.rt-bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:-4px 0 14px;padding:10px 13px;border:1px solid var(--line);border-radius:12px;background:var(--panel)}
.rt-btn{border:0;border-radius:9px;background:var(--red);color:#fff;cursor:pointer;font:inherit;font-size:12px;font-weight:800;padding:8px 15px;box-shadow:0 2px 8px rgba(185,28,28,.20);transition:.15s}
.rt-btn:hover{filter:brightness(1.08)}
.rt-btn:disabled{opacity:.55;cursor:not-allowed}
.rt-status{font-size:12px;color:var(--muted)}
.rt-status.ok{color:var(--green);font-weight:700}
.rt-status.err{color:var(--red);font-weight:700}
.rt-note{font-size:11px;color:var(--muted);margin-left:auto}
.rt-live-px{font-weight:800}
.rt-live-chg{font-size:11px;font-weight:700;margin-left:4px}
.rank-name{display:flex;align-items:center;gap:5px;min-width:0;overflow:hidden}
.rank-name-text{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rank-name-sub{display:block;color:var(--muted);font-size:10px;font-weight:500}
.rank-move{flex:0 0 auto;font-size:10px;line-height:1.2;font-weight:800;font-variant-numeric:tabular-nums;white-space:nowrap}
.rank-move-up{color:#c0181f}.rank-move-down{color:#067a73}.rank-move-flat{color:#a1a1aa}
.rank-move-new{color:#c0181f;font-size:10px;border:1px solid #fecaca;border-radius:999px;padding:0 3px;background:#fff5f5}
/* 共振整行底色: 强=红 中=淡黄 轻=淡蓝 (用户指定填充表格背景) */
.res-strong td{background:#fff2f5!important}
.res-medium td{background:#fff9e9!important}
.res-light td{background:#eef5ff!important}
.rank-table tr:hover td{filter:brightness(.975)}
.streak-chip{display:inline-block;min-width:42px;border-radius:999px;padding:4px 8px;text-align:center;font-weight:750;font-size:12px}
.stk-gray{background:#eef2f7;color:#475569}.stk-blue{background:#e8f1ff;color:#1d4ed8}
.stk-orange{background:#fff1d6;color:#b45309}.stk-red{background:#fee2e2;color:#b91c1c}
.sig-badge{display:inline-block;min-width:44px;border-radius:999px;padding:4px 9px;text-align:center;font-size:11px;font-weight:800;white-space:nowrap}
.sig-badge.持有{background:#ecfdf5;color:var(--green)}
.sig-badge.建仓{background:#e8f1ff;color:#1d4ed8}
.sig-badge.观察{background:#f4f4f5;color:#475569}
.sig-badge.回避{background:#fee2e2;color:#b91c1c}
.score-text{color:var(--red);font-weight:800}
.phase-txt{font-weight:700}.phase-主升浪{color:#b91c1c}.phase-启动期{color:#c2410c}.phase-分歧期{color:#b45309}.phase-下跌趋势{color:#047857}.phase-退潮期{color:#71717a}
.alert-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media(max-width:760px){.alert-grid{grid-template-columns:1fr}}
.alert-box{border:1px solid var(--line);border-radius:12px;padding:12px}
.alert-box h3{font-size:13px;margin:0 0 10px}
.item{padding:8px 0;border-bottom:1px solid #f4f4f5}
.item:last-child{border:0}
.item .nm{font-weight:800;font-size:13px}
.item .cd{color:var(--muted);font-size:11px;margin-left:5px}
.rps-line{display:flex;gap:8px;flex-wrap:wrap;margin-top:5px}
.rps-line span{font-size:11px;color:var(--muted)}
.rps-line b{color:var(--ink)}
.mini{height:5px;border-radius:3px;background:#f4f4f5;margin-top:6px;overflow:hidden}
.mini i{display:block;height:100%;background:var(--red)}
.scroll{max-height:520px;overflow:auto}
.footer{text-align:center;color:var(--muted);font-size:11px;padding:20px 0}
.statline{display:flex;flex-wrap:wrap;gap:8px 20px;font-size:12px;color:var(--muted)}
.statline b{color:var(--ink);font-size:14px}
.curve{width:100%;height:220px;margin:14px 0}
.armsel{padding:7px 10px;border:1px solid var(--line);border-radius:8px;font-size:12px;background:#fff}
.arch-date{display:flex;flex-wrap:wrap;gap:5px;margin-bottom:10px;max-height:90px;overflow:auto}
.arch-date button{padding:4px 9px;border:1px solid var(--line);border-radius:6px;background:#fff;cursor:pointer;font-size:11px;color:var(--muted)}
.arch-date button.on{background:var(--ink);color:#fff;border-color:var(--ink)}
.replay-tabs{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0 4px}
.replay-tabs button{padding:4px 10px;border:1px solid var(--line);border-radius:6px;background:#fff;cursor:pointer;font-size:11px;color:var(--muted)}
.replay-tabs button.on{background:var(--ink);color:#fff;border-color:var(--ink)}
.range-tabs{display:flex;gap:5px;flex-wrap:wrap;margin:6px 0 4px}
.range-tabs button{padding:3px 9px;border:1px solid var(--line);border-radius:5px;background:#fff;cursor:pointer;font-size:11px;color:var(--muted)}
.range-tabs button.on{background:var(--blue);color:#fff;border-color:var(--blue)}
.custom-range{display:none;align-items:center;gap:5px;margin-top:6px;font-size:11px;flex-wrap:wrap}
.custom-range input[type=date]{border:1px solid var(--line);border-radius:5px;padding:3px 5px;font-size:11px;color:var(--ink);background:#fff}
.range-tabs button.range-apply{background:var(--blue);color:#fff;border-color:var(--blue)}
.bench-sel{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:6px 0 4px;font-size:11px;color:var(--muted)}
.bench-sel .bench-lab{color:var(--muted);font-weight:600}
.bench-sel button{padding:3px 9px;border:1px solid var(--line);border-radius:12px;background:#fff;cursor:pointer;font-size:11px;color:var(--muted);transition:.12s}
.bench-sel button.on{color:#fff;border-color:transparent}
.bench-sel button[data-key="沪深300"].on{background:#7c3aed}
.bench-sel button[data-key="上证50"].on{background:#0891b2}
.bench-sel button[data-key="创业板指"].on{background:#db2777}
.bench-sel button[data-key="中证500"].on{background:#ea580c}
.bench-sel button[data-key="科创50"].on{background:#059669}
.trade-card{border:1px solid var(--line);border-left:3px solid var(--red);padding:10px 12px;margin-bottom:9px;background:#fff;border-radius:0 8px 8px 0;font-size:12px}
.trade-card .hd{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
.trade-card .hd b{font-size:13px}
.trade-card .pxrow{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:7px;padding:6px 9px;background:#fafafa;border-radius:6px}
.trade-card .pxrow .px{white-space:nowrap;color:var(--muted)}
.trade-card .pxrow .px b{color:var(--ink);font-size:13px}
.trade-card .sigbar{margin-top:6px;font-size:11px;color:var(--muted);display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center}
.trade-card .sigbar .sigtag{background:#fef2f2;border:1px solid #fecaca;color:var(--red);padding:1px 6px;border-radius:4px;font-weight:700;font-size:10px}
.trade-card.hold{border-left-color:var(--blue);background:#eff6ff}
.trade-card.hold .pxrow{background:rgba(255,255,255,.7)}
.rule-note{background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:10px 13px;font-size:12px;line-height:1.75;margin:0 0 12px;color:var(--muted)}
.rule-note b{color:var(--ink)}
.rule-note .hl{color:var(--blue);font-weight:700}
.rule-note ul{margin:5px 0 0;padding-left:18px}
.rule-note li{margin:2px 0}
.metric-doc{margin-top:10px;border:1px solid var(--line);border-radius:8px;background:#fafafa;font-size:12px}
.metric-doc summary{cursor:pointer;padding:9px 11px;font-weight:700;color:var(--blue);list-style:none;line-height:1.5}
.metric-doc summary::-webkit-details-marker{display:none}
.metric-doc summary::before{content:'▸ ';color:var(--blue)}
.metric-doc[open] summary::before{content:'▾ '}
.cand-box{margin-top:12px;border-top:1px dashed var(--line);padding-top:10px}
.cand-box h3{font-size:13px;margin:0 0 8px}
.cand-box table{margin-top:6px}
.mdoc-body{padding:0 12px 12px;line-height:1.75;color:var(--muted)}
.mdoc-body b{color:var(--ink)}
.mdoc-body p{margin:8px 0}
.mdoc-body table{margin:8px 0;font-size:11px}
.mdoc-body th,.mdoc-body td{padding:5px 7px;vertical-align:top;white-space:normal}
.mdoc-body .warn{background:#fffbeb;border:1px solid #fde68a;border-radius:6px;padding:7px 9px;margin:8px 0;color:#92400e}
.use-card{background:linear-gradient(135deg,#fff,#f8fafc);border:1px solid var(--line);border-left:4px solid var(--blue)}
.use-card>h2{color:var(--blue)}
.use-takeaway{background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:10px 13px;font-size:12px;line-height:1.8;color:var(--muted);margin-bottom:6px}
.use-takeaway b{color:var(--ink)}
.use-takeaway .pick{color:var(--blue);font-weight:800}
.use-tab{display:inline-block;font-size:11px;font-weight:800;color:#fff;background:var(--blue);border-radius:5px;padding:1px 7px;margin-right:5px}
.use-tab.bear{background:var(--green)}.use-tab.shock{background:var(--gold)}
.use-detail{margin-top:8px;border:1px solid var(--line);border-radius:8px;background:#fafafa;font-size:12px}
.use-detail summary{cursor:pointer;padding:9px 11px;font-weight:700;color:var(--blue);list-style:none;line-height:1.5}
.use-detail summary::-webkit-details-marker{display:none}
.use-detail summary::before{content:'▸ ';color:var(--blue)}
.use-detail[open] summary::before{content:'▾ '}
.use-body{padding:0 12px 12px;line-height:1.75;color:var(--muted)}
.use-body b{color:var(--ink)}
.use-body p{margin:8px 0}
.use-body table{width:100%;border-collapse:collapse;margin:8px 0;font-size:11px}
.use-body th,.use-body td{border:1px solid var(--line);padding:5px 7px;text-align:right;white-space:normal}
.use-body th:first-child,.use-body td:first-child{text-align:left}
.use-body th{background:#f4f4f5;font-weight:700;color:var(--ink)}
.use-body .warn{background:#fffbeb;border:1px solid #fde68a;border-radius:6px;padding:7px 9px;margin:8px 0;color:#92400e}
.use-body ol{margin:6px 0;padding-left:20px}
.use-body li{margin:5px 0}
.safe-detail{margin-top:14px;border:1px solid var(--line);border-radius:8px;padding:9px 12px;background:#f8fafc}
.safe-detail summary{cursor:pointer;font-size:13px;font-weight:700;color:var(--blue);list-style:none}
.safe-detail summary::-webkit-details-marker{display:none}
.safe-detail summary::before{content:'▸ ';color:var(--blue)}
.safe-detail[open] summary::before{content:'▾ '}
.safe-seg{font-size:12px;padding:5px 0;border-bottom:1px solid #f4f4f5;color:var(--muted)}
.safe-seg:last-child{border-bottom:0}
.main-tabs{display:flex;gap:4px;margin:0 0 14px;border-bottom:2px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:20;padding-top:4px}
.main-tabs button{flex:1;padding:11px 8px;border:0;border-bottom:3px solid transparent;background:none;cursor:pointer;font-size:14px;font-weight:800;color:var(--muted);transition:.15s}
.main-tabs button.on{color:var(--red);border-bottom-color:var(--red)}
.tabpane{display:none}
.tabpane.on{display:block}
/* 悬浮导航 */
.sidenav{position:fixed;right:14px;top:50%;transform:translateY(-50%);z-index:50;font-size:12px}
.sn-btn{width:40px;height:40px;border-radius:50%;border:1px solid var(--line);background:var(--ink);color:#fff;cursor:pointer;font-size:15px;font-weight:800;box-shadow:0 4px 14px rgba(0,0,0,.18);display:flex;align-items:center;justify-content:center;margin-left:auto;transition:.15s}
.sn-btn:hover{transform:scale(1.06)}
.sn-list{position:absolute;right:50px;top:50%;transform:translateY(-50%);width:150px;background:var(--panel);border:1px solid var(--line);border-radius:12px;box-shadow:0 8px 28px rgba(0,0,0,.14);padding:7px;display:none}
.sidenav.open .sn-list{display:block}
.sn-item{display:block;width:100%;text-align:left;padding:8px 10px;border:0;background:none;border-radius:7px;cursor:pointer;color:var(--muted);font-size:12px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sn-item:hover{background:var(--bg);color:var(--ink)}
.sn-item.on{background:var(--ink);color:#fff}
@media(max-width:760px){.sidenav{display:none}}
.sig-grid{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;margin-bottom:12px}
@media(max-width:760px){.sig-grid{grid-template-columns:1fr}}
.sig-card{border:1px solid var(--line);border-radius:10px;padding:11px 12px;background:#fff}
.sig-card h4{margin:0 0 8px;font-size:13px}
.sig-card .srow{display:flex;justify-content:space-between;font-size:12px;padding:4px 0;border-bottom:1px solid #f4f4f5}
.sig-card .srow:last-child{border:0}
.sig-card .srow b{font-size:13px}
.sig-note{background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:10px 12px;font-size:12px;line-height:1.7;margin-bottom:10px}
.sig-note b{color:var(--gold)}
.sig-select{padding:6px 10px;border:1px solid var(--line);border-radius:7px;font-size:12px;background:#fff;max-width:100%}
.recent-sig{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:11px;color:var(--muted);padding:5px 0;border-bottom:1px solid #f4f4f5}
.recent-sig b{color:var(--ink)}
.bsig-top{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px}
.bsig-badge{font-size:12px;font-weight:800;padding:4px 10px;border-radius:999px;background:#fef2f2;color:var(--red);border:1px solid #fecaca}
.bsig-badge.hold{background:#eff6ff;color:var(--blue);border-color:#bfdbfe}
.bsig-badge.safe{background:#f4f4f5;color:var(--muted);border-color:var(--line)}
.bsig-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
@media(max-width:760px){.bsig-grid{grid-template-columns:1fr 1fr}}
.bsig-kv{border:1px solid var(--line);border-radius:9px;padding:9px 11px;background:#fff}
.bsig-kv .k{font-size:11px;color:var(--muted);margin-bottom:4px}
.bsig-kv .v{font-size:15px;font-weight:800}
/* 买卖信号实时判定面板 */
.live-wrap{margin-top:4px}
.live-banner{background:linear-gradient(90deg,#fff7ed,#fffbeb);border:1px solid #fed7aa;border-radius:10px;padding:10px 13px;font-size:12px;line-height:1.7;margin-bottom:14px;color:#92400e}
.live-banner b{color:#b45309}
.live-banner .lv-date{float:right;font-weight:800;color:#78350f}
.iopv-alert{background:linear-gradient(90deg,#fef2f2,#fff1f2);border:1px solid #fecaca;border-left:4px solid #dc2626;border-radius:9px;padding:10px 13px;font-size:12px;line-height:1.7;margin-bottom:13px;color:#991b1b}
.iopv-alert b{color:#b91c1c}
.live-sec-title{display:flex;align-items:center;gap:8px;font-size:14px;font-weight:800;margin:16px 0 10px;color:var(--ink)}
.live-sec-title .live-dot{width:8px;height:8px;border-radius:50%;background:var(--red);box-shadow:0 0 0 4px rgba(239,68,68,.12)}
.live-sec-title .live-sub{font-size:11px;color:var(--muted);font-weight:500}
/* 当前持仓醒目条 */
.hold-spotlight{display:flex;align-items:center;gap:12px;flex-wrap:wrap;border:1px solid var(--blue);border-left:5px solid var(--blue);border-radius:11px;padding:11px 15px;background:linear-gradient(90deg,#eff6ff,#f8fafc);margin:0 0 12px}
.hold-spotlight.empty{border-color:var(--line);border-left-color:var(--muted);background:linear-gradient(90deg,#fafafa,#fff)}
.hold-spotlight .hs-tag{font-size:11px;font-weight:900;color:#fff;background:var(--blue);padding:3px 10px;border-radius:999px;letter-spacing:.5px;white-space:nowrap}
.hold-spotlight.empty .hs-tag{background:var(--muted)}
.hold-spotlight .hs-name{font-size:19px;font-weight:900;color:var(--ink);letter-spacing:.5px}
.hold-spotlight .hs-code{font-size:13px;color:var(--muted);font-weight:700;margin-left:6px}
.hold-spotlight .hs-metrics{display:flex;gap:18px;flex-wrap:wrap;margin-left:auto}
.hold-spotlight .hs-metrics>div{font-size:11px;color:var(--muted);text-align:right;white-space:nowrap}
.hold-spotlight .hs-metrics b{display:block;font-size:15px;font-weight:900;color:var(--ink);font-variant-numeric:tabular-nums;margin-top:2px}
/* 买入判定 */
.live-buy-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px}
.live-verdict{font-size:14px;font-weight:800;padding:6px 12px;border-radius:9px}
.live-verdict.ok{background:#fef2f2;color:var(--red);border:1px solid #fecaca}
.live-verdict.wait{background:#eff6ff;color:var(--blue);border:1px solid #bfdbfe}
.live-verdict.stop{background:#f4f4f5;color:var(--muted);border:1px solid var(--line)}
.live-checks{display:grid;grid-template-columns:repeat(2,1fr);gap:7px}
@media(max-width:760px){.live-checks{grid-template-columns:1fr}}
.live-check{display:flex;align-items:center;gap:8px;border:1px solid var(--line);border-radius:8px;padding:8px 10px;background:#fff;font-size:12px}
.live-check .ck-ico{width:18px;height:18px;flex:0 0 18px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:900;color:#fff}
.live-check.pass .ck-ico{background:#16a34a}
.live-check.fail .ck-ico{background:#dc2626}
.live-check .ck-name{flex:1;color:var(--ink);font-weight:700}
.live-check .ck-val{color:var(--muted);font-variant-numeric:tabular-nums}
/* 卖出7条 */
.live-sell-list{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
@media(max-width:760px){.live-sell-list{grid-template-columns:1fr}}
.live-sell{display:grid;grid-template-columns:64px 1fr 176px;align-items:center;gap:10px;border:1px solid var(--line);border-radius:10px;padding:10px 12px;background:#fff}
@media(max-width:760px){.live-sell{grid-template-columns:56px 1fr;}.live-sell .ls-meter{grid-column:1/-1}}
.live-sell.touch{border-color:#fecaca;background:#fff5f5}
.live-sell.off{opacity:.55}
.ls-id{font-size:11px;font-weight:800;color:#fff;background:#3f3f46;border-radius:6px;padding:4px 6px;text-align:center;white-space:nowrap}
.live-sell.touch .ls-id{background:var(--red)}
.live-sell.off .ls-id{background:#a1a1aa}
.ls-main{min-width:0}
.ls-name{font-size:13px;font-weight:800;color:var(--ink);margin-bottom:3px}
.ls-meta{font-size:11px;color:var(--muted);font-variant-numeric:tabular-nums}
.ls-meta .sep{margin:0 5px;color:#d4d4d8}
.ls-streak{display:inline-block;font-size:10px;font-weight:800;padding:1px 6px;border-radius:999px;margin-left:6px}
.ls-streak.s0{background:#f4f4f5;color:#71717a}
.ls-streak.s1{background:#fef9c3;color:#854d0e}
.ls-streak.s2{background:#fee2e2;color:#b91c1c}
.ls-meter{text-align:right}
.ls-dist{font-size:12px;font-weight:800;color:#b45309;white-space:normal;line-height:1.45;word-break:break-all}
.live-sell.touch .ls-dist{color:var(--red)}
.live-sell.off .ls-dist{color:#a1a1aa}
.ls-bar{height:5px;border-radius:999px;background:#f4f4f5;margin-top:5px;overflow:hidden}
.ls-bar i{display:block;height:100%;border-radius:999px;background:linear-gradient(90deg,#fbbf24,#ef4444)}
.src-tag{display:inline-block;font-size:9px;line-height:1.4;padding:0 4px;border-radius:3px;margin-left:5px;vertical-align:1px;font-weight:700;white-space:nowrap}
.src-live{background:#ecfdf5;color:#047857;border:1px solid #a7f3d0}
.src-snap{background:#f4f4f5;color:#71717a;border:1px solid #e4e4e7}
.src-mix{background:#fffbeb;color:#b45309;border:1px solid #fde68a}
.live-foot{font-size:11px;color:var(--muted);line-height:1.8;margin-top:12px;border-top:1px dashed var(--line);padding-top:10px}
/* 动量轮动 · 第一阶段规则审查 */
.audit-stage{background:#fff7ed;border:1px solid #fed7aa;border-radius:12px;padding:13px 15px;margin-bottom:14px;font-size:13px;line-height:1.75}
.audit-stage b{color:var(--gold)}
.audit-stage .pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11px;font-weight:800;margin-right:7px;background:var(--gold);color:#fff}
.audit-flow{display:flex;flex-wrap:wrap;gap:7px;margin:9px 0 2px}
.audit-flow span{background:#fff;border:1px solid var(--line);border-radius:8px;padding:6px 10px;font-size:12px;color:var(--muted)}
.audit-flow span b{color:var(--ink)}
.issue{border:1px solid var(--line);border-left-width:4px;border-radius:9px;padding:11px 13px;margin-bottom:10px;background:#fff;font-size:12px;line-height:1.7}
.issue h4{margin:0 0 6px;font-size:13px;font-weight:800}
.issue .lv{display:inline-block;font-size:10px;font-weight:800;padding:1px 7px;border-radius:5px;margin-right:7px;vertical-align:1px}
.issue p{margin:5px 0;color:var(--muted)}
.issue p b{color:var(--ink)}
.issue .q{background:#fafafa;border-radius:6px;padding:6px 9px;margin:5px 0;color:var(--ink);font-size:11px}
.issue .fix{background:#ecfdf5;border-left:3px solid var(--green);border-radius:0 6px 6px 0;padding:6px 9px;margin-top:7px;color:#065f46}
.issue .fix b{color:var(--green)}
.issue.crit{border-left-color:var(--red)}.issue.crit .lv{background:#fef2f2;color:var(--red)}
.issue.amb{border-left-color:var(--gold)}.issue.amb .lv{background:#fffbeb;color:var(--gold)}
.issue.trap{border-left-color:var(--blue)}.issue.trap .lv{background:#eff6ff;color:var(--blue)}
.mom-fold{border:1px solid var(--line);border-radius:12px;background:var(--panel);padding:10px 14px;margin-top:14px}
.mom-fold summary{cursor:pointer;font-weight:800;font-size:13px;color:var(--blue);padding:4px 0;list-style:none;user-select:none}
.mom-fold summary::-webkit-details-marker{display:none}
.mom-fold summary::before{content:'▸ ';color:var(--blue)}
.mom-fold[open] summary::before{content:'▾ '}
.mom-fold[open] summary{margin-bottom:12px;border-bottom:1px solid var(--line);padding-bottom:10px}
.audit-stage.v11{background:#ecfdf5;border-color:#a7f3d0}
.audit-stage.v11 b{color:var(--green)}
.audit-stage.v11 .pill{background:var(--green)}
.audit-stage .ver-line{display:block;margin-top:8px;padding-top:7px;border-top:1px solid #a7f3d0;font-size:11px;color:var(--muted)}
.tag{display:inline-block;font-size:10px;font-weight:800;padding:1px 7px;border-radius:5px;margin-right:6px;vertical-align:1px;white-space:nowrap}
.tag.ok{background:#ecfdf5;color:var(--green)}
.tag.part{background:#fffbeb;color:var(--gold)}
.tag.todo{background:#eff6ff;color:var(--blue)}
.rv-table td,.rv-table th{white-space:normal;vertical-align:top;line-height:1.65}
.rv-table td{font-size:12px}
</style></head><body>
<div class="shell">
<div class="hero" id="sec-hero"><span class="eyebrow">ETF RELATIVE PRICE STRENGTH</span><h1>ETF RPS 趋势轮动看板</h1><span class="meta" id="meta"></span></div>
<div class="rt-bar" id="rtBar">
<button class="rt-btn" id="rtBtn" onclick="refreshLive()">⟳ 刷新实时行情</button>
<span class="rt-status" id="rtStatus">尚未刷新 · 上方「后台数据更新于」为 RPS/排名/信号的判定时间</span>
<span class="rt-note">现价/涨跌实时拉取；判定区现价项随之重算，趋势/评分/排名保持收盘快照；不改 RPS / 排名 / 信号</span>
</div>
<div class="main-tabs" id="mainTabs"><button data-pane="daily" class="on">每日观察</button><button data-pane="strategy">RPS轮动</button><button data-pane="momentum">动量轮动</button></div>
<div class="tabpane on" id="pane-daily">
<div class="panel" id="sec-decision"><h2>今日主线速览 <span id="decisionStamp" style="font-size:11px;font-weight:400"></span></h2><div id="decision"></div></div>
<div class="panel" id="sec-alerts"><h2>短线异动预警 <span id="alertsStamp" style="font-size:11px;font-weight:400"></span></h2><div class="alert-grid" id="alerts"></div></div>
<div class="panel" id="sec-rank">
<div class="rank-head"><h2 style="margin:0">ETF 强度榜</h2><div class="rt-sw" id="rankViewSw"><button data-view="strong" class="on">强度榜</button><button data-view="trend">趋势榜</button></div></div>
<div class="rank-intro" id="rankIntro"></div>
<div class="rank-tabs" id="tabs"></div>
<div class="table-scroll"><table class="rank-table" id="rankTable"></table></div>
<div class="note" id="rankNote"></div>
<details class="metric-doc"><summary>指标说明 · 趋势分 = RPS20×连续强势天数 + RPS20×连续前10天数×0.5（全看板统一口径，点开看全部列与买卖用法）</summary>
<div class="mdoc-body">
<p><b>趋势分（全看板统一口径）</b> = RPS20 × 连续(RPS20≥90)天数 + RPS20 × 连续前10天数 × 0.5。<br>
例：RPS20=98、连续强势 4 天、连续前10 3 天 → 98×4 + 98×3×0.5 = <b>539</b> 分。分数越高＝短期爆发强且持续越久。此公式与「RPS轮动」下单信号、候选榜、历史日报归档<b>完全相同</b>，各处数字可直接比较。</p>
<div class="warn"><b>2026-12-13 口径统一</b>：趋势分公式（RPS20×连续强势天数 + RPS20×连续前10天数×0.5）在<b>需要排中周期动能</b>的地方统一使用——每日排名快照、历史日报归档、RPS轮动买入信号、强度榜的「趋势榜」视图，数字可直接比较。<b>例外（2026-12-14 改）</b>：强度榜默认「强度榜」视图按所选 RPS 周期排序、不按趋势分；短线异动的潜伏/确认池按 RPS5/RPS3 短周期排序并<b>不显示趋势分</b>（趋势分吃 RPS20，不适合给中期未转强的短周期观察标的排序）。趋势分高只说明动能强，能否买入仍须满足完整买入条件（RPS20&gt;95、RPS60&gt;80、连续3日进前5、溢价≤5%）。</div>
<table><thead><tr><th>列</th><th>含义</th><th>怎么用</th></tr></thead><tbody>
<tr><td>#</td><td>按当前切换的 RPS 周期在候选池内降序排名，1 最强</td><td>看池内相对位置，不代表绝对涨幅</td></tr>
<tr><td>代码 ↑↓</td><td>↑n＝比上一交易日上升 n 名，↓n＝下降 n 名，–＝不变</td><td>排名上升且强势天数增加＝动能改善</td></tr>
<tr><td>名称 / 主题</td><td>行情源简称；主题按名称关键词归类，不是申万行业分类</td><td>同主题多只时优先成交额大的，回避流动性差的品种</td></tr>
<tr><td>RPS3 / 5 / 10 / 20 / 50 / 60 / 120 / 250</td><td>近 n 个交易日涨幅在池内的百分位（0–100），100＝最强，90≈前 10%</td><td>短周期看启动速度，长周期看趋势厚度；RPS 是相对强弱，普跌行情里也可能出现高分</td></tr>
<tr><td>强势天数</td><td><b>按当前所选周期动态计算</b>：连续 N 个交易日「该周期 RPS ≥ 90」（含当日）。切换顶部 RPS3 / RPS5 / … 标签时会按对应周期重新数，所以同一只 ETF 在不同周期下天数会变（如旅游ETF富国 RPS3=4 天、RPS5=3 天：RPS3 看近3日、反应更快更早站上90，RPS5 窗口更长、更早的弱势日会打断连续）。它衡量的是「相对强度持续了多久」，不是绝对涨幅</td><td>短周期天数多＝近期爆发快；长周期天数多＝趋势更扎实；两者都≥3 天＝短中期共振。≥3 天进入「启动期」，1–2 天只算观察</td></tr>
<tr><td>信号</td><td>持有 / 建仓 / 观察 / 回避，由「阶段」映射而来</td><td>「建仓」≠立刻下单，实际下单要看RPS轮动的买入信号</td></tr>
<tr><td>阶段</td><td><b>按当前所选周期判定</b>：下跌趋势（当前周期 RPS&lt;60）、启动期（当前周期 RPS≥90 且强势≥3天）、观察期（当前周期 RPS≥80 但强势不足）、分歧期（RPS 60–80 且排名前20）、退潮期（跌出前20 且 RPS≥60）、主升浪（当前周期 RPS≥90 且强势≥10天）</td><td>优先启动期 / 观察期，回避下跌趋势与退潮期</td></tr>
<tr><td>趋势分</td><td>RPS20 × 连续(RPS20≥90)天数 + RPS20 × 连续前10天数 × 0.5（固定按 RPS20 口径，不随所选周期变；与候选榜/买入信号/历史归档同口径）</td><td>仅在切换到「趋势榜」视图时按此排序；默认「强度榜」视图按所选 RPS 周期排序。分数高说明中期动能强且持续，可与候选榜/买入信号直接对比</td></tr>
</tbody></table>
<p><b>本页其他指标</b>：<br>
• <b>短线异动预警</b>：潜伏＝RPS5≥85 且 RPS10≥70 但 RPS20&lt;60（早于趋势形成、中期未转强），按 RPS5 降序；确认＝RPS3≥90、RPS5≥85、RPS10≥80 <b>且 RPS20≥80</b>（多周期共振且中期已转强），按 RPS3 降序。两池互斥、均为观察名单<b>非买入信号</b>，且无趋势分评分（趋势分吃 R20，不适合作短周期观察排序）。5日/10日＝实际涨幅，下方进度条＝RPS5 强度（满格 100）。<br>
• <b>主题地图</b>：统计 RPS20 前 40 只 ETF 的主题分布；「N只」为主题内数量，「RPS均」为主题内 RPS20 均值，红色标签表示均值≥90。<br>
• <b>历史日报归档</b>：每日<b>全池按趋势分取前十</b>的快照（与候选榜/买入信号同口径，不再只看 RPS20 前十，趋势分高但 RPS20 略低的标的也会收录，行号可直接与候选榜"昨N"对照），按趋势分（RPS20×连续强势天数 + RPS20×连续前10天数×0.5）倒序，并附 10/20 日涨幅%，可点击日期回看，用来观察主线是否持续。<br>
• <b>买入信号归档</b>：近 30 个交易日每日<b>合格信号</b>的回溯（实盘口径，可点日期切换），＝当日完整买入条件（RPS20&gt;95、RPS60&gt;80、连续≥3日进前5、溢价≤5%）筛出的<b>全部合格候选按趋势分倒序列出</b>；前10日涨幅&gt;15% 的标「追高作废」，当天一个都没有则显示「无合格信号」。附趋势分/RPS20/RPS60/进前5天数/前10日涨幅与状态，方便查历史信号为何有效或被废。只记 30 天、只记截面信号（不叠加持仓状态）。<b>溢价列已移除</b>，筛选时仍按溢价≤5% 剔除：<b>最新一日用实时 IOPV（现价/IOPV−1，与实盘判定卡当日同口径）</b>，历史日无 IOPV 存档、仍用单位净值（滞后、仅回溯参考）。</p>
<p><b>使用顺序</b>：先在强度榜 / 预警里找方向和强势天数 → 再到「RPS轮动」看有没有待买信号 → 由买入信号和卖出条件决定实际操作。</p>
</div></details>
</div>
<div class="panel" id="sec-map"><h2>主题地图 · 前40</h2><div id="map"></div></div>
<div class="panel" id="sec-archive"><h2>历史日报归档</h2><div class="arch-date" id="archDates"></div><div class="scroll"><table id="archTable"></table></div><div class="note" id="archNote"></div></div>
<div class="panel" id="sec-calc"><h2>ETF 卖出条件计算器 · 个人成本版 <span style="font-size:11px;color:var(--muted);font-weight:400">输入你的持仓成本，按现役三段式卖出条件判定 · 与看板口径一致</span></h2><iframe id="calcFrame" title="ETF卖出条件计算器" sandbox="allow-scripts allow-same-origin allow-popups" srcdoc="__CALC_SRCDOC__" style="width:100%;height:1180px;border:0;border-radius:10px;background:#fff" loading="lazy"></iframe></div>
<div class="panel use-card" id="sec-usage">
<h2>策略适用性速查表 <span style="font-size:11px;color:var(--muted);font-weight:400">点击展开 · 126池 / 无费逐日复利 / premium OFF 曲线 · 现役三段式 gain 口径（2027-01-01 全历史统一重算）· 隔离研究结论，非实盘承诺</span></h2>
<div class="note" style="font-size:11px;margin-bottom:8px">按面板上的名字整理；表格默认收起，点击下方标题展开。买点仍以策略页收盘信号为准。数字已按现役三段式 gain 口径重算，替换旧退出口径；锁利更早触发，绝对收益普遍低于旧口径。</div>
<details class="use-detail"><summary>点击展开：牛 / 熊 / 震荡 / 极端上涨 / 极端下跌 · 各适合看哪档（可多选）</summary>
<div class="use-body">
<table><thead><tr><th>市况</th><th>适合看 / 主用（面板名字）</th><th>次选 / 仅观察</th><th>关键数据（中位数或胜率 / 均值，%；现役三段式）</th><th>备注</th></tr></thead><tbody>
<tr><td><span class="use-tab">牛市</span></td><td><b>RPS「基准+拦截版」</b></td><td>RPS「高开+拦截版（防追高）」；动量「高开+拦截版（现役）」仅观察</td><td>RPS基准 <span class="up">+78.2</span>；RPS高开 +35.9；动量高开 +23.4；动量「基准版（对照）」 +20.7</td><td>牛市高开会误杀强势启动，RPS基准版中位仍碾压；动量两版只是能跟涨、不是最优</td></tr>
<tr><td><span class="use-tab bear">熊市</span></td><td><b>RPS「高开+拦截版（防追高）」</b>、<b>RPS「基准+拦截版」</b></td><td>动量「高开+拦截版（现役）」偏弱，仅个别结构市观察</td><td>RPS高开 <span class="up">+14.6</span>（均 +44.8）；RPS基准 +11.0（均 +31.9）；动量高开 <span class="down">−1.8</span>（均 +17.2）；动量对照 <span class="down">−11.3</span>（均 −1.4）</td><td>熊市 RPS 两版中位明显强于动量（动量两版中位转负）；高开版略偏防御</td></tr>
<tr><td><span class="use-tab shock">震荡市</span></td><td><b>动量「高开+拦截版（现役）」</b></td><td>动量「基准版（对照）」仅看对照；RPS 两版不建议主用</td><td>动量高开 <span class="up">+12.2</span>（胜率 50%，两年 +30.1 / −5.7）；RPS基准 <span class="down">−16.5</span>；RPS高开 <span class="down">−15.1</span>；动量对照 <span class="down">−18.3</span></td><td>四档里唯一正收益，但优势较旧口径大幅收窄（旧 +37.4 两年全胜 → 现役 +12.2 胜率 50%）；震荡市不要把 RPS 两版当主策略</td></tr>
<tr><td>极端上涨</td><td><b>动量「高开+拦截版（现役）」</b>（均值最高）</td><td>RPS 两版胜率高但均值低，可观察</td><td>动量高开 <span class="up">77.3% / +32.2</span>；动量对照 72.7% / +27.8；RPS两版 81.8% / +25.5、+26.6</td><td>动量均值最高但胜率略低于 RPS；V型反弹里动量吃到、RPS 均值被结构性单段撑高，看胜率更靠谱（旧口径全胜已不成立）</td></tr>
<tr><td>极端下跌</td><td><b>RPS「高开+拦截版（防追高）」</b></td><td>RPS「基准+拦截版」次选；动量「高开+拦截版（现役）」仅观察</td><td>RPS高开 <span class="up">40.9% / +0.79 / 最差 −25.2</span>；RPS基准 40.9% / −0.03 / −29.2；动量高开 9.1% / −4.37 / −31.0；动量对照 4.5% / −5.30 / −32.2</td><td>防极端大跌仍首选 RPS 高开；但 2026-06-26～11-26 创业板 −47.4% 那段 RPS 高开 <span class="down">−0.30%</span>（旧口径 +8.65%），已是"亏得最少"而非正收益</td></tr>
</tbody></table>
<p><b>补充 5 点</b>：<br>
① 名字统一：动量档叫「高开+拦截版（现役）」/「基准版（对照）」；RPS 档叫「基准+拦截版」/「高开+拦截版（防追高）」（实时判定区标“现役高开+拦截版”）；RPS「基准+T日收盘（前视理想）」与动量/RPS 两区共有的「基准+T日收盘+信号换仓（前视理想）」均为参考备用档，不在本表主用。<br>
② 前视理想档位置：T日收盘档按信号日收盘价买入（假设约14:55出信号即按收盘价成交，含前视、仅作理论上限参考、不可实盘）；「+信号换仓」档再叠加“每日买入候选≠持仓即同日收盘卖出+同价换入（原风控优先）”。两者都不是三态主表里的现役档，当前不改现役配置（现役仍为T+1开盘买），仅作参考备用。<br>
③ 共振（RPS截面信号 ∩ 动量BUY）作为置信度加分项，不与三档并列、不改变市态选档结论。<br>
④ 判断尺：牛/熊/震荡按沪深300年度涨跌（牛 &gt;+15%、熊 &lt;−10%、其余震荡）；极端按 20/60/120 日滚动窗口。结论是方向性参考，不建议按市态频繁切换版本。<br>
⑤ 口径边界：表格收益为 premium OFF / 无费 / 收盘成交、现役三段式 gain 口径（2026-12-20 重算，数据源 etf_rps/data/regime_bstage_compare.json）；实盘信号仍有 溢价≤5%、高开&gt;1%放弃、run10&gt;15%拦截。样本有限（牛3年、震荡2年、极端涨跌各22段），2026“指数熊≠个股熊”。</p>
<div class="warn">局限：以上为隔离回测研究结论，非实盘收益承诺；gain 修正后锁利更早触发、绝对收益普遍下移（旧"震荡动量高开两年全胜""暴跌段 RPS 高开正收益"已不成立）；样本有限且存在幸存者偏差，宽基年度涨跌刻画轮动策略本身有局限，切勿按单一指标机械切换。</div>
</div></details>
</div>

</div>
<div class="tabpane" id="pane-strategy">
<details class="metric-doc"><summary>策略指标说明 · 趋势分 = RPS20×强势天数 + RPS20×连续前10×0.5（全看板统一口径，点开看买卖规则与统计口径）</summary>
<div class="mdoc-body">
<table><thead><tr><th>趋势分口径</th><th>公式</th><th>用在哪</th></tr></thead><tbody>
<tr><td><b>统一趋势分（唯一公式）</b></td><td><b>RPS20 × 连续(RPS20≥90)天数 + RPS20 × 连续前10天数 × 0.5</b></td><td>用在中周期动能排序：每日排名快照、历史日报归档、回测选股、买入信号排序、强度榜「趋势榜」视图——同公式可直接比较。<b>不用</b>于强度榜默认视图（按所选 RPS 周期）与短线潜伏/确认池（按 RPS5/RPS3，无评分）</td></tr>
</tbody></table>
<p style="color:var(--muted);font-size:11px">2026-12-13 起废弃原"八周期 RPS 之和 + 强势天数×6 + 连续前10天数×4"口径，全看板统一为上述策略口径。此改动只影响展示数字，<b>不影响回测收益与净值曲线</b>。</p>
<p>例：RPS20=98、连续强势 4 天、连续前10 3 天 → 98×4 + 98×3×0.5 = <b>539</b> 分。连续天数会中断重算，所以分数变化比单看 RPS 更敏感。</p>
<p><b>买入</b>：RPS20&gt;95 且 RPS60&gt;80，且连续 3 个交易日进入 RPS20 前 5；多只同时合格时按趋势分降序，<b>信号日溢价率（收盘价/单位净值−1）&gt;5% 的候选剔除后顺延下一名</b>（2026-12-10 落地；净值缺失不过滤）。T 日收盘确认，<b>T+1 开盘价成交</b>，买入当天不可卖（T+0 品种除外）。高开过滤版额外要求开盘涨幅≤1%，超过则放弃信号。</p>
<p><b>卖出（三段式，2026-12-20 起现役）</b>：① 收益≤−8% 固定止损；② 浮盈&lt;5% 且<b>最高收盘价</b>回撤≥6% 守本；③ 浮盈≥5% 且最高收盘价回撤≥4% 锁利；另叠加收盘价跌破 MA20。peak 用<b>最高收盘价</b>（不用盘中高价，防插针），按当日收盘判定；触发后资金<b>留作现金</b>（零收益、无交易成本），实盘货币 ETF 停泊用户自行操作。</p>
<p><b>一句话用法</b>：有买入信号 → 下一交易日开盘按信号 ETF 调仓；无信号 → 继续持有并盯三段式风控/MA20；触发卖出 → 转现金等待新信号。</p>
</div></details>
<div class="panel" id="sec-strategy-live"><h2>卖出信号实时判定 <span style="font-size:11px;color:var(--muted);font-weight:400">仅预判 · 对当前持仓逐条判定 · 触发当日收盘成交 · 盘中未收盘会变动</span></h2>
<div id="rotLive"></div></div>
<div class="panel" id="sec-buy"><h2>买入信号 <span id="buySigStamp" style="font-size:11px;font-weight:400"></span></h2><div id="buySignal"></div></div>
<div class="panel" id="sec-replay"><h2>RPS轮动回测 <span id="replayMeta" style="font-size:11px;color:var(--muted);font-weight:400">趋势分选股 · 三段式风控/破MA20卖出</span></h2>
<div class="replay-tabs" id="replayTabs"></div><div class="range-tabs" id="rangeTabs"></div><div class="bench-sel" id="replayBench"></div><div id="replay"></div></div>
<div class="panel" id="sec-sigarch"><h2>买入信号归档 <span style="font-size:11px;color:var(--muted);font-weight:400">近30个交易日 · 实盘口径（完整买入条件 + 溢价≤5%过滤 + 前10日涨幅拦截）· 按日期切换</span></h2><div class="tabs" id="sigArchDates"></div><div class="scroll"><table id="sigArchTable"></table></div><div class="note" id="sigArchNote"></div></div>
</div>
<div class="tabpane" id="pane-momentum"><div class="panel" id="sec-mom-live"><h2>卖出信号实时判定 <span style="font-size:11px;color:var(--muted);font-weight:400">仅预判 · 对当前持仓逐条判定 · 触发当日收盘成交 · 盘中未收盘会变动</span></h2>
<div class="note" style="margin-top:0"><b>末日预警 ≠ 成交回报</b>：本卡按最新交易日收盘截面即时判定，末日触发即亮「已触发」；但「交易明细」由回测循环产出，末日无 T+1 数据、不生成信号，该笔卖出会在<b>下一交易日数据入库后回补</b>进明细（按触发日收盘价成交）。所以「判定卡已触发、明细当天还看不到卖出」是正常的一天时间差，不是漏记。</div>
<div id="momLive"></div></div>

<div class="panel" id="sec-mom-perf"><h2>回测绩效总览 <span style="font-size:11px;color:var(--muted);font-weight:400" id="momPerfMeta">第二阶段 · 固定参数基准</span></h2>
<div id="momStatus"></div>
<div id="momPerf"></div>
<div class="note" id="momPerfNote"></div></div>

<div class="panel" id="sec-mom-curves"><h2>净值曲线 <span style="font-size:11px;color:var(--muted);font-weight:400" id="momCurveMeta">固定参数 · 2025-01 起 · premium OFF 裸口径</span></h2>
<div class="note" style="font-size:11px;margin-bottom:8px">回测收益曲线统一采用 <b>premium OFF（不剔除溢价）</b>裸口径，衡量策略本身表现；实盘买入信号仍保留「溢价&gt;5% 放弃并顺延」闸门（见实时判定页）。两者分工：回测看策略裸表现、实盘多一道防追高保护。</div>
<div class="replay-tabs" id="momRangeTabs"></div>
<div class="bench-sel" id="momBench"></div>
<div id="momCurve"></div>
</div>

<div class="panel" id="sec-mom-trades"><h2>交易明细 <span style="font-size:11px;color:var(--muted);font-weight:400">买入T日收盘信号→T+1开盘成交 / 卖出触发当日收盘成交 · 轮次卡片（同RPS轮动）· 末日触发的卖出于次日数据入库后回补</span></h2>
<div class="tabs" id="momTradeTabs"></div>
<div class="scroll" style="max-height:520px;overflow:auto"><div id="momTrades"></div></div>
<div class="note" id="momTradesNote"></div></div>

<div class="panel" id="sec-mom-ranking"><h2>每日排名快照 <span style="font-size:11px;color:var(--muted);font-weight:400">各交易日 Top10 · 五指标评分</span></h2>
<div class="tabs" id="momRankDates"></div>
<div class="scroll" style="max-height:420px;overflow:auto"><table id="momRankTable"></table></div>
<div class="note" id="momRankNote"></div></div>

</div>
<div class="footer" id="footer"></div>
<div class="sidenav" id="sidenav">
<button class="sn-btn" id="snBtn" title="模块导航">☰</button>
<div class="sn-list" id="snList"></div>
</div>
<script>
const D = __DATA__;
const PERIODS=[3,5,10,20,50,60,120,250];
const LABELS={3:'RPS3',5:'RPS5',10:'RPS10',20:'RPS20',50:'RPS50',60:'RPS60',120:'RPS120',250:'RPS250'};
let curPeriod=3;
const fmt=(v)=>Number(v||0).toFixed(1);
const fmt2=(v)=>Number(v||0).toFixed(2);  // 收益率专用：保留2位小数（与行情软件对齐）
const cls=(v)=>v>0?'up':(v<0?'down':'');
// 追高观察标记：连榜天数 + 前10日涨幅（标在「可下单候选榜」榜首，纯数字、不分级变色，不改判定口径）
function leadMark(B, gateNote){
  if(!B||!B.code)return '';
  const ld=(B.leadDays==null?0:B.leadDays), ru=(B.runup10!=null?B.runup10:B.runup20);
  const ldTitle='霸榜天数：该 ETF 连续多少个交易日稳居「过完门槛的可下单候选」第一名（RPS轮动=合格候选里趋势分第一／动量轮动=评分第一）。霸榜 1 天就标 1、2 天标 2，依此类推；仅作人工观察提示，不触发任何交易。';
  const ruTitle='前10日涨幅：信号日收盘 ÷ 10 个交易日前收盘 − 1，固定 10 日窗口、与霸榜天数无关。长历史验证显示前10日涨幅是唯一双策略均显著的负向因子（RPS r=−0.135、动量 r=−0.209），超过 15% 追高风险明显上升。';
  // 霸榜旁边直接可见的门槛说明：必须先过买入门槛才计入，某日未合格即中断重算（避免误当作"全池趋势分连续第一"）
  const gate=gateNote?`<span style="color:var(--muted);font-size:10px">${gateNote}</span>`:'';
  return `<span style="display:inline-flex;gap:6px 10px;flex-wrap:wrap;margin-top:4px;font-size:11px;align-items:center">`+
    `<span title="${ldTitle}" style="cursor:help;border:1px solid var(--border);border-radius:999px;padding:2px 8px">霸榜 <b>${ld}</b> 天 <span style="opacity:.6">ⓘ</span></span>`+
    gate+
    `<span title="${ruTitle}" style="cursor:help;border:1px solid var(--border);border-radius:999px;padding:2px 8px">前10日涨幅 <b>${ru==null?'—':(ru>0?'+':'')+fmt2(ru)+'%'}</b> <span style="opacity:.6">ⓘ</span></span>`+
    `</span>`;
}
// ===== 通用指数对比组件（RPS轮动/动量轮动两条曲线共用） =====
const INDEX_COLORS={'沪深300':'#7c3aed','上证50':'#0891b2','创业板指':'#db2777','中证500':'#ea580c','科创50':'#059669'};
const INDEX_NAMES=Object.keys(INDEX_COLORS).filter(k=>D.indexCurves&&D.indexCurves[k]);
// 渲染指数选择 chips；sel=Set(已选名字)，onChange 回调
function buildBenchSelector(containerId, sel, onChange){
  const box=document.getElementById(containerId);
  if(!box)return;
  if(!INDEX_NAMES.length){box.style.display='none';return;}
  box.innerHTML='<span class="bench-lab">指数对比</span>'+INDEX_NAMES.map(n=>
    `<button data-key="${n}" class="${sel.has(n)?'on':''}" style="${sel.has(n)?'':('color:'+INDEX_COLORS[n]+';border-color:'+INDEX_COLORS[n])}">${n}</button>`).join('');
  box.querySelectorAll('button').forEach(b=>b.onclick=()=>{
    const k=b.dataset.key;
    if(sel.has(k))sel.delete(k);else sel.add(k);
    buildBenchSelector(containerId,sel,onChange);
    onChange();
  });
}
// 依据日期数组，把勾选指数对齐成"起点=1"的归一序列；缺失日用前值填充
function benchSeries(dates, sel){
  const out=[];
  sel.forEach(name=>{
    const curve=D.indexCurves[name]||{};
    const ds=Object.keys(curve).sort();
    if(!ds.length)return;
    const baseIdx=nearestIdx(ds,dates[0]);
    if(baseIdx<0)return;
    const base=curve[ds[baseIdx]];
    let last=1; let ji=baseIdx;
    const vals=dates.map(d=>{
      while(ji+1<ds.length&&ds[ji+1]<=d){ji++;}
      if(ds[ji]<=d&&curve[ds[ji]])last=curve[ds[ji]]/base;
      return last;
    });
    out.push({name,color:INDEX_COLORS[name],vals});
  });
  return out;
}
function nearestIdx(ds,date){
  // 找 <= date 的最近交易日；没有则返回 0（首日对齐）
  let lo=0,hi=ds.length-1,ans=-1;
  while(lo<=hi){const m=(lo+hi)>>1;if(ds[m]<=date){ans=m;lo=m+1;}else hi=m-1;}
  return ans;
}
const arrow=(m)=>m>0?`<span style="color:var(--red)">↑${m}</span>`:m<0?`<span style="color:var(--green)">↓${-m}</span>`:'<span style="color:var(--muted)">–</span>';

// ===== 实时判定辅助: 现价项可重算, 趋势项保持收盘快照 =====
const SRCLIVE='<span class="src-tag src-live">实时</span>';
const SRCSNAP='<span class="src-tag src-snap">收盘快照</span>';
const SRCMIX='<span class="src-tag src-mix">峰值收盘·回撤实时</span>';
const numOf=(re,txt)=>{const m=String(txt==null?'':txt).match(re);return m?parseFloat(m[1]):null;};
const livePxOf=(code)=>{const q=RT[code];const p=q?parseFloat(q.px):NaN;return (isFinite(p)&&p>0)?p:null;};
// IOPV 实时溢价读取: 实时刷新值优先, 回退收盘 IOPV 快照。返回 {prem,iopv,live} 或 null。
const iopvOf=(code)=>{
  const q=RT[code];
  if(q&&q.prem!=null&&isFinite(q.prem)) return {prem:q.prem,iopv:q.iopv,live:true};
  const s=(D.iopvMap||{})[code];
  if(s&&s.prem!=null&&isFinite(s.prem)) return {prem:s.prem,iopv:s.iopv,live:false};
  return null;
};
// 溢价主展示: IOPV 实时口径; 无 IOPV 则回退单位净值 premium。>5% 醒目红色警告。
const PREM_LIMIT=5;
function premCell(code, fallbackPrem, extraTitle){
  const io=iopvOf(code);
  const v=io?io.prem:(fallbackPrem!=null?fallbackPrem:null);
  if(v==null) return '<span style="color:var(--muted)" title="IOPV/净值缺失，未取到溢价">'+(extraTitle||'—')+'</span>';
  const kind=io?'IOPV实时'+(io.live?'·已刷新':'·收盘定格'):'单位净值';
  const warn=v>PREM_LIMIT;
  const tag=io?(io.live?SRCLIVE:SRCSNAP):'';
  const title=(io?'现价/IOPV−1（'+kind+'）':'收盘价/单位净值−1')+(warn?'；>'+PREM_LIMIT+'% 高溢价，次日开盘勿追买':'');
  return `<span class="${warn?'down':'up'}" style="${warn?'font-weight:700':''}" title="${title}">${v>0?'+':''}${fmt2(v)}%${warn?' ⚠禁买':''}</span>${tag}`;
}
// 高溢价预警横幅: IOPV>5% 时醒目提示(避免次日开盘追高买入)
function iopvAlert(code, label){
  const io=iopvOf(code);
  if(!io||io.prem<=PREM_LIMIT) return '';
  const name=(label||'');
  return `<div class="iopv-alert">⚠ <b>高溢价预警</b>：${name} ${code} 当前 IOPV 溢价 <b>${io.prem>0?'+':''}${fmt2(io.prem)}%</b>（现价/IOPV−1，${io.live?'实时':'收盘定格'}），已超 ${PREM_LIMIT}% 闸门。<b>次日开盘请勿追买</b>，高溢价大概率回归，等溢价回落再择机介入。</div>`;
}
function momBasis(L){
  const B=L.buy||{},S=L.sells||[],P=L.position||{};
  const snapPx=Number(P.price)||0;
  const buyPx=Number(P.buyPx)||0;
  const peakGain=Number(P.peakGainPct)||0;
  const peakPx=buyPx*(1+peakGain/100);
  const f=(id)=>S.filter(x=>x.id===id)[0]||{};
  const chk=(k)=>(B.checks||[]).filter(c=>c.k===k)[0]||{};
  const ma20=numOf(/MA20=([\d.]+)/,f('趋势1').thr);
  const ma60=numOf(/MA60=([\d.]+)/,f('趋势2').thr);
  const ma20prev=numOf(/>([\d.]+)$/,chk('价格>20日前MA20').cur);
  const m1b=Number(B.m1)||0;
  const m1s=numOf(/([-\d.]+)%/,f('趋势3').cur);
  const p20b=(1+m1b/100)>0?snapPx/(1+m1b/100):0;
  const m1sUse=(m1s==null?m1b:m1s);
  const p20s=(1+m1sUse/100)>0?snapPx/(1+m1sUse/100):0;
  return {snapPx,buyPx,peakGain,peakPx,ma20,ma60,ma20prev,p20b,p20s,m1b,m1s:m1sUse};
}
function rotBasis(L){
  const H=L.holding||{},S=L.sells||[];
  const f=(id)=>S.filter(x=>x.id===id)[0]||{};
  const snapPx=Number(H.lastPx)||0;
  const buyPx=Number(H.buyPx)||0;
  const peakPx=Number(H.peak)||0;
  const ma20=numOf(/MA20=([\d.]+)/,f('跌破MA20').thr);
  return {snapPx,buyPx,peakPx,ma20};
}

// ===== 实时行情(只读展示层): 浏览器直连腾讯行情, 不改RPS/排名/信号/回测 =====
let RT={},RTTime='';
const symOf=(code)=> (code[0]==='5'?'sh':'sz')+code;
const liveCell=(code)=>{
  const q=RT[code];
  if(!q) return '<span style="color:var(--muted)">—</span>';
  const chgCls=q.chg>0?'up':(q.chg<0?'down':'');
  const sign=q.chg>0?'+':'';
  return `<span class="rt-live-px ${chgCls}">${q.px}</span><span class="rt-live-chg ${chgCls}">${sign}${q.chg}%</span>`;
};
async function refreshLive(){
  const btn=document.getElementById('rtBtn'), st=document.getElementById('rtStatus');
  if(!btn||!st)return;
  btn.disabled=true; st.className='rt-status'; st.textContent='正在拉取全池实时行情…';
  try{
    const codes=(D.rankings||[]).map(r=>r.code);
    if(!codes.length)throw new Error('无标的数据');
    // 分批, 每批 60 只, 降低单次URL长度
    const batches=[]; for(let i=0;i<codes.length;i+=60)batches.push(codes.slice(i,i+60));
    const next={};
    for(const b of batches){
      const url='https://qt.gtimg.cn/q='+b.map(symOf).join(',')+'&_='+Date.now();
      const resp=await fetch(url,{cache:'no-store'});
      if(!resp.ok)throw new Error('行情接口返回 '+resp.status);
      // 腾讯行情为 GBK 编码, 按字节解码避免名称乱码(本页只用价格/涨跌数字)
      const buf=await resp.arrayBuffer();
      const txt=new TextDecoder('gbk').decode(buf);
      txt.split(';').forEach(line=>{
        const m=line.match(/v_(?:sh|sz)(\d+)="([^"]*)"/);
        if(!m)return;
        const code=m[1], f=m[2].split('~');
        const px=parseFloat(f[3]), chg=parseFloat(f[32]);
        // IOPV实时估值: f[77]=IOPV溢价率%(现价/IOPV-1), f[78]=IOPV, f[81]=昨单位净值
        const iopv=parseFloat(f[78]), prem=parseFloat(f[77]), nav=parseFloat(f[81]);
        if(isFinite(px)&&px>0&&isFinite(chg)) next[code]={px:px.toFixed(3),chg:chg.toFixed(2),
          iopv:(isFinite(iopv)&&iopv>0)?iopv:null,
          prem:isFinite(prem)?prem:null,
          nav:(isFinite(nav)&&nav>0)?nav:null};
      });
    }
    if(!Object.keys(next).length)throw new Error('未解析到有效行情');
    RT=next;
    RTTime=new Date().toLocaleString('zh-CN',{hour12:false});
    st.className='rt-status ok';
    st.textContent=`✓ 实时行情刷新于 ${RTTime} · ${Object.keys(RT).length} 只 · 判定区现价项已重算；趋势/评分/排名仍为收盘快照`;
    renderTable();
    if(typeof renderRotLive==='function')renderRotLive();
    if(typeof renderMomLive==='function')renderMomLive();
  }catch(e){
    st.className='rt-status err';
    st.textContent='拉取失败：'+(e&&e.message||e)+'（请检查网络后重试）';
  }finally{
    btn.disabled=false;
  }
}

// ===== 主标签: 每日观察 / RPS轮动 =====
(function(){
  const bar=document.getElementById('mainTabs');
  if(!bar)return;
  const btns=bar.querySelectorAll('button');
  btns.forEach(b=>{b.onclick=()=>{
    const key=b.dataset.pane;
    btns.forEach(x=>x.classList.toggle('on',x===b));
    const d=document.getElementById('pane-daily'),s=document.getElementById('pane-strategy'),m=document.getElementById('pane-momentum');
    if(d)d.classList.toggle('on',key==='daily');
    if(s)s.classList.toggle('on',key==='strategy');
    if(m)m.classList.toggle('on',key==='momentum');
    window.scrollTo&&window.scrollTo(0,0);
  };});
})();

// ===== 悬浮导航: 随主标签切换模块, 点击平滑跳转, 滚动高亮当前 =====
(function(){
  const nav=document.getElementById('sidenav'),btn=document.getElementById('snBtn'),list=document.getElementById('snList');
  if(!nav||!btn||!list)return;
  const GROUPS={
    daily:[['sec-hero','顶部总览'],['sec-decision','今日主线速览'],['sec-alerts','短线异动预警'],['sec-rank','ETF 强度榜'],['sec-map','主题地图'],['sec-archive','历史日报归档'],['sec-calc','卖出条件计算器'],['sec-usage','策略适用性速查表']],
    strategy:[['sec-strategy-live','卖出信号实时判定'],['sec-buy','买入信号'],['sec-replay','RPS轮动回测'],['sec-sigarch','买入信号归档']],
    momentum:[['sec-mom-live','卖出信号实时判定'],['sec-mom-perf','回测绩效总览'],['sec-mom-curves','净值曲线'],['sec-mom-trades','交易明细'],['sec-mom-ranking','每日排名快照']]
  };
  let cur='daily';
  const activePane=()=>document.getElementById('pane-'+cur);
  const activeItems=()=>GROUPS[cur]||[];
  function render(){
    list.innerHTML=activeItems().map(([id,name])=>`<button class="sn-item" data-target="${id}">${name}</button>`).join('');
    list.querySelectorAll('.sn-item').forEach(b=>{b.onclick=()=>{
      const t=document.getElementById(b.dataset.target); if(!t)return;
      const y=t.getBoundingClientRect().top+window.pageYOffset-8;
      window.scrollTo({top:y,behavior:'smooth'});
      highlight(b.dataset.target);
      nav.classList.remove('open');
    };});
    highlight();
  }
  function highlight(forceId){
    let curId=forceId;
    if(!curId){
      const items=activeItems();
      curId=items[0]?items[0][0]:null;
      // 文档顺序里最后一个"顶部已滚过阈值"的模块 = 当前所在模块
      items.forEach(([id])=>{
        const e=document.getElementById(id);
        if(e && e.getBoundingClientRect().top<=120) curId=id;
      });
    }
    list.querySelectorAll('.sn-item').forEach(b=>b.classList.toggle('on',b.dataset.target===curId));
  }
  btn.onclick=(e)=>{e.stopPropagation();nav.classList.toggle('open');};
  document.addEventListener('click',(e)=>{if(!nav.contains(e.target))nav.classList.remove('open');});
  let tick=false;
  window.addEventListener('scroll',()=>{if(!tick){tick=true;requestAnimationFrame(()=>{highlight();tick=false;});}},{passive:true});
  // 监听主标签切换, 导航项跟着变
  const bar=document.getElementById('mainTabs');
  if(bar)bar.addEventListener('click',(e)=>{
    const b=e.target.closest('button'); if(!b)return;
    const key=b.dataset.pane;
    if(key&&key!==cur){cur=key;render();nav.classList.remove('open');}
  });
  render();
})();

(function(){
  const st=D.dataStamp||{};
  const meta=document.getElementById('meta');
  const stamp=st.fetchedAt?` · <span title="由后台定时/一键更新重算，会改变 RPS、排名与信号">后台数据更新于 ${st.fetchedAt}</span>${st.isLive?' <b style="color:var(--gold)">盘中实时·未收盘</b>':''}`:'';
  // 净值新鲜度: 溢价口径用收盘价/单位净值−1, 净值来自盘后数据常滞后交易日。滞后≥1日醒目提示。
  let navTip='';
  if(D.navDate && D.today){
    const _gap=Math.round((new Date(D.today+'T00:00:00')-new Date(D.navDate+'T00:00:00'))/86400000);
    navTip=_gap>0?` · <span style="color:var(--gold)" title="溢价=收盘价/单位净值−1；单位净值为盘后数据，通常滞后交易日。实盘请以交易软件实时 IOPV 为准">净值截至 ${D.navDate}（滞后 ${_gap} 日，溢价口径）</span>`:` · <span style="color:var(--muted)">净值截至 ${D.navDate}</span>`;
  }
  if(meta)meta.innerHTML=`交易日 ${D.today} · 候选池 ${D.poolSize} 只 · 8 周期 RPS${navTip}${stamp}`;
  // 盘中动态数据: 顶部醒目警示条, 避免把未收盘的RPS当成定稿
  if(st.isLive){
    const hero=document.getElementById('sec-hero');
    if(hero){
      const tip=document.createElement('div');
      tip.className='live-tip';
      tip.innerHTML='<b>⚠ 盘中实时数据</b>：RPS/排名/信号基于 <b>'+st.fetchedAt+'</b> 的后台更新（未收盘动态K线，会随抓取时点重算）；下方「刷新实时行情」只叠加现价与涨跌，不改任何判定。两个时间分别标注于本条与刷新状态栏。';
      hero.appendChild(tip);
    }
  }
})();
// 市场温度/建议仓位/Top10均RPS/风险等级区域已按需求移除

const DE=D.decision;
// 数据时点徽章: 盘中明确标注未收盘/非定稿(与买入信号同口径), 收盘后标注定稿
(function(){
  const ST=D.dataStamp||{};
  const html=ST.isLive
    ?'<b style="color:var(--gold)">⚠ 盘中未收盘 · 收盘前会变动</b>'
    :'<span style="color:var(--green)">✓ '+(ST.note||'收盘定稿')+'</span>';
  const d=document.getElementById('decisionStamp'),a=document.getElementById('alertsStamp');
  if(d)d.innerHTML=html;
  if(a)a.innerHTML=html;
})();
const CHG_DIR={
  new:  {a:'↑',c:'var(--red)',   label:'新晋前三'},
  up:   {a:'↑',c:'var(--red)',   label:'名次上升'},
  down: {a:'↓',c:'var(--green)', label:'名次下降'},
  out:  {a:'↓',c:'var(--green)', label:'跌出前三'},
  flat: {a:'→',c:'var(--muted)', label:'排名不变'},
};
const ML_MEM=DE.mainlineMembers||{};
const mlMembersHtml=DE.mainlines.map(t=>{
  const ms=ML_MEM[t]||[];
  const detail=ms.map(x=>x.name).join('、')||'（无成分明细）';
  const other=(t==='其他')?' <span class="fallback">[未命中任何主题关键词，归入此类]</span>':'';
  return `<div><b>${t}</b>：${detail}${other}</div>`;
}).join('');
const ST_MEM=DE.shortTermMembers||{};
const stMembersHtml=DE.shortTermMainlines.map(t=>{
  const ms=ST_MEM[t]||[];
  return `<div><b>${t}</b>：${ms.map(x=>x.name).join('、')||'（池内无成分）'}</div>`;
}).join('');
const chgHtml=(DE.weeklyChanges||[]).map(x=>{
  const d=CHG_DIR[x.dir]||CHG_DIR.flat;
  return `<span class="chg-tag" title="对比上一交易日：${d.label}">${x.t}<b class="arw" style="color:${d.c}">${d.a}</b></span>`;
}).join('');
const prevLine=(DE.prevMainlines||[]).length?`对比 ${DE.prevMainlines.join('、')}`:'对比上一交易日';
document.getElementById('decision').innerHTML=`
<div style="margin-bottom:10px"><b style="font-size:13px">中期主线</b> <div class="tags ml-tags" style="margin-top:6px">${DE.mainlines.map((t,i)=>`<span class="tag" title="成分见下方">${i+1}. ${t}</span>`).join('')}</div>
<div class="ml-members">${mlMembersHtml}</div></div>
<div style="margin-bottom:10px"><b style="font-size:13px">短线异动</b> <div class="tags" style="margin-top:6px">${DE.shortTermMainlines.map(t=>`<span class="tag b">${t}</span>`).join('')||'<span style="color:var(--muted);font-size:12px">暂无</span>'}</div>
<div class="ml-members">${stMembersHtml}</div></div>
<div style="margin-bottom:10px"><b style="font-size:13px">主线变化</b> <span style="color:var(--muted);font-size:11px">${prevLine} · 箭头＝主题排名变化（红↑升/绿↓降），非价格涨跌</span> <div class="tags" style="margin-top:6px">${chgHtml||'<span style="color:var(--muted);font-size:12px">无变化</span>'}</div></div>
<div class="note">${DE.mainlineRule}<br>${DE.mainlineChangeRule}<br>${DE.shortTermRule}</div>`;

function alertBox(title,items,rule,clsName){
  return `<div class="alert-box"><h3>${title}</h3>${items.map(r=>{
    const rp=r.rps;
    return `<div class="item"><div><span class="nm">${r.name}</span><span class="cd">${r.code} · ${r.theme}</span></div>
    <div class="rps-line"><span>R3 <b>${fmt(rp[3])}</b></span><span>R5 <b>${fmt(rp[5])}</b></span><span>R10 <b>${fmt(rp[10])}</b></span><span>R20 <b>${fmt(rp[20])}</b></span></div>
    <div class="rps-line"><span>5日 <b class="${cls(r.ret['5'])}">${fmt(r.ret['5'])}%</b></span><span>10日 <b class="${cls(r.ret['10'])}">${fmt(r.ret['10'])}%</b></span></div>
    <div class="mini"><i style="width:${Math.min(r.rps[5]||0,100)}%"></i></div></div>`;
  }).join('')||'<div style="color:var(--muted);font-size:12px">暂无符合条件标的</div>'}<div class="note">${rule}</div></div>`;
}
document.getElementById('alerts').innerHTML=
  alertBox('提前预警池 · 潜伏观察',D.earlyAlerts.watch,D.earlyAlerts.watchRule,'y')+
  alertBox('确认介入池 · 多周期共振',D.earlyAlerts.confirm,D.earlyAlerts.confirmRule,'r');

// ===== ETF 强度榜: 强度榜 / 趋势榜 双视图, 按所选周期动态重算强势天数与共振 =====
const tabs=document.getElementById('tabs');
// 解压压缩历史: {c:code表, d:日期表(最新在前), v:[日][codeIdx]=[8周期RPS×10]} -> [{date,rps:{code:{p:值}}}]
const PERIOD_KEYS=['3','5','10','20','50','60','120','250'];
function unzipRankArchive(ra){
  if(Array.isArray(ra)) return ra;  // 兼容旧格式
  if(!ra||!ra.c||!ra.v) return [];
  const out=[];
  for(let di=0;di<ra.d.length;di++){
    const rps={};
    for(let ci=0;ci<ra.c.length;ci++){
      const cell=ra.v[di]&&ra.v[di][ci];
      if(!cell) continue;
      const v={}; for(let p=0;p<PERIOD_KEYS.length;p++) v[PERIOD_KEYS[p]]=cell[p]/10;
      rps[ra.c[ci]]=v;
    }
    out.push({date:ra.d[di],rps});
  }
  return out;
}
const A=unzipRankArchive(D.rankArchive);  // 倒序(最新在前): [{date, rps:{code:{3:..,5:..}}}]
PERIODS.forEach(p=>{const b=document.createElement('button');b.className=(p===3?'on':'');b.textContent=LABELS[p];b.onclick=()=>{curPeriod=p;Array.from(tabs.children).forEach(x=>x.classList.remove('on'));b.classList.add('on');renderTable();};tabs.appendChild(b);});
let curView='strong';
document.getElementById('rankViewSw').addEventListener('click',e=>{
  const b=e.target.closest('button');if(!b)return;
  curView=b.dataset.view;
  Array.from(e.currentTarget.children).forEach(x=>x.classList.toggle('on',x===b));
  renderTable();
});
// 按所选周期 p 从全池历史算: 连续强势天数(连续 rps[p]>=90), 当日排名, 较上一交易日排名变动
function periodMeta(code,p){
  let streak=0, prevRank=null;
  if(A.length){
    const today=A[0].rps[code];
    if(today && today[p]>=90){
      streak=1;
      for(let i=1;i<A.length;i++){
        const r=A[i].rps[code];
        if(r && r[p]>=90) streak++; else break;
      }
    }
    const rankOf=(snap)=>{
      const arr=Object.entries(snap).filter(kv=>kv[1]&&kv[1][p]!=null)
        .sort((a,b)=>b[1][p]-a[1][p]);
      const idx=arr.findIndex(kv=>kv[0]===code);
      return idx<0?null:idx+1;
    };
    prevRank=A.length>1?rankOf(A[1].rps):null;
  }
  return {streak, prevRank};
}
// 共振: 8个周期中 >=90 的个数; 3+强/2中/1轻
function resonanceOf(rpsv){return PERIODS.reduce((n,p)=>n+((rpsv[p]||0)>=90?1:0),0);}
// 信号 / 阶段: 按用户规则, 依赖当前周期 rps + 连续强势天数 + 当日排名
function sigPhase(rps,streak,rank){
  if(rps<60) return {sig:'回避',phase:'下跌趋势'};
  if(rps>=90 && streak>=10) return {sig:'持有',phase:'主升浪'};
  if(rps>=90 && streak>=3)  return {sig:'建仓',phase:'启动期'};
  if(rps>=80) return {sig:'观察',phase:'观察期'};
  if(rank<=20) return {sig:'观察',phase:'分歧期'};
  return {sig:'回避',phase:'退潮期'};
}
const streakCls=(s)=>s>=10?'stk-red':s>=4?'stk-orange':s>=1?'stk-blue':'stk-gray';
const resCls=(n)=>n>=3?'res-strong':n===2?'res-medium':n===1?'res-light':'';
function renderTable(){
  const p=curPeriod;
  // 当日: 以全池历史最新截面为准, 保证强势天数/排名/共振同口径
  const snap=A.length?A[0].rps:{};
  const rankSorted=Object.entries(snap).filter(kv=>kv[1]&&kv[1][p]!=null).sort((a,b)=>b[1][p]-a[1][p]);
  const nameMap={}; (D.rankings||[]).forEach(r=>nameMap[r.code]={name:r.name,theme:r.theme,trendScore:r.trendScore});
  let list=rankSorted.map((kv,idx)=>{
    const code=kv[0], rpsv=kv[1], curRank=idx+1;
    const rps=rpsv[p];
    const meta=periodMeta(code,p);
    const move=meta.prevRank==null?null:(meta.prevRank-curRank); // 正=上升
    const res=resonanceOf(rpsv);
    const sp=sigPhase(rps,meta.streak,curRank);
    const nm=nameMap[code]||{};
    return {code,rps,rpsv,curRank,move,streak:meta.streak,res,sig:sp.sig,phase:sp.phase,
            name:nm.name||code,theme:nm.theme||'—',trendScore:nm.trendScore||0};
  }).filter(r=>r.rps>=90);
  const hitN=list.length;
  // 强度榜: 按所选周期RPS降序; 趋势榜: 按趋势分降序
  list.sort(curView==='trend'?((a,b)=>b.trendScore-a.trendScore||b.rps-a.rps):((a,b)=>b.rps-a.rps||b.trendScore-a.trendScore));
  const moveHtml=(m,code)=>m==null?'<span class="rank-move rank-move-new">新</span>':
    m>0?`<span class="rank-move rank-move-up">↑${m}</span>`:
    m<0?`<span class="rank-move rank-move-down">↓${-m}</span>`:'<span class="rank-move rank-move-flat">–</span>';
  const resTip='<span class="tip-box">按 8 个 RPS 周期统计有多少个 ≥90：3 个及以上＝强共振（红），2 个＝中等共振（淡黄），1 个＝轻度共振（淡蓝）。多周期同时转强代表强度共振，趋势更可靠。<b>注意：此处「共振」只数 ≥90 的周期个数，与「短线异动预警」确认池的共振（R3≥90 且 R5≥85 且 R10≥80 三条同时满足）是两套不同口径，别混为一谈。</b></span>';
  const intro=`<div><b>${LABELS[p]} ≥ 90 · ${curView==='trend'?'趋势榜':'强度榜'} · ${hitN} 只</b></div>`+
    `<div>${LABELS[p]} 代表近 ${p} 个交易日相对价格强度；90 分以上约等于强度排名进入前 10%。${curView==='trend'?'本榜按趋势分降序排列。':'本榜按 '+LABELS[p]+' 降序排列。'}</div>`+
    `<div class="res-legend">共振：<span class="lg"><i class="legend-dot strong"></i>强共振≥3周期</span><span class="lg"><i class="legend-dot medium"></i>中等2周期</span><span class="lg"><i class="legend-dot light"></i>轻度1周期</span><span class="head-tip">说明${resTip}</span></div>`;
  document.getElementById('rankIntro').innerHTML=intro;
  document.getElementById('rankTable').innerHTML=
    `<colgroup><col class="rank-col"><col class="code-col"><col class="name-col"><col class="rps-col"><col class="live-col"><col class="streak-col"><col class="signal-col"><col class="phase-col"><col class="score-col"></colgroup>`+
    `<thead><tr><th>#</th><th class="left">代码</th><th class="left">名称</th><th>${LABELS[p]}</th><th><span class="head-tip">实时<span class="tip-box">点击顶部「刷新实时行情」后，显示盘中现价与涨跌幅（红涨绿跌）。仅为参考快照，不参与 RPS / 排名 / 信号计算，一切判定以收盘为准。</span></span></th><th><span class="head-tip">强势天数<span class="tip-box">按「当前所选周期」统计：连续多少个交易日该周期 RPS ≥ 90（含当日），衡量相对强度持续了多久。<b>切换顶部 RPS3 / RPS5 等标签会按对应周期重新数</b>：短周期（RPS3）窗口短、反应更快，往往更早站上90，所以同一只ETF在RPS3下的天数常比RPS5多，属正常现象（例：旅游ETF富国 RPS3=4天、RPS5=3天）。</span></span></th><th><span class="head-tip">信号<span class="tip-box">持有＝强势≥10天且当前周期RPS≥90；建仓＝强势≥3天且当前周期RPS≥90；观察＝当前周期RPS≥80但连续性不足；回避＝跌出前20、排名靠后或当前周期RPS&lt;60。</span></span></th><th><span class="head-tip">阶段<span class="tip-box">按当前所选周期判定：主升浪＝当前周期RPS≥90且强势≥10天；启动期＝当前周期RPS≥90且强势≥3天；观察期＝当前周期RPS≥80但强势不足；分歧期＝RPS 60–80且排名前20；退潮期＝跌出前20且RPS≥60；下跌趋势＝当前周期RPS&lt;60。</span></span></th><th>趋势分</th></tr></thead><tbody>`+
    list.map((r,i)=>`<tr class="${resCls(r.res)}"><td>${i+1}</td><td class="left code">${r.code}</td>`+
      `<td class="left"><div class="rank-name"><div class="rank-name-text">${r.name}<span class="rank-name-sub">${r.theme} · 全池第${r.curRank}名 ${moveHtml(r.move,r.code)}</span></div></div></td>`+
      `<td class="up">${fmt(r.rps)}</td>`+
      `<td class="live-cell">${liveCell(r.code)}</td>`+
      `<td><span class="streak-chip ${streakCls(r.streak)}">${r.streak}天</span></td>`+
      `<td><span class="sig-badge ${r.sig}">${r.sig}</span></td>`+
      `<td class="phase-txt phase-${r.phase}">${r.phase}</td>`+
      `<td class="score-text">${fmt(r.trendScore)}</td></tr>`).join('')+'</tbody>';
  document.getElementById('rankNote').innerHTML=`共振底色：<span style="background:#fff2f5;padding:1px 6px;border-radius:4px">红=强(≥3周期≥90)</span> <span style="background:#fff9e9;padding:1px 6px;border-radius:4px">淡黄=中(2周期)</span> <span style="background:#eef5ff;padding:1px 6px;border-radius:4px">淡蓝=轻(1周期)</span> · <b>强势天数/排名/信号/阶段随所选周期动态重算</b>：切换 RPS 周期会按该周期重新数连续≥90天数（短周期反应更快、天数可能更长），不要跨周期直接比大小 · 趋势分固定按 RPS20 口径、不随周期变（已与候选榜/下单信号/历史归档统一为同一公式，可直接比较）`;
}
renderTable();

document.getElementById('map').innerHTML='<div class="tags">'+D.marketMap.map(m=>`<span class="tag ${m.avgRps20>=90?'':'b'}" style="font-size:12px">${m.theme} · ${m.count}只 · RPS均 ${m.avgRps20}</span>`).join('')+'</div>';

// ===== RPS轮动 买卖信号实时判定（现价项随刷新重算 / 趋势项保持收盘快照）=====
function renderRotLive(){
  const box=document.getElementById('rotLive');
  if(!box)return;
  const L=D.rotationLiveSignals||null;
  if(!L){
    box.innerHTML='<div class="note">实时判定数据尚未生成。双击「一键更新.bat」后会自动产出；本面板仅用于盘中/尾盘辅助预判，不改变任何执行口径。</div>';
    return;
  }
  const S=L.sells||[], H=L.holding||{}, PA=L.params||{};
  const bs=rotBasis(L);
  const livePx=livePxOf(H.code||'');
  const px=livePx!=null?livePx:bs.snapPx;
  const tagLive=livePx!=null?SRCLIVE:SRCSNAP;
  const retPct=bs.buyPx>0?(px/bs.buyPx-1)*100:(Number(H.retPct)||0);
  const ddPct=bs.peakPx>0?(px/bs.peakPx-1)*100:(Number(H.ddPct)||0);
  let html=`<div class="live-wrap">`+
    `<div class="live-banner"><b>⚠ 辅助预判</b>：判定基准截至 <b>${L.date||'-'}</b>（生成 ${L.generatedAt||'-'}）。`+
    `<span class="src-tag src-live">实时</span>现价/浮盈/回撤/破位/止损止盈距离`+
      (livePx!=null?`已按 <b>${RTTime||'实时'}</b> 重算（现价 ${px.toFixed(3)}）`:`仍为收盘快照，点「刷新实时行情」后按实时价重算`)+
    `；<span class="src-tag src-snap">收盘快照</span>趋势/评分/排名/均线/峰值盘中不重算。<b>一切以收盘确认为准</b>。`+
    `<span class="lv-date">卖出触发当日收盘成交</span></div>`;
  // IOPV 溢价风险提醒: 针对下一待买入标的(非恢复买入判定, 仅风险提示)
  if(L.buy&&L.buy.code) html+=iopvAlert(L.buy.code, '下一待买入 '+(L.buy.name||''));

  const hasH=H&&H.code&&H.code!=='CASH';
  html+=`<div class="live-sec-title"><span class="live-dot"></span>卖出条件实时判定 <span class="tag" style="font-size:10px;padding:2px 7px;background:var(--gold);color:#fff">高开+拦截版</span> <span class="live-sub">对当前持仓逐条判定，任一触发即卖出</span></div>`+
    (hasH
      ? `<div class="hold-spotlight"><span class="hs-tag">当前持仓 ETF</span>`+
        `<span class="hs-name">${H.name||''}<span class="hs-code">${H.code}</span></span>`+
        `<div class="hs-metrics">`+
          `<div>现价<b>${px.toFixed(3)}${tagLive}</b></div>`+
          `<div>成本<b>${H.buyPx||'-'}</b></div>`+
          `<div>浮盈<b style="color:${retPct>=0?'var(--red)':'var(--green)'}">${retPct>=0?'+':''}${retPct.toFixed(2)}%</b></div>`+
          `<div>当前回撤<b>${ddPct.toFixed(2)}%</b></div>`+
        `</div></div>`
      : `<div class="hold-spotlight empty"><span class="hs-tag">当前持仓 ETF</span><span class="hs-name">当前空仓 · 持币观望</span></div>`);
  if(hasH){
    html+=`<div class="live-buy-head" style="margin-bottom:9px">`+
      `<span class="bsig-badge ${L.anyTriggered?'':'hold'}">${L.anyTriggered?'有卖出条件已触发':'暂无卖出触发'}</span>`+
      `<span style="font-size:12px;color:var(--muted)">峰值 ${H.peak}${SRCSNAP} · 当前回撤 ${ddPct.toFixed(2)}%${tagLive} · MA20 ${H.ma20||'-'}${SRCSNAP} · ${H.canSell?'可卖':'T+1当日不可卖'}</span></div>`+
      `<div class="live-sell-list">`+S.map(s=>{
        let cur=s.cur,distText=s.distText,distPct=s.distPct,trig=s.triggered,tag=SRCSNAP;
        if(s.id==='固定止损-8%'&&bs.buyPx>0){
          tag=tagLive;cur='收益 '+retPct.toFixed(2)+'%';distPct=retPct+8;trig=retPct<=-8;
          distText=trig?'已触发固定止损':('还需跌 '+Math.max(0,retPct+8).toFixed(2)+'% 到 -8%');
        }else if(s.id==='守本6%'&&bs.peakPx>0){
          tag=tagLive;cur='回撤 '+ddPct.toFixed(2)+'%';distPct=Math.max(0,-ddPct+6);trig=(bs.peakGain<5)&&ddPct<=-6;
          distText=(bs.peakGain>=5)?'已进守利档，本条不适用':(trig?'已触发守本':('还需回落 '+Math.max(0,-ddPct+6).toFixed(2)+'%（峰值 '+bs.peakPx.toFixed(3)+'）'));
        }else if(s.id==='锁利4%'&&bs.peakPx>0){
          tag=tagLive;cur='回撤 '+ddPct.toFixed(2)+'%';distPct=Math.max(0,-ddPct+4);trig=(bs.peakGain>=5)&&ddPct<=-4;
          distText=(bs.peakGain<5)?('峰值未达5%，还差 '+(5-bs.peakGain).toFixed(2)+'%'):(trig?'已触发锁利':('还需回落 '+Math.max(0,-ddPct+4).toFixed(2)+'%（峰值 '+bs.peakPx.toFixed(3)+'）'));
        }else if(s.id==='跌破MA20'&&bs.ma20!=null){
          tag=tagLive;cur=px.toFixed(3);distPct=(px/bs.ma20-1)*100;trig=px<bs.ma20;
          distText=trig?'已跌破 MA20':('还需跌 '+Math.max(0,distPct).toFixed(2)+'% 破 MA20');
        }
        const rowCls=trig?'touch':(s.switched?'':'off');
        const w=distPct==null?0:Math.max(4,100-Math.min(100,Math.abs(Number(distPct))*3));
        return `<div class="live-sell ${rowCls}"><span class="ls-id">${s.id}</span>`+
          `<div class="ls-main"><div class="ls-name">${s.name}<span class="ls-streak s0">即时判定</span>${tag}</div>`+
          `<div class="ls-meta">当前 ${cur}<span class="sep">|</span>${s.thr}</div></div>`+
          `<div class="ls-meter"><div class="ls-dist" title="${distText||''}">${trig?'已触发':(distText||'—')}</div>`+
          (distPct!=null?`<div class="ls-bar"><i style="width:${w.toFixed(0)}%"></i></div>`:'')+
          `</div></div>`;
      }).join('')+`</div>`;
  }else{
    html+=`<div class="note">当前空仓，无卖出条件需要判定。</div>`;
  }

  html+=`<div class="live-foot">卖出执行口径（三段式）：收益≤−8%固定止损 / 浮盈&lt;5%且最高收盘价回撤≥6%守本 / 浮盈≥5%且最高收盘价回撤≥4%锁利，或收盘价跌破 MA${PA.maPeriod||20}；触发后转现金、<b>卖出后才按新信号切换</b>；买入价与信号日指标为买入当天历史快照，固定不变。<br>提示：<span class="src-tag src-live">实时</span>项随刷新按现价重算；<span class="src-tag src-snap">收盘快照</span>项来自 T-1 收盘、盘中不变；真实交易请以收盘后的看板信号与既定规则为准。</div>`+
    `</div>`;
  box.innerHTML=html;
}
renderRotLive();

// ===== 买入信号 / 当前持仓 =====
(function(){
  const el=document.getElementById('buySignal'); if(!el)return;
  const R=D.replay||{}, RG=D.replayGap||{};
  // 数据时点标注: replay 缓存由后台重算生成, 盘中可能是未收盘动态K线, 必须显著标记,
  // 避免把盘中信号当成收盘定稿信号下单(收盘确认前候选/触发都可能变化)。
  const ST=D.dataStamp||{};
  const _stampHtml=()=>{
    const t=document.getElementById('buySigStamp');
    if(ST.isLive){
      if(t)t.innerHTML='<b style="color:var(--gold)">⚠ 盘中未收盘 · 数据 '+ (ST.fetchedAt||'-') +' · 收盘确认前信号可能变化</b>';
      return '<div class="live-tip" style="margin-bottom:11px"><b>⚠ 盘中未收盘数据（非定稿）</b>：下方买入信号来自 <b>'+(ST.fetchedAt||'-')+'</b> 的盘中动态 K 线（数据日 '+(ST.dataDate||'-')+'），<b>收盘确认前 RPS／趋势分／候选与触发与否都可能变化</b>。本面板为预判，<b>请以收盘后重新生成的定稿信号为准</b>，不要在收盘前据此下单。</div>';
    }
    const note=ST.note||'';
    if(t)t.innerHTML='<span style="color:var(--green)">✓ '+(note||'收盘定稿')+' · 数据 '+(ST.dataDate||'-')+'</span>';
    return '<div class="note" style="margin-bottom:11px;font-size:11px">数据时点：<b>'+(ST.dataDate||'-')+'</b> · '+(note||'收盘定稿')+'（后台更新于 '+(ST.fetchedAt||'-')+'）。买入信号 T 日收盘确认、T+1 开盘执行。</div>';
  };
  const stampHtml=_stampHtml();
  const p=R.pending;
  if(p){
    const gp=RG.pending;
    const skip=(RG.skippedGaps||[]).filter(x=>x.sigDate===p.signalDate||x.date===p.signalDate).slice(-1)[0];
    const gapTxt=gp?`高开+拦截版：同样买入 ${gp.code} ${gp.name}`:
      (skip?`高开+拦截版：放弃该信号（买入日高开 ${skip.gap}% ＞ ${RG.gapLimit||1}%）`:'高开+拦截版：无对应信号');
    const r10Txt=(R.run10Limit>0&&p.sigRun10!=null)?`<div class="bsig-kv"><div class="k">前10日涨幅</div><div class="v ${p.sigRun10>R.run10Limit?'down':'up'}">${p.sigRun10>0?'+':''}${fmt(p.sigRun10)}%（≤${R.run10Limit}% 才买）</div></div>`:'';
    el.innerHTML=stampHtml+
      `<div class="bsig-top"><span class="bsig-badge">待买入</span>`+
      `<b style="font-size:17px">${p.code} ${p.name}</b>`+
      `<span style="font-size:12px;color:var(--muted)">信号日 ${p.signalDate} · ${p.execRule}</span></div>`+
      `<div class="sig-note">触发条件：RPS20&gt;95 且 RPS60&gt;80，且连续 3 个交易日进入 RPS20 前 5；多只合格时按趋势分降序，溢价&gt;5% 剔除后顺延；选中候选前10日涨幅&gt;${R.run10Limit||15}% 则整条信号作废。次日开盘价成交，买入当天不可卖出（T+0 品种除外）。</div>`+
      `<div class="bsig-grid">`+
        `<div class="bsig-kv"><div class="k">信号 RPS20</div><div class="v up">${fmt(p.sigR20)}</div></div>`+
        `<div class="bsig-kv"><div class="k">信号 RPS60</div><div class="v up">${fmt(p.sigR60)}</div></div>`+
        `<div class="bsig-kv"><div class="k">连续前5天数</div><div class="v">${p.sigStreak5||0} 天</div></div>`+
        `<div class="bsig-kv"><div class="k">趋势分</div><div class="v">${Number(p.sigScore||0).toFixed(1)}</div></div>`+
        (p.premium!=null?`<div class="bsig-kv"><div class="k">信号日溢价</div><div class="v ${p.premium>5?'down':'up'}" title="收盘价/当日单位净值−1">${p.premium>0?'+':''}${fmt2(p.premium)}%${p.premium>5?' ⚠高溢价禁买':''}</div></div>`:'')+
        r10Txt+
        `<div class="bsig-kv"><div class="k">IOPV实时溢价</div><div class="v">${premCell(p.code,p.premium)}</div></div>`+
      `</div>`+
      iopvAlert(p.code, p.name||'待买入标的')+
      `<div class="note" style="margin-top:10px">${gapTxt}</div>`;
    return;
  }
  const h=R.holding, hg=RG.holding;
  if(h||hg){
    const rpsHoldCard=(hold,verTag,verColor,curveArr)=>{
      if(!hold||hold.status!=='持有中') return `<div style="flex:1;min-width:280px;border:1px solid var(--line);border-radius:9px;padding:10px 12px">
        <div class="bsig-top" style="margin-top:0"><span class="tag" style="font-size:10px;padding:2px 7px;background:${verColor};color:#fff">${verTag}</span></div>
        <div class="bsig-top" style="margin-top:4px"><span class="bsig-badge safe">当前空仓</span><b style="font-size:15px">资金持币观望</b></div>
        <div class="note" style="margin-top:8px;font-size:11px">无持仓，等合格信号出现后下一交易日开盘切入。</div></div>`;
      const ret=(hold.last_px&&hold.buy_px)?(hold.last_px/hold.buy_px-1)*100:0;
      const dd=(hold.peak&&hold.last_px)?(hold.peak-hold.last_px)/hold.peak*100:0;
      const days=(curveArr&&curveArr.length)?(curveArr.length-1-hold.i):0;
      return `<div style="flex:1;min-width:280px;border:1px solid var(--line);border-radius:9px;padding:10px 12px;background:#fff">
        <div class="bsig-top" style="margin-top:0"><span class="tag" style="font-size:10px;padding:2px 7px;background:${verColor};color:#fff">${verTag}</span></div>
        <div class="bsig-top" style="margin-top:4px"><span class="bsig-badge hold">当前持仓</span>`+
        `<b style="font-size:16px">${hold.code} ${hold.name}</b>`+
        `<span style="font-size:11px;color:var(--muted)">买入 ${hold.buy} · 持有 ${days} 日 · ${hold.t0?'T+0':'T+1'}</span></div>`+
        `<div class="bsig-grid">`+
          `<div class="bsig-kv"><div class="k">买入价</div><div class="v">${Number(hold.buy_px).toFixed(3)}</div></div>`+
          `<div class="bsig-kv"><div class="k">最新价</div><div class="v">${Number(hold.last_px||hold.buy_px).toFixed(3)}</div></div>`+
          `<div class="bsig-kv"><div class="k">浮动收益</div><div class="v ${cls(ret)}">${ret>0?'+':''}${fmt(ret)}%</div></div>`+
          `<div class="bsig-kv"><div class="k">距最高回撤</div><div class="v">${fmt(dd)}%</div></div>`+
        `</div>`+
        `<div class="recent-sig" style="font-size:11px">信号日 <b>${hold.sigDate||'-'}</b> · RPS20 <b>${fmt(hold.sigR20)}</b> · 趋势分 <b>${Number(hold.sigScore||0).toFixed(1)}</b></div>
      </div>`;
    };
    el.innerHTML=stampHtml+`<div style="font-size:12px;color:var(--muted);margin-bottom:7px">回测末日持仓（基准+拦截版 与「高开+拦截版」可能因过滤/拦截信号而持仓不同）；当日无新买入信号则继续持有。两版均已叠加「前10日涨幅>15%拦截」。</div>`+
      `<div style="display:flex;gap:12px;flex-wrap:wrap;align-items:stretch">`+
        rpsHoldCard(h,'基准+拦截版','var(--blue)',R.curve||[])+
        rpsHoldCard(hg,'高开+拦截版','var(--gold)',RG.curve||[])+
      `</div>`+
      `<div class="note" style="margin-top:10px">卖出条件（三段式）：固定止损−8% / 浮盈&lt;5%最高收盘价回撤≥6%守本 / 浮盈≥5%最高收盘价回撤≥4%锁利，或收盘价跌破 MA20；触发后转现金观望。信号日趋势分为<b>买入当天历史快照（固定不变）</b>，与下方「明日候选」当前实时趋势分日期不同、不可直接比较。</div>`;
    return;
  }
  const last=(R.trades||[])[0];
  el.innerHTML=stampHtml+
    `<div class="bsig-top"><span class="bsig-badge safe">当前空仓</span>`+
    `<b style="font-size:17px">资金留作现金</b></div>`+
    `<div class="note" style="margin-top:0">当日无待买入信号。资金持币观望（零收益），等 RPS20&gt;95、RPS60&gt;80 且连续 3 日进入 RPS20 前 5 的信号出现后，下一交易日开盘切入。</div>`+
    (last?`<div class="recent-sig">上一笔：<b>${last.code} ${last.name}</b> · 买入 ${last.buy} · 卖出 ${last.end||'-'} · 收益 <b class="${cls(last.ret)}">${last.ret>0?'+':''}${fmt(last.ret)}%</b> · 原因 <b>${last.reason||'-'}</b></div>`:'');
})();

// ===== 明日候选: 只显示真正可下单候选(满足完整买入条件), 与回测/买入信号同口径 =====
(function(){
  const el=document.getElementById('buySignal'); if(!el)return;
  const R=D.replay||{};
  const bs=R.buyableCandidates||[];
  // 完整买入口径: RPS20>95 & RPS60>80 & 连续3日进前5 & IOPV溢价≤5%(2026-12-24 改, 不再受T-1净值滞后)
  // "#"用全池趋势分名次(与"昨N"同分母), 从趋势分榜候选映射; 查不到则回退自身rank
  const poolRank={}; (R.candidates||[]).forEach(x=>poolRank[x.code]=x.rank);
  const move=(x)=>x.prevRank&&x.prevRank!==poolRank[x.code]?` <span style="color:var(--muted);font-size:10px">昨${x.prevRank}</span>`:'';
  // 霸榜标记：只标在榜首行(过完门槛的第一名)，与实时买一同口径；数据来自只读信号JSON
  const RLS=(D.rotationLiveSignals&&D.rotationLiveSignals.buy)||{};
  const _navTip=D.navDate?`（净值截至 ${D.navDate}）`:'';
  const rowBuy=(x,i)=>{
    const pr=poolRank[x.code]!=null?poolRank[x.code]:x.rank;
    const _nv=(x.navPremium!=null?x.navPremium:x.premium);
    const _pm=(_nv!=null)?`<span style="color:var(--muted)" title="收盘价/当日单位净值−1 ${_navTip}；仅参考，不参与本表筛选">${_nv>0?'+':''}${fmt2(_nv)}%</span>`:'<span style="color:var(--muted)" title="净值缺失">—</span>';
    const _io=premCell(x.code,x.premium);
    const io=iopvOf(x.code); const hi=io&&io.prem>PREM_LIMIT;
    const st=hi?`<span class="sig sig-作废" title="IOPV 实时溢价>${PREM_LIMIT}%，次日开盘勿追买">高溢价·勿买</span>`:`<span class="sig sig-建仓" title="满足完整买入条件：RPS20>95、RPS60>80、连续3日进前5、IOPV溢价≤5%">可买</span>`;
    const base=`<tr${hi?' style="background:rgba(230,60,60,.07)"':''}><td title="全池趋势分名次">${pr}${move(x)}</td><td class="code">${x.code}</td><td>${x.name}</td><td class="up">${fmt(x.score)}</td><td>${fmt(x.r20)}</td><td>${fmt(x.r60)}</td><td>${_pm}</td><td>${_io}</td><td>${st}</td></tr>`;
    if(i===0&&RLS.code&&RLS.code===x.code) return base.replace(`<td>${x.name}</td>`,`<td>${x.name}${leadMark(RLS,'需先过买入门槛（RPS20&gt;95、RPS60&gt;80、连续3日进前5）才计入，未合格日中断重算')}</td>`);
    return base;
  };
  const tableBuy=(rows)=>`<table><thead><tr><th title="全池趋势分名次，与昨N同口径"># ⓘ</th><th>代码</th><th>名称</th><th>趋势分</th><th>RPS20</th><th>RPS60</th><th title="信号日收盘价/当日单位净值−1 ${_navTip}；仅参考，不参与本表筛选">净值溢价 ⓘ</th><th title="现价/IOPV−1，本表溢价闸门：>5% 已剔除；实时刷新超阈值标红，次日开盘勿追买">IOPV溢价(闸门) ⓘ</th><th>状态</th></tr></thead><tbody>${rows.map(rowBuy).join('')}</tbody></table>`;
  const _candStamp=(D.dataStamp&&D.dataStamp.isLive)?`<b style="color:var(--gold)">${R.candidateDate||''} 盘中未收盘截面 · 收盘前可能变化</b>`:`<span style="color:var(--green)">${R.candidateDate||''} 收盘定稿截面</span>`;
  el.innerHTML+=`<div class="cand-box"><h3>明日候选 · 真正可下单候选 <span style="font-size:11px;font-weight:400">${_candStamp}</span></h3>`+
    `<div class="note" style="margin-top:0">只列出<b>满足完整买入条件</b>的候选（RPS20&gt;95、RPS60&gt;80、连续3日进RPS20前5、<b>IOPV溢价≤5%</b>），按趋势分倒序；榜首带霸榜天数与前10日涨幅。<br><b>此表趋势分＝${R.candidateDate||''} 当前截面实时值</b>，与上方持仓卡「信号日趋势分」同一公式、但<b>日期不同不可直接比较</b>——强势天数衰减，分数会随时间回落。<br><b>IOPV溢价(闸门)</b>列＝现价/IOPV−1（2026-12-24 起本表改用 IOPV 口径，彻底消除 T-1 单位净值滞后造成的伪溢价；与买入信号卡同口径，IOPV 缺失才回退单位净值）；点顶部「刷新实时行情」可更新，<b>IOPV>5% 已剔除/标红「勿买」并弹出预警，次日开盘请勿追高</b>。<br><b>净值溢价</b>列＝信号日收盘价/单位净值−1（净值截至 ${D.navDate||'—'}），<b>仅作参考、不参与本表筛选</b>；历史回测收益与交易明细仍沿用单位净值口径不变。</div>`+
    bs.filter(x=>{const io=iopvOf(x.code);return io&&io.prem>PREM_LIMIT;})
      .map(x=>iopvAlert(x.code,(x.name||'')+' IOPV溢价高企')).join('')+
    (bs.length?tableBuy(bs):'<div class="note">今日无满足全部买入条件的候选。</div>')+
    `</div>`;
})();

// ===== RPS轮动回测（原版 / 高开过滤版 / 时间区间 / 等权对比） =====
(function(){
  const el=document.getElementById('replay');
  const tabsEl=document.getElementById('replayTabs');
  const rangeEl=document.getElementById('rangeTabs');
  const R0=D.replay, RG=D.replayGap, RT=D.replayTclose;
  const RO702=D.replayOrig702, RG702=D.replayGap702;  // 70/2 候选副标签(未上线)
  if(!R0||!R0.curve||!R0.curve.length){el.innerHTML='<div style="color:var(--muted);font-size:12px">回测数据未生成，请运行 python engine_v2.py</div>';return;}
  const _meta=document.getElementById('replayMeta');
  if(_meta){_meta.textContent=`趋势分选股 · 三段式风控/破MA20卖出 · ${R0.curve[0].date} 至 ${R0.curve[R0.curve.length-1].date} · ${D.poolSize} 只 ETF`;}
  // 时间区间定义: 用交易日数, ytd=今年来, custom=自定义日期
  const RANGES=[
    {k:'1w',n:5,label:'近一周'},
    {k:'1m',n:21,label:'近一个月'},
    {k:'1q',n:63,label:'一季度'},
    {k:'6m',n:126,label:'半年'},
    {k:'ytd',n:0,label:'今年来'},
    {k:'1y',n:244,label:'近一年'},
    {k:'all',n:0,label:'全部'},
    {k:'custom',n:0,label:'自定义区间'},
  ];
  let mode='gap', range='all', showGap=false, showTC=false, showO702=false, showG702=false, tradeMode='orig';  // mode:曲线默认gap(高开+拦截版·现役); 其余曲线(基准/两条70/2/T日收盘)默认勾选关闭, 勾选才显示; tradeMode:明细版本(orig/orig702/gap/gap702/tc)
  let customStart='', customEnd='';
  const benchSel=new Set();
  const modeR=()=>mode==='gap'&&RG&&RG.curve&&RG.curve.length?RG:R0;
  // 叠加对象: 勾选时画"当前版本的另一版"曲线(orig→高开版, gap→原版)
  const otherR=()=>mode==='orig'?RG:R0;
  const hasTC=!!(RT&&RT.curve&&RT.curve.length);
  const hasO702=!!(RO702&&RO702.curve&&RO702.curve.length);
  const hasG702=!!(RG702&&RG702.curve&&RG702.curve.length);
  const O702C='#7c3aed', G702C='#0d9488';  // 70/2候选曲线颜色: 提到render外, 供render内曲线与render外勾选框标签共用(避免作用域ReferenceError)

  function sliceCurve(curve,rk){
    if(!curve||!curve.length) return [];
    if(rk==='all') return curve;
    if(rk==='custom'){
      if(!customStart||!customEnd) return curve;
      return curve.filter(p=>p.date>=customStart&&p.date<=customEnd);
    }
    if(rk==='ytd'){
      const y=curve[curve.length-1].date.slice(0,4);
      const i=curve.findIndex(p=>p.date>=y+'-01-01');
      return curve.slice(i<0?0:i);
    }
    const r=RANGES.find(x=>x.k===rk);
    return curve.slice(Math.max(0,curve.length-(r?r.n:curve.length)));
  }

  function render(){
  const R=modeR();  // 主曲线默认高开+拦截版(mode='gap' 现役)；叠加对照版=基准版，其余曲线勾选才显示
  const RD=({orig:R0, orig702:hasO702?RO702:R0, gap:(RG&&RG.curve&&RG.curve.length)?RG:R0,
             gap702:hasG702?RG702:R0, tc:hasTC?RT:R0})[tradeMode]||R0;  // 明细按 tradeMode 独立切版本
  // 明细版本徽章：与明细所选版本一致，和基准版明确区分
  const rpsVerBadge=tradeMode==='orig702'
    ? `<span class="tag" style="font-size:10px;padding:2px 7px;background:#7c3aed;color:#fff">基准+拦截版 · 70/2候选（未上线）</span>`
    : tradeMode==='gap702'
    ? `<span class="tag" style="font-size:10px;padding:2px 7px;background:#7c3aed;color:#fff">高开+拦截版 · 70/2候选（未上线）</span>`
    : tradeMode==='gap'
    ? `<span class="tag" style="font-size:10px;padding:2px 7px;background:var(--gold);color:#fff">高开+拦截版</span>`
    : tradeMode==='tc'
    ? `<span class="tag" style="font-size:10px;padding:2px 7px;background:var(--blue);color:#fff">基准+T日收盘（前视理想）+70/2</span>`
    : `<span class="tag" style="font-size:10px;padding:2px 7px">基准+拦截版</span>`;
  const c702='现役卖出链（三段式→破MA20）不变，额外叠加「持仓RPS20<70连续2个交易日卖出」；属候选方案，未上线、非现役主档。';
  const rpsVerLabel=tradeMode==='orig702'?'基准+拦截版 · 70/2候选：'+c702
    : tradeMode==='gap702'?'高开+拦截版 · 70/2候选：'+c702
    : tradeMode==='gap'?'高开1%+前10涨幅15%拦截版（买入日高开>1%放弃 或 T日选中候选前10涨幅>15%信号作废）'
    : tradeMode==='tc'?'基准+T日收盘（前视理想）+70/2：买入价取信号日T日收盘价（假设约14:55出信号即按收盘价成交，含前视、仅作理论上限参考、不可实盘），叠加持仓RPS20<70连续2日卖出。2026-12-22 替换原T日收盘档，旧数字（近两年197.9%/全历史371.8%）不再与本档追溯'
    :'基准+前10涨幅15%拦截版（不设高开过滤，仅拦截前10涨幅>15%的选中信号）';
  const full=R.curve;
  const curve=sliceCurve(full,range);
  if(!curve.length){el.innerHTML='<div style="color:var(--muted);font-size:12px">该区间无数据</div>';return;}
  // 区间归一化: 起点=1, 便于比较区间收益
  const baseEq=curve[0].eq;
  const nEq=(v)=>v/baseEq;
  // 指数对比序列（可选，按日期对齐、起点归一）
  const bSeries=benchSeries(curve.map(p=>p.date),benchSel);
  // 叠加对照版(当前未显示的那版): 同日期对齐, 各自起点归一化
  const ovR=showGap&&hasGap?otherR():null;
  let ovVals=[];
  if(ovR&&ovR.curve&&ovR.curve.length){
    const map={};ovR.curve.forEach(p=>map[p.date]=p.eq);
    const ovBase=map[curve[0].date];
    ovVals=curve.map(p=>(map[p.date]!=null&&ovBase)?map[p.date]/ovBase:null);
  }
  // T日收盘(前视理想)+70/2档叠加曲线(蓝色点线): 同日期对齐、各自起点归一
  let tcVals=[];
  if(showTC&&hasTC){
    const tmap={};RT.curve.forEach(p=>tmap[p.date]=p.eq);
    const tBase=tmap[curve[0].date];
    tcVals=curve.map(p=>(tmap[p.date]!=null&&tBase)?tmap[p.date]/tBase:null);
  }
  // 70/2 候选曲线(紫色=基准+70/2、青色=高开+70/2, 均候选未上线): 同日期对齐、各自起点归一
  let o702Vals=[], g702Vals=[];
  if(showO702&&hasO702){
    const omap={};RO702.curve.forEach(p=>omap[p.date]=p.eq);
    const oBase=omap[curve[0].date];
    o702Vals=curve.map(p=>(omap[p.date]!=null&&oBase)?omap[p.date]/oBase:null);
  }
  if(showG702&&hasG702){
    const gmap={};RG702.curve.forEach(p=>gmap[p.date]=p.eq);
    const gBase=gmap[curve[0].date];
    g702Vals=curve.map(p=>(gmap[p.date]!=null&&gBase)?gmap[p.date]/gBase:null);
  }

  const W=1000,MAIN_H=190,PAD=30,RIGHT=200;  // RIGHT加宽到200: 末端策略名+收益率标签有192单位可用, 不再被viewBox裁切; 绘图区W-PAD-RIGHT=770保持不变
  const H=MAIN_H+PAD;
  const allEq=curve.flatMap((p,i)=>{const a=[nEq(p.eq)];bSeries.forEach(b=>a.push(b.vals[i]));if(ovVals[i]!=null)a.push(ovVals[i]);if(tcVals[i]!=null)a.push(tcVals[i]);if(o702Vals[i]!=null)a.push(o702Vals[i]);if(g702Vals[i]!=null)a.push(g702Vals[i]);return a;});
  const lo=Math.min(...allEq),hi=Math.max(...allEq);
  const rng=hi-lo||1;
  const X=i=>PAD+(i/(curve.length-1))*(W-PAD-RIGHT);
  const Y=v=>MAIN_H-PAD-((v-lo)/rng)*(MAIN_H-2*PAD);
  const pts=curve.map((p,i)=>`${X(i)},${Y(nEq(p.eq))}`).join(' ');
  const benchPts=bSeries.map(b=>b.vals.map((v,i)=>`${X(i)},${Y(v)}`).join(' '));
  const ovPts=ovVals.map((v,i)=>v!=null?`${X(i)},${Y(v)}`:'').filter(Boolean).join(' ');
  const tcPts=tcVals.map((v,i)=>v!=null?`${X(i)},${Y(v)}`:'').filter(Boolean).join(' ');
  const o702Pts=o702Vals.map((v,i)=>v!=null?`${X(i)},${Y(v)}`:'').filter(Boolean).join(' ');
  const g702Pts=g702Vals.map((v,i)=>v!=null?`${X(i)},${Y(v)}`:'').filter(Boolean).join(' ');
  // 末端数值标注: 策略/指数/对照版, 带避让防重叠
  const endVals=[{v:nEq(curve[curve.length-1].eq),c:'var(--red)',t:mode==='gap'?'高开+拦截版(现役)':'策略'}];
  bSeries.forEach(b=>endVals.push({v:b.vals[b.vals.length-1],c:b.color,t:b.name}));
  const ovLastIdx=ovVals.map((v,i)=>v!=null?i:-1).filter(i=>i>=0).pop();
  if(ovLastIdx!=null&&ovLastIdx>=0) endVals.push({v:ovVals[ovLastIdx],c:'var(--gold)',t:mode==='orig'?'高开+拦截版':'基准+拦截版'});
  const tcLastIdx=tcVals.map((v,i)=>v!=null?i:-1).filter(i=>i>=0).pop();
  if(tcLastIdx!=null&&tcLastIdx>=0) endVals.push({v:tcVals[tcLastIdx],c:'var(--blue)',t:'T日收盘+70/2(前视)'});
  const o702LastIdx=o702Vals.map((v,i)=>v!=null?i:-1).filter(i=>i>=0).pop();
  if(o702LastIdx!=null&&o702LastIdx>=0) endVals.push({v:o702Vals[o702LastIdx],c:O702C,t:'基准+70/2候选'});
  const g702LastIdx=g702Vals.map((v,i)=>v!=null?i:-1).filter(i=>i>=0).pop();
  if(g702LastIdx!=null&&g702LastIdx>=0) endVals.push({v:g702Vals[g702LastIdx],c:G702C,t:'高开+70/2候选'});
  let prevY=-99;
  const endLabels=endVals.sort((a,b)=>Y(a.v)-Y(b.v)).map(o=>{
    let y=Y(o.v); if(y-prevY<13) y=prevY+13; prevY=y;
    y=Math.max(PAD+4,Math.min(MAIN_H-PAD,y));
    const pct=(o.v-1)*100;
    return `<text x="${W-RIGHT+8}" y="${y+3}" font-size="10" fill="${o.c}">${o.t} ${pct>0?'+':''}${fmt2(pct)}%</text>`;
  }).join('');
  const endDots=endVals.map(o=>`<circle cx="${X(curve.length-1)}" cy="${Y(o.v)}" r="2.5" fill="${o.c}"/>`).join('');
  const svg=`<svg class="curve" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    <line x1="${PAD}" y1="${MAIN_H-PAD}" x2="${X(curve.length-1)}" y2="${MAIN_H-PAD}" stroke="var(--line)"/>
    <line x1="${PAD}" y1="${PAD}" x2="${X(curve.length-1)}" y2="${PAD}" stroke="var(--line)" stroke-dasharray="3 3"/>
    ${benchPts.map((p,i)=>`<polyline points="${p}" fill="none" stroke="${bSeries[i].color}" stroke-width="1.6" stroke-dasharray="5 4" opacity="0.85"/>`).join('')}
    ${ovPts?`<polyline points="${ovPts}" fill="none" stroke="var(--gold)" stroke-width="2" stroke-dasharray="6 3"/>`:''}
    ${tcPts?`<polyline points="${tcPts}" fill="none" stroke="var(--blue)" stroke-width="2" stroke-dasharray="3 2"/>`:''}
    ${o702Pts?`<polyline points="${o702Pts}" fill="none" stroke="${O702C}" stroke-width="1.8" stroke-dasharray="7 3"/>`:''}
    ${g702Pts?`<polyline points="${g702Pts}" fill="none" stroke="${G702C}" stroke-width="1.8" stroke-dasharray="2 3"/>`:''}
    <polyline points="${pts}" fill="none" stroke="var(--red)" stroke-width="2"/>
    ${endDots}${endLabels}
  </svg>`;
  // 区间统计: 从切片曲线重算收益/回撤; 明细按"卖出日在区间内 或 区间末持有"过滤（与动量明细同口径）
  const cum=(nEq(curve[curve.length-1].eq)-1)*100;
  const cumOv=(ovLastIdx!=null&&ovLastIdx>=0)?(ovVals[ovLastIdx]-1)*100:0;
  const cumTC=(tcLastIdx!=null&&tcLastIdx>=0)?(tcVals[tcLastIdx]-1)*100:0;
  const cumO702=(o702LastIdx!=null&&o702LastIdx>=0)?(o702Vals[o702LastIdx]-1)*100:0;
  const cumG702=(g702LastIdx!=null&&g702LastIdx>=0)?(g702Vals[g702LastIdx]-1)*100:0;
  const mddOf=(vals)=>{let pk=1,m=0;for(const v of vals){pk=Math.max(pk,v);m=Math.min(m,v/pk-1);}return m*100;};
  const mdd=mddOf(curve.map(p=>nEq(p.eq)));
  const startD=curve[0].date, endD=curve[curve.length-1].date;
  // 区间末持仓代码：从区间切片末日的 pos 反推（而非全量 holding.status）
  const endPos=curve[curve.length-1].pos;
  // 区间末仍持有的已完成轮次（买入<=区间末 且 卖出在区间末之后）
  const heldAtEnd=(t)=>!!(t.end&&t.end>endD&&t.buy<=endD);
  // 已配对轮次：卖出日在区间内 或 区间末仍持有（跨区间买入的也不拆散）
  //   注：RPS 的当前持仓单独存在 holding、不在 trades；若区间末=holding.code，持有卡另行生成。
  const periodTrades=(RD.trades||[]).filter(t=>(t.end&&t.end>=startD&&t.end<=endD)||heldAtEnd(t));
  // 明细版本对应的曲线切片（浮盈/持有天数/空仓段按明细版本口径）
  const detailCurve=sliceCurve(RD.curve,range);
  // 区间内收益(归一化权益)：取 <=d 的最后一点 eq / 区间起点 eq
  const eqAtDate=(d)=>{let v=null;for(const p of (detailCurve.length?detailCurve:curve)){if(p.date<=d)v=p.eq;else break;}return v;};
  periodTrades.forEach(t=>{
    // 跨区间轮次(买入在区间外、卖出在区间内)：标注区间内收益
    if(t.buy<startD&&t.end){const e0=eqAtDate(startD),e1=eqAtDate(t.end);t.rangeRet=(e0&&e1)?((e1/e0-1)*100):null;}
    t.viewHolding=heldAtEnd(t);
  });
  // 区间末持有 = 已卖出但卖在区间末之后的历史轮次，或 仍持有中的 holding（区间末 pos 命中）
  const futureSellT=periodTrades.find(t=>t.viewHolding);
  // 【2026-12-14 修复】持有卡判定必须用明细版本(RD)自己曲线的末日pos,不能用基准版curve的endPos。
  // 否则切到T日收盘前视档时: 基准版末日pos与前视档持仓可能不同, 两者不等→持有卡被吞,明明买了却看不到。
  const endPosRD=detailCurve.length?detailCurve[detailCurve.length-1].pos:(RD.curve&&RD.curve.length?RD.curve[RD.curve.length-1].pos:endPos);
  const holdingAtEnd=(RD.holding&&RD.holding.status==='持有中'&&endPosRD&&endPosRD===RD.holding.code&&RD.holding.buy<=endD)?RD.holding:null;
  // 曲线区统计固定基准版(R0)，不随明细版本切换跳动；明细卡片单独用 RD
  const statTrades=(R.trades||[]).filter(t=>(t.end&&t.end>=startD&&t.end<=endD)||heldAtEnd(t));
  const closed=statTrades.filter(t=>t.ret!=null);
  const wins=closed.filter(t=>t.ret>0).length;
  const winRate=closed.length?wins/closed.length*100:0;
  const avgDays=closed.length?closed.reduce((a,t)=>a+(t.days||0),0)/closed.length:0;
  // 买入条件信号条
  const sigBar=(t)=>{
    if(t.sigR20==null) return '';
    return `<div class="sigbar"><span class="sigtag">买入信号 ${t.sigDate||t.buy}</span>
      <span>RPS20 <b class="up">${fmt(t.sigR20)}</b></span>
      <span>RPS60 <b class="up">${fmt(t.sigR60)}</b></span>
      <span>连前5 <b>${t.sigStreak5||3}日</b></span>
      <span>趋势分 <b>${fmt(t.sigScore)}</b></span></div>`;
  };
  let hld='';
  // 区间末持有卡：① 已卖出但卖在区间末之后的历史轮次 ② 区间末仍持有中的 holding（pos 命中）
  const holdSrc = futureSellT ? {t:futureSellT} : (holdingAtEnd?{t:holdingAtEnd,fromHolding:true}:null);
  if(holdSrc){
    const H=holdSrc.t, fromHolding=!!holdSrc.fromHolding;
    // 【2026-12-13 修复】持有中浮盈/现价一律用真实个券收盘价，不用账户权益曲线反推。
    // 优先区间末当天真实收盘价(pxMap)，其次 holding.last_px，最后才回退权益口径(仅历史轮次缺价时)。
    const pxAt=(code,d)=>{const P=D.pxMap;if(!P||!P.c||!P.d)return null;const col=P.c[code];if(!col)return null;const i=P.d.indexOf(d);return i<0?null:col[i];};
    const realEndPx=pxAt(H.code,endD)||H.last_px||null;
    const buyEq=eqAtDate(H.buy), endEq=eqAtDate(endD);
    const pnl=(H.buy_px&&realEndPx)?((realEndPx/H.buy_px-1)*100)
      :((buyEq&&endEq)?((endEq/buyEq-1)*100):0);
    const curPx=realEndPx||((H.buy_px&&pnl!=null)?(Number(H.buy_px)*(1+pnl/100)).toFixed(3):H.buy_px);
    const peakV=H.peak||null;
    const dd=(peakV&&curPx)?(peakV-curPx)/peakV*100:0;
    const stopPx=peakV?(peakV*0.94).toFixed(3):'—';
    let hd=0;
    const hdCurve=detailCurve.length?detailCurve:curve;
    for(let j=hdCurve.length-1;j>=0 && hdCurve[j].pos===H.code;j--) hd++;
    hld=`<div class="trade-card hold" style="margin:8px 0 12px">
      <div class="hd"><b>${rpsVerBadge} 当前持有 · ${H.name} <span class="code">${H.code}</span></b>
        <span class="${cls(pnl)}" style="font-size:14px">浮盈 ${pnl>0?'+':''}${fmt(pnl)}%</span></div>
      <div class="pxrow">
        <span class="px">买入 <b>${H.buy}</b> @ <b>${H.buy_px}</b></span>
        <span class="px">现价 <b>${curPx}</b><span style="font-size:10px;color:var(--muted)"> 区间末${endD}</span></span>
        <span class="px">持有 <b>${hd}</b> 个交易日</span>
        <span class="px">止损线 <b>${stopPx}</b>（最高收盘价回撤6%守本）</span>
      </div>
      ${sigBar(H)}
      <div style="color:var(--muted);margin-top:4px;font-size:11px">浮盈/现价按真实个券收盘价（区间末真实价，非账户权益口径）${peakV?' · 持仓期最高 '+peakV+' · 当前回撤 '+fmt(dd)+'%':''} · ${H.t0?'T+0 可当日回转':'T+1 次日才可卖'}${fromHolding?' · 区间末仍持有中':''}</div>
    </div>`;
  }
  const trades=periodTrades.filter(t=>!t.viewHolding).slice(0,16).map(t=>{
    const sellPx=t.sell_px!=null?t.sell_px:t.last_px;
    const rangeTag=(t.rangeRet!=null)?`<span style="font-size:10px;color:var(--muted)">区间内 <b class="${cls(t.rangeRet)}">${t.rangeRet>0?'+':''}${fmt(t.rangeRet)}%</b>（整轮跨区间）</span>`:'';
    return `<div class="trade-card"><div class="hd"><b>${rpsVerBadge} ${t.name} <span class="code">${t.code}</span>${t.t0?' <span class="tag b" style="font-size:10px;padding:2px 6px">T+0</span>':''}</b><span class="${cls(t.ret)}">${t.ret>0?'+':''}${fmt(t.ret)}%</span>${rangeTag}</div>
      <div class="pxrow">
        <span class="px">买 <b>${t.buy}</b> @ <b>${t.buy_px}</b></span>
        <span class="px">卖 <b>${t.end}</b> @ <b>${sellPx}</b></span>
        <span class="px">持有 <b>${t.days}</b> 天</span>
        <span class="px">卖出 <b style="color:${(t.reason||'').indexOf('止损')>=0?'var(--green)':'var(--blue)'}">${t.reason||'—'}</b></span>
      </div>
      ${sigBar(t)}</div>`;
  }).join('');
  // 【2026-12-14】空仓持币折叠块已移除（用户要求精简版面）
  const benchBlock=bSeries.length?
    `<div style="background:#f8fafc;border:1px solid var(--line);border-radius:8px;padding:9px 12px;margin:10px 0;font-size:12px">
      <b>指数对比（彩色虚线，起点归一）</b> · ${bSeries.map(b=>{
        const r=(b.vals[b.vals.length-1]-1)*100;
        return `<span style="color:${b.color}">${b.name} <b>${r>0?'+':''}${fmt2(r)}%</b></span> · <span>策略超额 <b class="${cls(cum-r)}">${cum-r>0?'+':''}${fmt2(cum-r)}</b></span>`;
      }).join('　')}
    </div>`:'';
  const ovBlock=ovPts?
    `<div style="background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:9px 12px;margin:10px 0;font-size:12px">
      <b style="color:var(--gold)">叠加对照版（金色虚线）= ${mode==='orig'?`高开&gt;${RG.gapLimit}%+拦截版`:'基准+拦截版'}</b> ·
      <span>区间收益 <b class="${cls(cumOv)}">${cumOv>0?'+':''}${fmt(cumOv)}%</b></span> ·
      <span>较主版本（${fmt(cum)}%）${cumOv-cum>=0?'+':''}${fmt(cumOv-cum)} 百分点</span>
      <span style="color:var(--muted)">· 同日期对齐、各自起点归一，可勾选关闭</span>
    </div>`:'';
  const tcBlock=tcPts?
    `<div style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:9px 12px;margin:10px 0;font-size:12px">
      <b style="color:var(--blue)">参考备用档（蓝色点线）= 基准+T日收盘（前视理想）+70/2</b> ·
      <span>区间收益 <b class="${cls(cumTC)}">${cumTC>0?'+':''}${fmt(cumTC)}%</b></span> ·
      <span>较主版本（${fmt(cum)}%）${cumTC-cum>=0?'+':''}${fmt(cumTC-cum)} 百分点</span>
      <span style="color:var(--muted)">· 买入价=信号日T日收盘、买入日期也记为信号日T（假设约14:55出信号即按收盘价成交，含前视、仅理论上限、不可实盘）；叠加持仓RPS20<70连续2日卖出。2026-12-22 替换原T日收盘档，旧数字不作追溯。同日期对齐、各自起点归一</span>
    </div>`:'';
  const o702Block=o702Pts?
    `<div style="background:#f5f3ff;border:1px solid #ddd6fe;border-radius:8px;padding:9px 12px;margin:10px 0;font-size:12px">
      <b style="color:${O702C}">70/2候选（紫色长虚线）= 基准+拦截版 · 70/2候选（未上线）</b> ·
      <span>区间收益 <b class="${cls(cumO702)}">${cumO702>0?'+':''}${fmt(cumO702)}%</b></span> ·
      <span>较主版本高开+拦截版（${fmt(cum)}%）${cumO702-cum>=0?'+':''}${fmt(cumO702-cum)} 百分点</span>
      <span style="color:var(--muted)">· 现役卖出链后叠加「持仓RPS20<70连续2日卖出」，候选方案、未上线；同日期对齐、各自起点归一，可勾选关闭</span>
    </div>`:'';
  const g702Block=g702Pts?
    `<div style="background:#f0fdfa;border:1px solid #99f6e4;border-radius:8px;padding:9px 12px;margin:10px 0;font-size:12px">
      <b style="color:${G702C}">70/2候选（青色点线）= 高开+拦截版 · 70/2候选（未上线）</b> ·
      <span>区间收益 <b class="${cls(cumG702)}">${cumG702>0?'+':''}${fmt(cumG702)}%</b></span> ·
      <span>较主版本高开+拦截版（${fmt(cum)}%）${cumG702-cum>=0?'+':''}${fmt(cumG702-cum)} 百分点</span>
      <span style="color:var(--muted)">· 高开拦截版卖出链后叠加「持仓RPS20<70连续2日卖出」，候选方案、未上线；同日期对齐、各自起点归一，可勾选关闭</span>
    </div>`:'';
  const gapBlock=(R.gapLimit&&R.skippedGaps&&R.skippedGaps.length)?
    `<div style="background:#fef2f2;border:1px solid #fecaca;border-radius:8px;padding:9px 12px;margin:10px 0;font-size:12px">
      <b style="color:var(--red)">高开过滤：买入日开盘较前收盘 >${R.gapLimit}% 时放弃信号（共规避 ${R.skippedGaps.length} 次）</b>
      <div style="color:var(--muted);margin-top:4px">T+1 制度下追高开会锁定一天无法止损；过滤后最差单笔由 −15.6% 收敛至 −12.5%。</div>
      <div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:4px 8px">${R.skippedGaps.filter(g=>g.date>=startD&&g.date<=endD).slice(0,12).map(g=>`<span style="font-size:11px;color:var(--muted)">${g.date} ${g.name} 高开<b class="up">+${fmt(g.gap)}%</b></span>`).join('')}</div>
    </div>`:'';
  el.innerHTML=svg+
    `<div class="statline"><span>区间 <b>${startD} ~ ${endD}</b></span><span>区间收益 <b class="${cls(cum)}">${cum>0?'+':''}${fmt2(cum)}%</b></span><span>最大回撤 <b class="down">${fmt2(mdd)}%</b></span><span>轮次 <b>${statTrades.length}</b></span><span>胜率 <b>${fmt(winRate)}%</b></span><span>平均持仓 <b>${fmt(avgDays)}天</b></span></div>`+
    benchBlock+ovBlock+tcBlock+o702Block+g702Block+gapBlock+
    `<div class="note">买入：${R.buyRule}${R.gapLimit?`<br>追高过滤：开盘高开>${R.gapLimit}% 放弃`:''}${R.run10Limit>0?`<br>涨幅拦截：T日选中候选前10日涨幅>${R.run10Limit}% 则整条信号作废、保持空仓（不顺延、不当日回买）`:''}<br>卖出：${R.sellRule}（peak 按持仓期最高收盘价→当日收盘价判定；跌破MA20按收盘价判定）<br><span style="color:var(--ink)">红线=${mode==='gap'?'高开+拦截版(现役)':'基准+拦截版'}净值（空仓持币）${bSeries.length?'，彩色虚线=所选指数':''}${ovPts?'，金色虚线=叠加对照版':''}${tcPts?'，蓝色点线=T日收盘+70/2(前视理想)':''}${o702Pts?'，紫色长虚线=基准+70/2候选(未上线)':''}${g702Pts?'，青色点线=高开+70/2候选(未上线)':''}</span></div>`+
    `<div style="margin-top:14px;display:flex;align-items:center;gap:10px;flex-wrap:wrap"><b style="font-size:13px">轮动明细</b>`+
      `<span class="tabs" id="rpsTradeTabs" style="display:inline-flex"><button data-tmode="orig" class="${tradeMode==='orig'?'on':''}">基准+拦截版</button>${hasO702?`<button data-tmode="orig702" class="${tradeMode==='orig702'?'on':''}" style="font-size:11px;opacity:.88" title="候选·未上线：在现役卖出链后叠加持仓RPS20<70连续2日卖出">基准+70/2候选</button>`:''}<button data-tmode="gap" class="${tradeMode==='gap'?'on':''}">高开+拦截版（防追高）</button>${hasG702?`<button data-tmode="gap702" class="${tradeMode==='gap702'?'on':''}" style="font-size:11px;opacity:.88" title="候选·未上线：在现役卖出链后叠加持仓RPS20<70连续2日卖出">高开+70/2候选</button>`:''}${hasTC?`<button data-tmode="tc" class="${tradeMode==='tc'?'on':''}">基准+T日收盘（前视理想）+70/2</button>`:''}</span>`+
      `<span style="font-size:11px;color:var(--muted)">${rpsVerLabel} · 卖出日在区间内或区间末持有，最近16轮；跨区间买入轮次标注「区间内收益」</span></div>`+(hld+trades||'<div class="note">该区间无交易</div>')+
    (periodTrades.length>16?`<div class="note">区间内共 ${periodTrades.length} 轮，仅展示最近16轮</div>`:'');
    // 明细版本切换按钮（在明细区，与曲线版本解耦）
    const tt=document.getElementById('rpsTradeTabs');
    if(tt)tt.querySelectorAll('button').forEach(b=>{
      b.onclick=()=>{tradeMode=b.dataset.tmode;render();};
    });
  }
  // 切换按钮: 曲线区只保留"叠加对照版曲线"，版本切换已移至明细区
  const hasGap=RG&&RG.curve&&RG.curve.length;
  const overlayHtml=(hasGap?`<label style="font-size:12px;cursor:pointer;color:var(--muted);margin-right:14px"><input type="checkbox" id="replayGapOverlay" ${showGap?'checked':''} style="vertical-align:middle"> 叠加对照版（${mode==='orig'?'高开+拦截':'基准+拦截'}）</label>`:'')
    +(hasTC?`<label style="font-size:12px;cursor:pointer;color:var(--muted);margin-right:14px"><input type="checkbox" id="replayTCOverlay" ${showTC?'checked':''} style="vertical-align:middle"> 叠加参考档（基准+T日收盘+70/2·前视理想）</label>`:'')
    +(hasO702?`<label style="font-size:12px;cursor:pointer;color:${O702C};margin-right:14px"><input type="checkbox" id="replayO702Overlay" ${showO702?'checked':''} style="vertical-align:middle"> 叠加 70/2候选（基准·紫）</label>`:'')
    +(hasG702?`<label style="font-size:12px;cursor:pointer;color:${G702C};margin-right:14px"><input type="checkbox" id="replayG702Overlay" ${showG702?'checked':''} style="vertical-align:middle"> 叠加 70/2候选（高开·青）</label>`:'');
  if(overlayHtml){
    tabsEl.innerHTML=overlayHtml;
    const ovCb=document.getElementById('replayGapOverlay');
    if(ovCb)ovCb.onchange=()=>{showGap=ovCb.checked;render();};
    const tcCb=document.getElementById('replayTCOverlay');
    if(tcCb)tcCb.onchange=()=>{showTC=tcCb.checked;render();};
    const o702Cb=document.getElementById('replayO702Overlay');
    if(o702Cb)o702Cb.onchange=()=>{showO702=o702Cb.checked;render();};
    const g702Cb=document.getElementById('replayG702Overlay');
    if(g702Cb)g702Cb.onchange=()=>{showG702=g702Cb.checked;render();};
  }else{tabsEl.style.display='none';}
  const cFirst=R0.curve[0].date, cLast=R0.curve[R0.curve.length-1].date;
  rangeEl.innerHTML=RANGES.map(r=>`<button data-range="${r.k}" class="${r.k===range?'on':''}">${r.label}</button>`).join('')+
    `<span class="custom-range" id="replayCustom"><input type="date" id="replayCS" value="${cFirst}" min="${cFirst}" max="${cLast}"><span style="color:var(--muted)">至</span><input type="date" id="replayCE" value="${cLast}" min="${cFirst}" max="${cLast}"><button class="range-apply" id="replayApply">应用</button><span id="replayCustomMsg" style="color:var(--muted)"></span></span>`;
  rangeEl.querySelectorAll('button[data-range]').forEach(b=>{
    b.onclick=()=>{
      rangeEl.querySelectorAll('button[data-range]').forEach(x=>x.classList.toggle('on',x===b));
      range=b.dataset.range;
      const box=document.getElementById('replayCustom');
      if(box)box.style.display=(range==='custom')?'flex':'none';
      render();
    };
  });
  const rApply=document.getElementById('replayApply');
  if(rApply)rApply.onclick=()=>{
    const s=document.getElementById('replayCS').value, e=document.getElementById('replayCE').value;
    if(!s||!e){document.getElementById('replayCustomMsg').textContent='请选择起止日期';return;}
    if(s>e){document.getElementById('replayCustomMsg').textContent='起始不能晚于结束';return;}
    customStart=s;customEnd=e;
    document.getElementById('replayCustomMsg').textContent=`区间 ${s} ~ ${e}`;
    render();
  };
  buildBenchSelector('replayBench',benchSel,render);
  render();
})();

// ===== 历史日报归档 =====
(function(){
  const el=document.getElementById('archDates');
  const tbl=document.getElementById('archTable');
  const A=D.archive||[];
  if(!A.length){el.innerHTML='<span style="color:var(--muted);font-size:12px">暂无归档</span>';tbl.innerHTML='';return;}
  let cur=0;
  const render=()=>{
    Array.from(el.children).forEach((b,i)=>b.classList.toggle('on',i===cur));
    const day=A[cur];
    const pctCell=(v)=>v==null?'—':`<span class="${v>0?'up':v<0?'down':''}">${v>0?'+':''}${v.toFixed(2)}</span>`;
    tbl.innerHTML='<thead><tr><th>#</th><th>代码</th><th>名称</th><th>主题</th><th title="全看板统一口径：RPS20×连续强势天数+RPS20×连续前10天数×0.5（与候选榜/买入信号同公式），本表按此倒序">趋势分 ⓘ</th><th title="连续多少个交易日 RPS20≥90（含当日），趋势分第一乘数">连续强势 ⓘ</th><th title="连续多少个交易日 RPS20 排名进全池前10（含当日），趋势分第二乘数×0.5">连续前10 ⓘ</th><th title="收盘价÷10交易日前收盘价−1">10日涨幅% ⓘ</th><th title="收盘价÷20交易日前收盘价−1">20日涨幅% ⓘ</th><th>RPS20</th><th>RPS10</th><th>RPS5</th><th>RPS60</th></tr></thead><tbody>'+
      day.rows.map((r,i)=>`<tr><td>${i+1}</td><td class="code">${r.code}</td><td>${r.name}</td><td>${r.theme}</td><td class="up">${fmt2(r.trend)}</td><td>${r.streak==null?'—':r.streak+'天'}</td><td>${r.top10d==null?'—':r.top10d+'天'}</td><td>${pctCell(r.ret10)}</td><td>${pctCell(r.ret20)}</td><td class="up">${fmt(r.rps[20])}</td><td>${fmt(r.rps[10])}</td><td>${fmt(r.rps[5])}</td><td>${fmt(r.rps[60])}</td></tr>`).join('')+'</tbody>';
    document.getElementById('archNote').innerHTML=`${day.date} · 全池趋势分前十 · 按趋势分倒序（行号=当日全池趋势分名次，可与候选榜"昨N"对照）· 点击查看其他交易日（共 ${A.length} 天）<br><b>趋势分公式</b>＝RPS20 × 连续强势天数 ＋ RPS20 × 连续前10天数 × 0.5（全看板统一口径，与候选榜/买入信号/回测选股同公式）；连续强势＝RPS20≥90 连续天数，连续前10＝RPS20 全池排名进前10 连续天数，均含当日。以 12-15 第三名科创50为例：98.1×13 ＋ 98.1×13×0.5 ≈ 1912.9。`;
  };
  A.forEach((d,i)=>{const b=document.createElement('button');b.textContent=d.date.slice(5);b.title=d.date;b.onclick=()=>{cur=i;render();};el.appendChild(b);});
  render();
})();

// ===== 买入信号归档（近30交易日, 实盘口径, 按日期切换）=====
(function(){
  const tbl=document.getElementById('sigArchTable'), elDates=document.getElementById('sigArchDates');
  if(!tbl||!elDates)return;
  const S=D.signalArchive||[];
  if(!S.length){elDates.innerHTML='';tbl.innerHTML='<tbody><tr><td style="color:var(--muted)">暂无买入信号归档</td></tr></tbody>';return;}
  const lim=D.signalArchiveLimit||15;
  const pct=(v)=>v==null?'—':`<span class="${v>0?'up':v<0?'down':''}">${v>0?'+':''}${Number(v).toFixed(2)}</span>`;
  let cur=0;
  const renderArch=()=>{
    Array.from(elDates.children).forEach((b,i)=>b.classList.toggle('on',i===cur));
    const day=S[cur]||{}, sigs=(day.signals||[]).slice().sort((a,b)=>(b.trend||0)-(a.trend||0));
    if(!sigs.length){
      tbl.innerHTML='<thead><tr><th>信号日</th><th>名称</th><th>状态</th></tr></thead>'+
        `<tbody><tr><td>${day.date||'—'}</td><td style="color:var(--muted)">无合格信号</td><td><span class="sig" title="当日无标的同时满足完整买入条件">无信号</span></td></tr></tbody>`;
    }else{
      tbl.innerHTML='<thead><tr><th>信号日</th><th>代码</th><th>名称</th><th>主题</th>'+
        '<th title="RPS20×连续强势天数+RPS20×连续前10天数×0.5，当日全部合格信号按趋势分倒序">趋势分 ⓘ</th>'+
        '<th>RPS20</th><th>RPS60</th><th title="连续多少个交易日进 RPS20 前5（需≥3）">进前5 ⓘ</th>'+
        `<th title="信号日收盘÷10交易日前收盘−1；>${lim}%标注追高作废">前10日涨幅% ⓘ</th>`+
        '<th>状态</th></tr></thead><tbody>'+
        sigs.map(x=>{
          const st=x.blocked
            ?`<span class="sig sig-回避" title="前10日涨幅 ${fmt2(x.runup10)}% > ${lim}%，追高作废、不顺延">追高作废</span>`
            :`<span class="sig sig-建仓" title="RPS20>95、RPS60>80、连续≥3日进前5、溢价≤5%、前10日涨幅≤${lim}%，T+1开盘执行">有效信号</span>`;
          return `<tr><td>${day.date}</td><td class="code">${x.code}</td><td>${x.name}</td><td>${x.theme}</td>`+
            `<td class="up">${x.trend==null?'—':fmt2(x.trend)}</td><td>${x.r20==null?'—':fmt(x.r20)}</td><td>${x.r60==null?'—':fmt(x.r60)}</td>`+
            `<td>${x.streak5}天</td><td>${pct(x.runup10)}</td><td>${st}</td></tr>`;
        }).join('')+'</tbody>';
    }
    const nValid=sigs.filter(x=>!x.blocked).length, nBlock=sigs.length-nValid;
    const totalSig=S.reduce((a,x)=>a+(x.signals||[]).length,0);
    document.getElementById('sigArchNote').innerHTML=
      `${day.date||'—'} · 合格候选 ${day.qualified||0} 只，溢价&gt;5% 剔除 ${day.premiumDropped||0} 只，列出 <b>${sigs.length}</b> 只（有效 ${nValid} · 追高作废 ${nBlock}）。`+
      `近 ${S.length} 个交易日共 ${totalSig} 条信号，点上方日期切换；当天无合格信号则显示「无合格信号」。`+
      `合格＝RPS20&gt;95、RPS60&gt;80、连续≥3日进前5、溢价≤5%；当天全部合格候选按趋势分倒序列出，前10日涨幅&gt;${lim}% 标「追高作废」（不再只取趋势分第一、不再顺延）。`+
      `仅记录截面信号，未叠加持仓状态（实盘持仓中不另起买点，须卖出后才切换）；此为展示层回溯，不改回测。溢价列已移除，但筛选时仍按溢价≤5% 剔除：最新一日溢价用实时 IOPV（与实盘判定卡同口径，来源 ${day.premSrc||'IOPV'}），历史日无 IOPV 存档、仍用单位净值（滞后，仅回溯参考）。`;
  };
  S.slice(0,30).forEach((x,i)=>{const b=document.createElement('button');b.textContent=(x.date||'').slice(5);b.title=x.date;b.onclick=()=>{cur=i;renderArch();};elDates.appendChild(b);});
  renderArch();
})();

// ===== 动量 买卖信号实时判定（现价项随刷新重算 / 趋势项保持收盘快照；不改执行口径）=====
function renderMomLive(){
  const box=document.getElementById('momLive');
  if(!box)return;
  const L=(D.momentum&&D.momentum.liveSignals)||null;
  if(!L){
    box.innerHTML='<div class="note">实时判定数据尚未生成。双击「一键更新.bat」后会自动产出；本面板仅用于盘中/尾盘辅助预判，不改变任何执行口径。</div>';
    return;
  }
  const S=L.sells||[], P=L.position||{}, PA=L.params||{};
  const bs=momBasis(L);
  const livePx=livePxOf((L.holding&&L.holding.code)||'');
  const px=livePx!=null?livePx:bs.snapPx;
  const tagLive=livePx!=null?SRCLIVE:SRCSNAP;
  const isCash=!L.holding||L.holding.code==='CASH'||!L.holding.code;
  const retPct=bs.buyPx>0?(px/bs.buyPx-1)*100:(Number(P.retPct)||0);
  const ddPct=bs.peakPx>0?(px/bs.peakPx-1)*100:(Number(P.curDdPct)||0);
  const m1s=bs.p20s>0?(px/bs.p20s-1)*100:bs.m1s;
  const pct=v=>(v==null?'-':(Number(v)*100).toFixed(0)+'%');

  let html=`<div class="live-wrap">`+
    `<div class="live-banner"><b>⚠ 辅助预判</b>：判定基准截至 <b>${L.date||'-'}</b>（生成 ${L.generatedAt||'-'}）。`+
      `<span class="src-tag src-live">实时</span>现价/浮盈/回撤/破位距离/止损止盈距离`+
      (livePx!=null?`已按 <b>${RTTime||'实时'}</b> 重算（现价 ${px.toFixed(3)}）`:`仍为收盘快照，点「刷新实时行情」后按实时价重算`)+
      `；<span class="src-tag src-snap">收盘快照</span>趋势项/评分/排名/均线/峰值盘中不重算。`+
      `<b>一切以收盘确认为准</b>。<span class="lv-date">卖出触发当日收盘成交</span></div>`;
  if(L.buy&&L.buy.code) html+=iopvAlert(L.buy.code, '下一待买入 '+(L.buy.name||''));

  html+=`<div class="live-sec-title"><span class="live-dot"></span>卖出条件实时判定 <span class="tag" style="font-size:10px;padding:2px 7px;background:var(--gold);color:#fff">现役高开+拦截版</span> <span class="live-sub">对当前持仓逐条判定，任一触发即卖出</span></div>`+
    (isCash
      ? `<div class="hold-spotlight empty"><span class="hs-tag">当前持仓 ETF</span><span class="hs-name">当前空仓 · 持币观望</span></div>`
      : `<div class="hold-spotlight"><span class="hs-tag">当前持仓 ETF</span>`+
        `<span class="hs-name">${(P.name||L.holding.code||'')}<span class="hs-code">${L.holding.code||''}</span></span>`+
        `<div class="hs-metrics">`+
          `<div>现价<b>${px.toFixed(3)}${tagLive}</b></div>`+
          `<div>成本<b>${bs.buyPx||'-'}</b></div>`+
          `<div>浮盈<b style="color:${retPct>=0?'var(--red)':'var(--green)'}">${retPct>=0?'+':''}${retPct.toFixed(2)}%</b></div>`+
          `<div>当前回撤<b>${ddPct.toFixed(2)}%</b></div>`+
        `</div></div>`);
  if(isCash){
    html+=`<div class="note">当前空仓，无卖出条件需要判定。</div>`;
  }else{
    html+=`<div class="live-buy-head" style="margin-bottom:9px">`+
      `<span class="bsig-badge ${L.anyTriggered?'':'hold'}">${L.anyTriggered?'有卖出条件已触发':'暂无卖出触发'}</span>`+
      `<b style="font-size:14px">现价 ${px.toFixed(3)}${tagLive} · 成本 ${bs.buyPx||'-'}</b>`+
      `<span style="font-size:12px;color:${retPct>=0?'var(--red)':'var(--green)'}">浮盈 ${retPct>=0?'+':''}${retPct.toFixed(2)}%${tagLive}</span>`+
      `<span style="font-size:12px;color:var(--muted)">峰值 ${bs.peakGain>=0?'+':''}${bs.peakGain.toFixed(1)}%${SRCSNAP} · 当前回撤 ${ddPct.toFixed(2)}%${tagLive} · 排名 第${P.rank||'-'}名${SRCSNAP} · 评分 ${fmt(P.score)}${SRCSNAP}</span></div>`;
    if(S.length){
      const row=(s)=>{
        let cur=s.cur,distText=s.distText,distPct=s.distPct,trig=s.triggered,tag=SRCSNAP;
        if(s.id==='趋势1'&&bs.ma20!=null){
          tag=tagLive;cur=px.toFixed(4);distPct=(px/bs.ma20-1)*100;trig=px<bs.ma20;
          distText=trig?'已跌破 MA20':('还需跌 '+Math.max(0,distPct).toFixed(2)+'% 破 MA20');
        }else if(s.id==='趋势3'&&bs.p20s>0){
          tag=tagLive;cur=(m1s>0?'+':'')+m1s.toFixed(2)+'%';distPct=m1s;trig=m1s<0;
          distText=trig?'20日涨幅已转负':('还需回落 '+Math.max(0,m1s).toFixed(2)+'% 才转负');
        }else if(s.id==='固定止损'&&bs.buyPx>0){
          tag=tagLive;cur=(retPct>0?'+':'')+retPct.toFixed(2)+'%';distPct=retPct+8;trig=retPct<=-8;
          distText=trig?'已触及固定止损':('还需跌 '+Math.max(0,distPct).toFixed(2)+'% 到 -8%');
        }else if(s.id==='守本6%'){
          tag=SRCMIX;
          const peakOk=bs.peakGain>=5,ddOk=ddPct<=-6;trig=(!peakOk)&&ddOk;
          cur='峰值'+(bs.peakGain>=0?'+':'')+bs.peakGain.toFixed(1)+'%/回撤'+ddPct.toFixed(2)+'%';
          distText=peakOk?'已进守利档，本条不适用':(ddOk?'已触发守本':('还需回落 '+Math.max(0,-6-ddPct).toFixed(2)+'% 到 -6%'));
        }else if(s.id==='锁利4%'){
          tag=SRCMIX;
          const peakOk=bs.peakGain>=5,ddOk=ddPct<=-4;trig=peakOk&&ddOk;
          cur='峰值'+(bs.peakGain>=0?'+':'')+bs.peakGain.toFixed(1)+'%/回撤'+ddPct.toFixed(2)+'%';
          if(!peakOk)distText='峰值未达5%，还差'+(5-bs.peakGain).toFixed(2)+'%';
          else distText=ddOk?'已触发锁利':('峰值已达标，回撤还需扩大 '+Math.max(0,-4-ddPct).toFixed(2)+'% 到 -4%');
        }
        const rowCls=trig?'touch':(s.switched?'':'off');
        const w=distPct==null?0:Math.max(4,100-Math.min(100,Math.abs(Number(distPct))*3));
        const streak=String(s.id||'').indexOf('趋势')===0||String(s.id||'').indexOf('相对')===0
          ? '<span class="ls-streak s0">即时判定</span>'
          : `<span class="ls-streak s${Math.min(s.streak||0,2)}">${s.switched?`连续 ${s.streak||0}/${s.need||'-'}`:'未启用'}</span>`;
        return `<div class="live-sell ${rowCls}"><span class="ls-id">${s.id}</span>`+
          `<div class="ls-main"><div class="ls-name">${s.name}${streak}${tag}</div>`+
          `<div class="ls-meta">当前 ${cur}<span class="sep">|</span>阈值 ${s.thr}</div></div>`+
          `<div class="ls-meter"><div class="ls-dist" title="${distText||''}">${trig?'已触发':(distText||'—')}</div>`+
          (distPct!=null?`<div class="ls-bar"><i style="width:${w.toFixed(0)}%"></i></div>`:'')+
          `</div></div>`;
      };
      html+=`<div class="live-sell-list">`+S.map(row).join('')+`</div>`;
    }else{
      html+=`<div class="note">当前无风险持仓，卖出条件不适用。</div>`;
    }
  }

  html+=`<div class="live-foot">执行口径：趋势1–5 / 相对4–5 连续 ${PA.need||'-'} 日确认；固定止损 ${pct(PA.stopLoss)}；移动止盈 峰值≥${pct(PA.trigGain)} 且回撤≥${PA.drawdown!=null?(Number(PA.drawdown)*100).toFixed(0)+'%':'-'}；评分线 ${PA.scoreMin!=null?PA.scoreMin:'-'}；排名跌出前 ${PA.rankOut!=null?PA.rankOut:'-'}；评分低于 ${PA.scoreBelow!=null?PA.scoreBelow:'-'}。<br>提示：<span class="src-tag src-live">实时</span>项随刷新按现价重算；<span class="src-tag src-snap">收盘快照</span>项来自 T-1 收盘、盘中不变；❌ 仅表示当前未满足、不等于马上卖出；一切以收盘确认为准。</div>`+
    `</div>`;
  box.innerHTML=html;
}
renderMomLive();

// ===== 动量轮动回测结果 =====
(function(){
  const M=D.momentum;
  if(!M||!M.available){
    ['momPerf','momTrades','momRankTable','momCurve'].forEach(id=>{
      const e=document.getElementById(id);if(e)e.innerHTML='<div class="note">回测结果尚未生成。双击「一键更新.bat」后会自动产出动量轮动回测报告。</div>';
    });
    return;
  }
  document.getElementById('momPerfMeta').textContent='固定参数基准 · 产出 '+M.stamp;

  // ---- 当前持仓 / 买入信号 / 明日候选（格式对齐RPS轮动买入信号 .bsig-* 卡片）----
  const H=M.holding, HG=(M.gap1&&M.gap1.holding)||null, CAND=M.candidates||[], curve=M.curve||[];
  let statusHtml='';
  const lastDate=curve.length?curve[curve.length-1].d:'末日';
  // ① 当前持仓：基准版 vs 高开1%版 并排（回测末日快照）
  // 2026-12-14 修正：现价/浮盈改用 pxMap 的末日真实收盘价，与 RPS 持仓卡、动量实时判定面板同口径。
  //   原用 equity÷shares 反推现价：shares 按含滑点成交价计、equity 曲线含现金/费用，反推价会系统性偏离真实收盘
  //   （实证 512690 反推 0.488 vs 真实 0.484，浮盈虚高约 0.8pct）。真实价缺失时留空，不再反推。
  const pxAtEnd=(code,d)=>{
    const P=D.pxMap; if(!P||!P.c||!P.d||!P.c[code])return null;
    const i=P.d.indexOf(d||P.d[P.d.length-1]);
    return i<0?null:P.c[code][i];
  };
  const momHoldCard=(hold,verTag,verColor)=>{
    if(!hold)return `<div class="bsig-kv" style="color:var(--muted)">${verTag}：无数据</div>`;
    const isDef=hold.code==='CASH'||!hold.code;
    let px=null, pnlPct='';
    if(hold.buyPx && !isDef){
      px = pxAtEnd(hold.code, hold.date);
      if(px!=null) pnlPct=(px/hold.buyPx-1)*100;
    }
    return `<div style="flex:1;min-width:300px;border:1px solid var(--line);border-radius:9px;padding:10px 12px;background:#fff">
      <div class="bsig-top" style="margin-top:0"><span class="tag" style="font-size:10px;padding:2px 7px;background:${verColor};color:#fff">${verTag}</span></div>
      <div class="bsig-top" style="margin-top:4px"><span class="bsig-badge ${isDef?'safe':'hold'}">${isDef?'当前空仓':'当前持仓'}</span>`+
      `<b style="font-size:16px">${isDef?'资金持币观望':hold.name+' <span class="code">'+hold.code+'</span>'}</b></div>`+
      `<div class="bsig-grid">`+
        `<div class="bsig-kv"><div class="k">建仓日</div><div class="v" style="font-size:14px">${(!isDef&&hold.buyPx)?(hold.buyDate||'-'):'-'}</div></div>`+
        `<div class="bsig-kv"><div class="k">建仓价</div><div class="v" style="font-size:14px" title="回测记录的建仓成交价">${(!isDef&&hold.buyPx)?hold.buyPx:'-'}</div></div>`+
        `<div class="bsig-kv"><div class="k">${isDef?'状态':'浮动盈亏'}</div><div class="v ${!isDef&&pnlPct!==''?cls(pnlPct):''}">${isDef?'空仓持币':(pnlPct!==''?(pnlPct>0?'+':'')+pnlPct.toFixed(2)+'%':'风险持仓')}</div></div>`+
      `</div>`+
      `<div class="note" style="margin-top:8px;font-size:11px">${hold.date||lastDate} 收盘快照${(!isDef&&px!=null)?' · 现价 '+px.toFixed(3)+'（真实收盘，与下方实时判定同口径）':''}${(!isDef&&hold.buyScore!=null)?' · 建仓评分 '+fmt(hold.buyScore):''}</div>
    </div>`;
  };
  if(H||HG){
    statusHtml+=`<div style="font-size:12px;color:var(--muted);margin-bottom:7px">回测末日持仓快照（高开+拦截版＝现役主策略；基准版并列仅供对照）</div>`+
      `<div style="display:flex;gap:12px;flex-wrap:wrap;align-items:stretch">`+
        momHoldCard(H,'基准版（对照）','var(--muted)')+
        momHoldCard(HG,'高开+拦截版（现役）','var(--gold)')+
      `</div>`;
  }
  // ② 截面第一 vs 当前持仓：动量引擎「持有只查平仓、空仓才查开仓」(signal_engine.py:3, backtest_engine.py:50-59)。
  //    只有「持仓已触发卖出」或「当前空仓」，且截面第一通过全部入场闸门(含溢价≤5%)时，才存在待买入信号。
  const ML=(M.liveSignals&&M.liveSignals.buy)||{};
  const LS=M.liveSignals||null;
  const sellTrig=!!(LS&&LS.sells&&LS.sells.some(s=>s.triggered));
  const holdingCash=!HG||HG.code==='CASH';
  if(CAND.length){
    const first=CAND[0];
    const sameAsHold = HG && HG.code===first.code;  // 现役=高开+拦截版，持仓一致性按其判定
    if(!sameAsHold && (holdingCash || sellTrig) && ML.code===first.code && ML.allPass){
      statusHtml+=`<div class="bsig-top" style="margin-top:14px"><span class="bsig-badge">待买入</span>`+
        `<b style="font-size:17px">${first.name} <span class="code">${first.code}</span></b>`+
        `<span style="font-size:12px;color:var(--muted)">${lastDate} 收盘截面第一 · T+1 开盘执行</span></div>`+
        `<div class="sig-note">触发条件：${sellTrig?'当前持仓已触发卖出条件':'当前空仓'}，且截面第一评分≥75、5 项绝对动量与溢价闸门全部通过；T日收盘出信号，T+1开盘成交。</div>`+
        `<div class="bsig-grid">`+
          `<div class="bsig-kv"><div class="k">评分</div><div class="v up">${fmt(first.score)}</div></div>`+
          `<div class="bsig-kv"><div class="k">20日涨幅</div><div class="v ${cls(first.m1)}">${first.m1>0?'+':''}${fmt(first.m1)}%</div></div>`+
          `<div class="bsig-kv"><div class="k">截面排名</div><div class="v">第 1 名</div></div>`+
          `<div class="bsig-kv"><div class="k">执行时点</div><div class="v" style="font-size:14px">T+1 开盘</div></div>`+
        `</div>`+
        `<div class="note" style="margin-top:10px">${sellTrig?'持仓卖出落账后':'空仓状态下'}下一交易日开盘切入；高开&gt;1% 或开盘前闸门变化则放弃。</div>`;
    } else if(!sameAsHold && !holdingCash && !sellTrig){
      statusHtml+=`<div class="note" style="margin-top:10px;font-size:11px">截面第一 ${first.name} <span class="code">${first.code}</span> 与持仓不同，但当前持仓未触发任何卖出条件；按规则「持有只查平仓」，不换仓，仅作观察。</div>`;
    } else if(!sameAsHold && (holdingCash || sellTrig) && ML.code===first.code && !ML.allPass){
      const fails=(ML.checks||[]).filter(c=>!c.pass).map(c=>c.k+'（'+c.cur+'）').join('、');
      statusHtml+=`<div class="note" style="margin-top:10px;font-size:11px">截面第一 ${first.name} <span class="code">${first.code}</span> 未过全部入场闸门${fails?'：'+fails:''}，不生成买单。</div>`;
    }
  }
  // ③ 明日候选（绝对动量通过 Top4 · 2026-12-14 由 Top5 精简为前4）
  if(CAND.length){
    // 霸榜标记：只标在榜首(#1)，与实时买一同口径；数据来自只读信号JSON，code一致才标，避免张冠李戴
    statusHtml+=`<div class="bsig-top" style="margin-top:14px"><span class="bsig-badge safe">明日候选</span>`+
      `<b style="font-size:14px">绝对动量通过 · Top4</b><span style="font-size:11px;color:var(--muted);font-weight:400"> · 榜首带霸榜天数与前10日涨幅</span></div>`+
      `<div class="bsig-grid">`+
        CAND.slice(0,4).map((c,i)=>`<div class="bsig-kv"><div class="k">#${c.rank}</div><div class="v" style="font-size:13px">${c.name||c.code} <span class="code">${c.code}</span> <span class="up">${fmt(c.score)}</span>${i===0&&ML.code===c.code?leadMark(ML,'需先过买入门槛（评分≥75且5项绝对动量全过）才计入，未合格日中断重算'):''}</div></div>`).join('')+
      `</div>`;
  }
  const momStatus=document.getElementById('momStatus');if(momStatus)momStatus.innerHTML=statusHtml;

  // ---- 绩效指标卡已按用户要求全部移除，仅保留策略规则释义 ----
  const perf=M.perf||[];
  if(perf.length){
    document.getElementById('momPerf').innerHTML=
      '<details style="margin-top:10px;border:1px solid var(--line);border-radius:8px;padding:8px 12px"><summary style="cursor:pointer;font-size:12px;font-weight:700;color:var(--blue)">📖 评分 · 绝对动量 · 平仓条件（点开看）</summary>'+
      '<div style="font-size:11px;line-height:1.9;color:var(--muted);margin-top:8px">'+
      '<b style="color:var(--ink)">五指标横截面评分（0–100）</b>：M1=20日涨幅、M2=价格/MA20−1、M3=价格/MA20(t−5)−1、M4=MA20/MA60−1、M5=MA20/MA60(t−5)−1；每日对全池合格ETF各自排百分位(并列取平均)，按权重 30%/15%/10%/30%/15% 加权得总分。<br>'+
      '<b style="color:var(--ink)">绝对动量（开仓过滤）</b>：评分≥75 且同时满足 5 条——20日涨幅&gt;0、价格&gt;MA20、MA20&gt;MA60、价格&gt;MA20(t−5)、MA20&gt;MA60(t−5)。全按评分降序取第一个全部通过的ETF；<b>高溢价剔除</b>：回测用溢价率＝收盘价/单位净值−1，&gt;5% 的候选剔除后顺延下一名（净值缺失不过滤）；<b>实时判定层改用 IOPV 溢价＝现价/IOPV−1</b>（2026-12-31 起，规避单位净值 T-1 滞后伪溢价，IOPV 缺失回退净值）。<br>'+
      '<b style="color:var(--ink)">平仓条件</b>：趋势1 连续2日收盘&lt;MA20；趋势2 连续2日MA20&lt;MA60；趋势3 连续2日20日涨幅&lt;0；相对4 连续2日排名跌出前3；相对5 连续2日评分&lt;65；三段式风控：固定止损−8%（兜底）/ 浮盈&lt;5%且最高收盘回撤≥6%守本 / 浮盈≥5%且最高收盘回撤≥4%锁利。<br>'+
      '<b style="color:var(--ink)">交易规则</b>：买入＝T日收盘出信号→T+1开盘成交；卖出＝平仓条件触发当日收盘价成交（2026-12-12改为与RPS轮动一致）；单ETF 100%仓，无合格标的则空仓持币；成交价含 0.05% 滑点，佣金万2.5（最低5元）。'+
      '</div></details>';
  }

  // ---- 净值曲线（内联 SVG，仿RPS轮动） ----
  const RANGES=[
    {k:'1w',n:5,label:'近一周'},{k:'1m',n:21,label:'近一个月'},{k:'1q',n:63,label:'一季度'},
    {k:'6m',n:126,label:'半年'},{k:'ytd',n:0,label:'今年来'},
    {k:'1y',n:244,label:'近一年'},{k:'all',n:0,label:'全部'},
    {k:'custom',n:0,label:'自定义区间'},
  ];
  let range='all', showGap=true, showTC=false, showSW=false;   // 基准版参照虚线默认叠加；T_close/信号换仓参考档默认不叠加(用户可勾选)
  let customStart='', customEnd='';
  const benchSel2=new Set();
  if(curve.length){
    const tabsEl=document.getElementById('momRangeTabs');
    const hasGap=M.gap1&&M.gap1.available&&Object.keys(M.gap1.curve||{}).length>0;
    const hasTC=M.tclose&&M.tclose.available&&Object.keys(M.tclose.curve||{}).length>0;
    const hasSW=M.switch&&M.switch.available&&Object.keys(M.switch.curve||{}).length>0;
    const cFirst=curve[0].d, cLast=curve[curve.length-1].d;
    tabsEl.innerHTML=RANGES.map(r=>`<button data-r="${r.k}" class="${r.k==='all'?'on':''}">${r.label}</button>`).join('')+
      (hasGap?`<label style="margin-left:12px;font-size:12px;cursor:pointer;color:var(--muted)"><input type="checkbox" id="momGapToggle" checked style="vertical-align:middle"> 叠加基准版（参照）</label>`:'')+
      (hasTC?`<label style="margin-left:10px;font-size:12px;cursor:pointer;color:var(--blue)"><input type="checkbox" id="momTCToggle" ${showTC?'checked':''} style="vertical-align:middle"> 叠加T日收盘(前视理想·蓝色点线)</label>`:'')+
      (hasSW?`<label style="margin-left:10px;font-size:12px;cursor:pointer;color:var(--green)"><input type="checkbox" id="momSWToggle" ${showSW?'checked':''} style="vertical-align:middle"> 叠加T收盘+信号换仓(前视理想·绿色点线)</label>`:'')+
      `<span class="custom-range" id="momCustom"><input type="date" id="momCS" value="${cFirst}" min="${cFirst}" max="${cLast}"><span style="color:var(--muted)">至</span><input type="date" id="momCE" value="${cLast}" min="${cFirst}" max="${cLast}"><button class="range-apply" id="momApply">应用</button><span id="momCustomMsg" style="color:var(--muted)"></span></span>`;
    const gt=document.getElementById('momGapToggle');
    if(gt)gt.onchange=()=>{showGap=gt.checked;renderCurve();};
    const tct=document.getElementById('momTCToggle');
    if(tct)tct.onchange=()=>{showTC=tct.checked;renderCurve();};
    const swt=document.getElementById('momSWToggle');
    if(swt)swt.onchange=()=>{showSW=swt.checked;renderCurve();};
    tabsEl.querySelectorAll('button[data-r]').forEach(b=>b.onclick=()=>{
      range=b.dataset.r;
      tabsEl.querySelectorAll('button[data-r]').forEach(x=>x.classList.toggle('on',x===b));
      const box=document.getElementById('momCustom');
      if(box)box.style.display=(range==='custom')?'flex':'none';
      renderCurve();
      if(typeof renderMomTrades==='function')renderMomTrades();  // 明细随区间联动过滤
    });
    const mApply=document.getElementById('momApply');
    if(mApply)mApply.onclick=()=>{
      const s=document.getElementById('momCS').value, e=document.getElementById('momCE').value;
      if(!s||!e){document.getElementById('momCustomMsg').textContent='请选择起止日期';return;}
      if(s>e){document.getElementById('momCustomMsg').textContent='起始不能晚于结束';return;}
      customStart=s;customEnd=e;
      document.getElementById('momCustomMsg').textContent=`区间 ${s} ~ ${e}`;
      renderCurve();
      if(typeof renderMomTrades==='function')renderMomTrades();  // 明细随自定义区间联动过滤
    };
    const _m=document.getElementById('momCurveMeta');
    if(_m)_m.textContent=`固定参数 · ${curve[0].d} 至 ${curve[curve.length-1].d} · ${curve.length} 个交易日`;
  }
  function sliceCurve(c,rk){
    if(rk==='all')return c;
    if(rk==='custom'){
      if(!customStart||!customEnd)return c;
      return c.filter(p=>p.d>=customStart&&p.d<=customEnd);
    }
    if(rk==='ytd'){const y=c[c.length-1].d.slice(0,4);const i=c.findIndex(p=>p.d>=y+'-01-01');return c.slice(i<0?0:i);}
    const r=RANGES.find(x=>x.k===rk);return c.slice(Math.max(0,c.length-(r?r.n:c.length)));
  }
  // 【2026-12-12】区间起止日：供交易明细按同一区间过滤，与净值曲线联动
  function rangeBounds(c,rk){
    const seg=sliceCurve(c,rk);
    return seg.length?{s:seg[0].d,e:seg[seg.length-1].d}:null;
  }
  // 无费用净值曲线：与 RPS 轮动同口径——起点=1，逐日账户收益累乘，空仓零收益，不含佣金/滑点。
  // 关键：必须用「真实账户逐日收益」(eq[i]/eq[i-1]-1)，它会完整保留换仓日的隔夜跳空——那是真实市场
  //   波动，不是费用。去费用方式：在成交当日，把该日实际佣金(fee)与滑点按权益比例加回。
  // 【2026-12-12】改为通用函数：基准线与高开1%版走同一套无费算法，保证两条曲线同口径可直接比较。
  //   之前高开虚线直接读 results_gap1 原始权益(含费)，导致基准线(无费458%)与高开线(含费449%)口径不一致、排序颠倒。
  function buildNoFeeCurve(rawCurve, trades){
    if(!rawCurve||!rawCurve.length)return [];
    // 汇总每个成交日的佣金(元)与成交笔数（t[1]=成交日, t[5]=结果, t[6]=detail 含 fee=）
    const feeByDay={}, nByDay={};
    (trades||[]).forEach(t=>{
      if((t[5]||'')!=='OK')return;
      const d=t[1]; if(!d)return;
      const m=(t[6]||'').match(/fee=([\d.]+)/);
      feeByDay[d]=(feeByDay[d]||0)+(m?parseFloat(m[1]):0);
      nByDay[d]=(nByDay[d]||0)+1;
    });
    const SLIP=0.0005; // 滑点 0.05%，买卖各计一次
    let eq=1;
    return rawCurve.map((p,i)=>{
      if(i>0){
        let r=p.eq/rawCurve[i-1].eq;          // 真实账户当日收益（含换仓跳空）
        const n=nByDay[p.d]||0;
        if(n){
          const fr=(feeByDay[p.d]||0)/rawCurve[i-1].eq + n*SLIP; // 当日费用率
          if(fr>0&&fr<0.2) r=r/(1-fr);        // 剔除佣金+滑点
        }
        eq*=r;
      }
      return {d:p.d,eq:eq,code:p.code,state:p.state};
    });
  }
  const noFeeCurve=buildNoFeeCurve(curve,M.trades);
  // 高开1%版无费曲线：M.gap1.curve 是 {日期: 权益} 字典，转成 [{d,eq}] 后用同一函数去费
  const gapNoFeeCurve=(()=>{
    const gm=M.gap1&&M.gap1.curve;
    if(!gm)return [];
    const arr=Object.keys(gm).sort().map(d=>({d:d,eq:gm[d]}));
    return buildNoFeeCurve(arr,(M.gap1&&M.gap1.trades)||[]);
  })();
  const gapNoFeeMap={};gapNoFeeCurve.forEach(p=>{gapNoFeeMap[p.d]=p.eq;});
  // T_close 参考档无费曲线（同算法，蓝色点线叠加；买入价=信号日T收盘，含前视不可实盘）
  const tcNoFeeCurve=(()=>{
    const tm=M.tclose&&M.tclose.curve;
    if(!tm||!Object.keys(tm).length)return [];
    const arr=Object.keys(tm).sort().map(d=>({d:d,eq:tm[d]}));
    return buildNoFeeCurve(arr,(M.tclose&&M.tclose.trades)||[]);
  })();
  const tcNoFeeMap={};tcNoFeeCurve.forEach(p=>{tcNoFeeMap[p.d]=p.eq;});
  // 信号换仓参考档无费曲线（同算法，绿色点线叠加；T收盘买+信号切换，含前视不可实盘）
  const swNoFeeCurve=(()=>{
    const sm=M.switch&&M.switch.curve;
    if(!sm||!Object.keys(sm).length)return [];
    const arr=Object.keys(sm).sort().map(d=>({d:d,eq:sm[d]}));
    return buildNoFeeCurve(arr,(M.switch&&M.switch.trades)||[]);
  })();
  const swNoFeeMap={};swNoFeeCurve.forEach(p=>{swNoFeeMap[p.d]=p.eq;});
  function renderCurve(){
    // 现役=高开+拦截版走主图(红实线)；基准版退为叠加参照(蓝虚线)。仅本函数内局部互换，
    //   交易明细仍按各自版本引用原始 noFeeCurve/gapNoFeeCurve，不受影响。
    const _main = gapNoFeeCurve.length ? gapNoFeeCurve : noFeeCurve;
    const _ref  = gapNoFeeCurve.length ? noFeeCurve : [];
    const _refMap={}; _ref.forEach(p=>{_refMap[p.d]=p.eq;});
    const el=document.getElementById('momCurve');
    if(!_main.length){el.innerHTML='<div class="note">净值数据未生成</div>';return;}
    const seg=sliceCurve(_main,range);
    if(!seg.length){el.innerHTML='<div class="note">该区间无数据</div>';return;}
    const base=seg[0].eq;
    const vals=seg.map(p=>p.eq/base);
    const W=1000,MAIN_H=190,PAD=30,RIGHT=200,H=MAIN_H+PAD;  // RIGHT加宽到200: 末端标签有192单位放全策略名+收益率; 绘图区W-PAD-RIGHT=770保持不变
    const X=i=>PAD+(i/(seg.length-1))*(W-PAD-RIGHT);
    // 指数对比（可选）
    const bSeries=benchSeries(seg.map(p=>p.d),benchSel2);
    // 高开1%版叠加（同日期对齐、各自起点归一化；两条线同为无费用口径，可直接比较）
    let gvals=[];
    if(showGap && _ref.length){
      const gbase=_refMap[seg[0].d];
      gvals=seg.map(p=>{const gv=_refMap[p.d];return (gv!=null&&gbase)?gv/gbase:null;});
    }
    const hasGap=gvals.filter(v=>v!=null).length>1;
    // 统一 Y 轴范围：策略 + 指数 + 高开版
    // T_close 参考档叠加（蓝色点线，同日期对齐、各自起点归一）
    let tcvals=[];
    if(showTC&&tcNoFeeCurve.length){
      const tbase=tcNoFeeMap[seg[0].d];
      tcvals=seg.map(p=>(tcNoFeeMap[p.d]!=null&&tbase)?tcNoFeeMap[p.d]/tbase:null);
    }
    const hasTCvals=tcvals.filter(v=>v!=null).length>1;
    // 信号换仓参考档叠加（绿色点线，同日期对齐、各自起点归一）
    let swvals=[];
    if(showSW&&swNoFeeCurve.length){
      const sbase=swNoFeeMap[seg[0].d];
      swvals=seg.map(p=>(swNoFeeMap[p.d]!=null&&sbase)?swNoFeeMap[p.d]/sbase:null);
    }
    const hasSWvals=swvals.filter(v=>v!=null).length>1;
    const all=vals.slice();
    if(hasTCvals)all.push(...tcvals.filter(v=>v!=null));
    if(hasSWvals)all.push(...swvals.filter(v=>v!=null));
    bSeries.forEach(b=>all.push(...b.vals));
    if(hasGap)all.push(...gvals.filter(v=>v!=null));
    const lo=Math.min(...all),hi=Math.max(...all),rng=hi-lo||1;
    const Y=v=>MAIN_H-PAD-((v-lo)/rng)*(MAIN_H-2*PAD);
    const pts=vals.map((v,i)=>`${X(i)},${Y(v)}`).join(' ');
    const benchPts=bSeries.map(b=>b.vals.map((v,i)=>`${X(i)},${Y(v)}`).join(' '));
    const gpts=hasEwGap()?gvals.map((v,i)=>v!=null?`${X(i)},${Y(v)}`:'').filter(Boolean).join(' '):'';
    function hasEwGap(){return gvals.filter(v=>v!=null).length>1;}
    // 末端标注：策略/指数/高开版，带避让
    const endVals=[{v:vals[vals.length-1],c:'var(--red)',t:'高开+拦截(现役)'}];
    bSeries.forEach(b=>endVals.push({v:b.vals[b.vals.length-1],c:b.color,t:b.name}));
    if(hasEwGap())endVals.push({v:gvals.filter(v=>v!=null).pop(),c:'var(--blue)',t:'基准(参照)'});
    if(hasTCvals)endVals.push({v:tcvals.filter(v=>v!=null).pop(),c:'var(--blue)',t:'T日收盘(前视理想)'});
    if(hasSWvals)endVals.push({v:swvals.filter(v=>v!=null).pop(),c:'var(--green)',t:'信号换仓(前视理想)'});
    let prevY=-99;
    const endLabels=endVals.slice().sort((a,b)=>Y(a.v)-Y(b.v)).map(o=>{
      let y=Y(o.v);if(y-prevY<13)y=prevY+13;prevY=y;
      y=Math.max(30+4,Math.min(MAIN_H-30,y));
      const pct=(o.v-1)*100;
      return `<text x="${W-RIGHT+8}" y="${y+3}" font-size="10" fill="${o.c}">${o.t} ${pct>0?'+':''}${fmt2(pct)}%</text>`;
    }).join('');
    const endDots=endVals.map(o=>`<circle cx="${X(seg.length-1)}" cy="${Y(o.v)}" r="2.5" fill="${o.c}"/>`).join('');
    const y1=Y(1);
    // 区间统计（与RPS轮动口径一致：区间/区间收益/最大回撤/轮次/胜率/平均持仓）
    const cum=(vals[vals.length-1]-1)*100;
    let pk=1,mdd=0;for(const v of vals){pk=Math.max(pk,v);mdd=Math.min(mdd,v/pk-1);}
    const gapStat=hasEwGap()?`<span>基准版(参照) <b style="color:var(--blue)">${((gvals.filter(v=>v!=null).pop()-1)*100)>0?'+':''}${fmt2((gvals.filter(v=>v!=null).pop()-1)*100)}%</b> <span style="color:var(--muted)">(虚线)</span></span>`:'';
    const tcStat=hasTCvals?`<span>T日收盘(前视理想·参考) <b style="color:var(--blue)">${((tcvals.filter(v=>v!=null).pop()-1)*100)>0?'+':''}${fmt2((tcvals.filter(v=>v!=null).pop()-1)*100)}%</b> <span style="color:var(--muted)">(点线·不可实盘)</span></span>`:'';
    const swStat=hasSWvals?`<span>T收盘+信号换仓(前视理想·参考) <b style="color:var(--green)">${((swvals.filter(v=>v!=null).pop()-1)*100)>0?'+':''}${fmt2((swvals.filter(v=>v!=null).pop()-1)*100)}%</b> <span style="color:var(--muted)">(点线·不可实盘)</span></span>`:'';
    const svg=`<svg class="curve" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
      <line x1="${PAD}" y1="${MAIN_H-PAD}" x2="${X(seg.length-1)}" y2="${MAIN_H-PAD}" stroke="var(--line)"/>
      <line x1="${PAD}" y1="${y1}" x2="${X(seg.length-1)}" y2="${y1}" stroke="var(--muted)" stroke-dasharray="3 3" opacity="0.5"/>
      ${benchPts.map((p,i)=>`<polyline points="${p}" fill="none" stroke="${bSeries[i].color}" stroke-width="1.6" stroke-dasharray="5 4" opacity="0.85"/>`).join('')}
      ${gpts?`<polyline points="${gpts}" fill="none" stroke="var(--blue)" stroke-width="2" stroke-dasharray="5 3"/>`:''}
      ${hasTCvals?`<polyline points="${tcvals.map((v,i)=>v!=null?`${X(i)},${Y(v)}`:'').filter(Boolean).join(' ')}" fill="none" stroke="var(--blue)" stroke-width="1.8" stroke-dasharray="2 3"/>`:''}
      ${hasSWvals?`<polyline points="${swvals.map((v,i)=>v!=null?`${X(i)},${Y(v)}`:'').filter(Boolean).join(' ')}" fill="none" stroke="var(--green)" stroke-width="1.8" stroke-dasharray="5 3"/>`:''}
      <polyline points="${pts}" fill="none" stroke="var(--red)" stroke-width="2"/>
      ${endDots}${endLabels}
    </svg>`;
    // 区间内已完成轮次统计：SELL记录带 hold/ret
    const sD=seg[0].d,eD=seg[seg.length-1].d,pick2=(s,k)=>{const m=(s||'').match(new RegExp(k+'=([^ ]+)'));return m?m[1]:'';};
    const mainTrades=_main===gapNoFeeCurve?((M.gap1&&M.gap1.trades)||[]):(M.trades||[]);  // 与主图同版本(现役高开版)
    const closed=mainTrades.filter(t=>t[5]==='OK'&&t[2].includes('SELL')&&t[1]>=sD&&t[1]<=eD)
      .map(t=>({ret:parseFloat(pick2(t[6],'ret')),hold:parseFloat(pick2(t[6],'hold'))}))
      .filter(x=>!isNaN(x.ret));
    const wins=closed.filter(x=>x.ret>0).length;
    const winRate=closed.length?wins/closed.length*100:0;
    const avgDays=closed.length?closed.reduce((a,x)=>a+(x.hold||0),0)/closed.length:0;
    const benchBlock=bSeries.length?
      `<div style="background:#f8fafc;border:1px solid var(--line);border-radius:8px;padding:9px 12px;margin:10px 0;font-size:12px">
        <b>指数对比（彩色虚线，起点归一）</b> · ${bSeries.map(b=>{
          const r=(b.vals[b.vals.length-1]-1)*100;
          return `<span style="color:${b.color}">${b.name} <b>${r>0?'+':''}${fmt2(r)}%</b></span> · <span>策略超额 <b class="${cls(cum-r)}">${cum-r>0?'+':''}${fmt2(cum-r)}</b></span>`;
        }).join('　')}
      </div>`:'';
    const stat=`<div class="statline"><span>区间 <b>${sD} ~ ${eD}</b></span><span>区间收益 <b class="${cls(cum)}">${cum>0?'+':''}${fmt2(cum)}%</b></span><span>最大回撤 <b class="down">${fmt2(mdd*100)}%</b></span><span>轮次 <b>${closed.length}</b></span><span>胜率 <b>${fmt(winRate)}%</b></span><span>平均持仓 <b>${fmt(avgDays)}天</b></span>${gapStat}${tcStat}${swStat}</div>`;
    el.innerHTML=svg+stat+benchBlock;
  }
  buildBenchSelector('momBench',benchSel2,renderCurve);
  renderCurve();

  // ---- 交易明细：BUY/SELL 配对成轮次卡片（基准版 / 高开1%版切换，与 RPS 轮动明细同格式）----
  const pick=(s,k)=>{const m=(s||'').match(new RegExp(k+'=([^ ]+)'));return m?m[1]:'';};
  const gapAvail=!!(M.gap1&&M.gap1.trades&&M.gap1.trades.length);
  const tcAvail=!!(M.tclose&&M.tclose.trades&&M.tclose.trades.length);
  const swAvail=!!(M.switch&&M.switch.trades&&M.switch.trades.length);
  let momTradeMode=gapAvail?'gap':'base';   // 现役默认高开版；无高开数据时回退基准
  const buildRounds=(trades)=>{
    const okN=trades.filter(t=>t[5]==='OK').length;
    const asc=trades.slice().reverse(); // 最新在前 → 转正序按 BUY/SELL 配对
    const rounds=[], open={};
    // 【2026-12-12 无费口径统一】成交价按滑点反推无费原价：买入 px/(1+SLIP)、卖出 px/(1−SLIP)。
    // 与净值曲线/浮盈/区间收益的无费口径一致；滑点0.05%买卖各计一次，佣金不在成交价内。
    const DSLIP=0.0005;
    const rawBuyPx=v=>{const n=parseFloat(v);return isNaN(n)?v:(n/(1+DSLIP)).toFixed(4);};
    const rawSellPx=v=>{const n=parseFloat(v);return isNaN(n)?v:(n/(1-DSLIP)).toFixed(4);};
    for(const t of asc){
      if(t[5]!=='OK') continue;
      const det=t[6]||'', px=pick(det,'px'), score=pick(det,'score'), why=pick(det,'why');
      if(t[2]==='BUY_STOCK'){
        if(open[t[3]]) rounds.push({...open[t[3]], selling:false});
        // 买入: t[0]=信号日(T日收盘确认) t[1]=成交日(T+1开盘); 卖出: t[1]=成交日(触发当日收盘, 与t[0]同日)
        open[t[3]]={name:t[4],code:t[3],sig:t[0],buy:t[1],buyPx:rawBuyPx(px),score:score,why:why,selling:false};
      }else if(t[2]==='SELL_STOCK'){
        const o=open[t[3]];
        if(o){rounds.push({...o,sell:t[1],sellPx:rawSellPx(px),reason:why,hold:pick(det,'hold').replace('d',''),ret:pick(det,'ret'),selling:true});delete open[t[3]];}
      }
    }
    for(const c in open) rounds.push({...open[c],selling:false}); // 未平仓（当前持有）
    rounds.reverse(); // 最新轮次在前
    return {rounds,okN};
  };
  const momSigBar=(r)=>{
    if(!r.why) return '';
    return `<div class="sigbar"><span class="sigtag">买入信号 ${r.sig||r.buy}<span style="font-weight:400;opacity:.75">（收盘确认）</span></span><span>评分 <b style="color:var(--ink)">${r.score||'—'}</b></span><span>${r.why}</span></div>`;
  };
  const renderMomTrades=()=>{
    const isGap=momTradeMode==='gap'&&gapAvail;
    const isTC=momTradeMode==='tc'&&tcAvail;
    const isSW=momTradeMode==='sw'&&swAvail;
    const allTrades=isSW?M.switch.trades:(isTC?M.tclose.trades:(isGap?M.gap1.trades:(M.trades||[])));
    // 【2026-12-12 v2】先用全量成交配对成轮次（绝不拆散买入/卖出），再按"卖出日落在区间内"筛选轮次。
    //   旧版按成交日 t[1] 过滤会拆散跨区间轮次：区间前买入、区间内卖出的那笔（如588170 +47.86%）整轮丢失，
    //   导致明细与曲线收益对不上。新版保留跨区间轮次，并额外标注"区间内收益"。
    const bounds=rangeBounds(curve,range);
    const {rounds:allRounds,okN}=buildRounds(allTrades);
    let rounds=allRounds, rangeNote='';
    // 无费曲线按日期取权益（区间内收益/浮盈用它算，与净值曲线同口径）
    const nf=isSW?swNoFeeCurve:(isTC?tcNoFeeCurve:(isGap?gapNoFeeCurve:noFeeCurve));
    const eqAt=d=>{let v=null;for(const p of nf){if(p.d<=d)v=p.eq;else break;}return v;};
    if(bounds){
      // 区间末持仓口径（与 RPS 轮动一致）：买入<=区间末 且（卖出在区间末之后 或 全量仍未平仓）→ 区间末仍持有。
      //   关键：不能用全量 !r.selling 判定——"区间末持有、之后才卖出"的轮次(如 515650 11-05买/12-01卖，
      //   在 6-30~11-26 区间末正持有)在全量里是已完成轮次，用旧口径会被漏掉。
      const heldAtEnd=r=>(!r.sell||r.sell>bounds.e)&&r.buy<=bounds.e;
      rounds=allRounds.filter(r=>(r.sell&&r.sell>=bounds.s&&r.sell<=bounds.e)||heldAtEnd(r));
      rangeNote=` · <b>区间 ${bounds.s} ~ ${bounds.e}</b>（${rounds.length}/${allRounds.length} 轮有成交）`;
      rounds.forEach(r=>{
        r.viewHolding=heldAtEnd(r); // 区间视图的持有标记（区分于全量 r.selling）
        if(!r.viewHolding&&r.buy<bounds.s&&r.sell){
          // 区间内完成但跨区间买入：标注区间内收益 = 区间起点权益→卖出日权益
          const e0=eqAt(bounds.s),e1=eqAt(r.sell);
          r.rangeRet=(e0&&e1)?((e1/e0-1)*100):null;
        }
        if(r.viewHolding){ // 【2026-12-13 修复】区间末持有：浮盈/现价用真实个券收盘价，不用账户权益反推。
          const pxAt=(code,d)=>{const P=D.pxMap;if(!P||!P.c||!P.d)return null;const col=P.c[code];if(!col)return null;const i=P.d.indexOf(d);return i<0?null:col[i];};
          const endPx=pxAt(r.code,bounds.e);
          const e0=eqAt(r.buy>=bounds.s?r.buy:bounds.s),e1=eqAt(bounds.e);
          r.floatPnl=(r.buyPx&&endPx)?((endPx/r.buyPx-1)*100)
            :((e0&&e1)?((e1/e0-1)*100):null);
          // 持有交易日数 = 买入成交日之后到区间末的曲线点数
          r.holdDays=nf.filter(p=>p.d>r.buy&&p.d<=bounds.e).length;
          // 现价 = 区间末真实收盘价（缺价才回退买入价×(1+浮盈)）
          r.lastPx=endPx||(r.buyPx&&r.floatPnl!=null?(parseFloat(r.buyPx)*(1+r.floatPnl/100)).toFixed(4):null);
        }
      });
    }else{
      // 全部区间：区间末=曲线末，用全量未平仓口径
      rounds.forEach(r=>{r.viewHolding=!r.selling;});
    }

    const verBadge=isSW
      ? `<span class="tag" style="font-size:10px;padding:2px 7px;background:var(--green);color:#fff">T收盘+信号换仓(前视理想)</span>`
      : isTC
      ? `<span class="tag" style="font-size:10px;padding:2px 7px;background:var(--blue);color:#fff">T日收盘(前视理想)</span>`
      : isGap
      ? `<span class="tag" style="font-size:10px;padding:2px 7px;background:var(--gold);color:#fff">高开+拦截版</span>`
      : `<span class="tag" style="font-size:10px;padding:2px 7px">基准版</span>`;
    const cards=rounds.slice(0,24).map(r=>{
      // 持有中：RPS 式「当前持有 · 名称 代码 + 浮盈%」；已完成：整轮收益% + 跨区间时附注区间内收益
      // 【2026-12-12 无费口径统一】已完成轮次收益率用无费原价直接算：卖原价÷买原价−1。
      //   买/卖价已在上游反推为无滑点原价(buyPx/sellPx)，此处与价格展示自洽；
      //   不用 eqAt(账户权益曲线)——那是账户级综合收益、起点是买入日收盘非买入价，会严重失真。
      if(!r.viewHolding && r.buyPx && r.sellPx){
        const bp=parseFloat(r.buyPx),sp=parseFloat(r.sellPx);
        if(!isNaN(bp)&&!isNaN(sp)&&bp>0) r.nofeeRet=(sp/bp-1)*100;
      }
      const holding=!!r.viewHolding;
      const pnlVal=holding?r.floatPnl:(r.nofeeRet!=null?r.nofeeRet:(r.ret!=null?parseFloat(r.ret):null));
      const ret=holding
        ? `<span class="${cls(pnlVal||0)}" style="font-size:14px;font-weight:800">浮盈 ${pnlVal!=null&&pnlVal>0?'+':''}${pnlVal!=null?fmt(pnlVal):'—'}%</span>`
        : (pnlVal!=null?`<span class="${cls(pnlVal||0)}" style="font-size:14px;font-weight:800">${pnlVal>0?'+':''}${fmt(pnlVal)}%</span>`:'');
      const title=holding
        ? `<b>${verBadge} 当前持有 · ${r.name} <span class="code">${r.code}</span></b>`
        : `<b>${verBadge} ${r.name} <span class="code">${r.code}</span></b>`;
      const rangeTag=(!holding&&r.rangeRet!=null)
        ? `<span style="font-size:10px;color:var(--muted);margin-left:6px">区间内 <b class="${cls(r.rangeRet)}">${r.rangeRet>0?'+':''}${fmt(r.rangeRet)}%</b>（整轮跨区间）</span>`:'';
      const pxrow=holding
        ? `<div class="pxrow">
            <span class="px">买入 <b>${r.buy}</b> @ <b>${r.buyPx||'—'}</b>${(isTC||isSW)?'<span style="font-size:10px;color:var(--blue)"> 信号日T收盘原价·前视</span>':'<span style="font-size:10px;color:var(--muted)"> T+1开盘原价</span>'}</span>
            <span class="px">现价 <b>${r.lastPx||'—'}</b></span>
            <span class="px">持有 <b>${r.holdDays!=null?r.holdDays:'—'}</b> 个交易日</span>
          </div>`
        : `<div class="pxrow">
            <span class="px">买入 <b>${r.buy}</b> @ <b>${r.buyPx||'—'}</b>${(isTC||isSW)?'<span style="font-size:10px;color:var(--blue)"> 信号日T收盘原价·前视</span>':'<span style="font-size:10px;color:var(--muted)"> T+1开盘原价</span>'}</span>
            <span class="px">卖出 <b>${r.sell||'—'}</b> @ <b>${r.sellPx||'—'}</b><span style="font-size:10px;color:var(--muted)"> 当日收盘原价</span></span>
            <span class="px">持有 <b>${r.hold||'—'}</b> 天</span>
            <span class="px">卖出原因 <b style="color:${String(r.reason).includes('止损')?'var(--green)':'var(--blue)'}">${r.reason||'—'}</b></span>
          </div>`;
      return `<div class="trade-card${holding?' hold':''}" style="margin-bottom:9px">
        <div class="hd">${title}${ret}${rangeTag}</div>
        ${pxrow}${momSigBar(r)}</div>`;
    }).join('');
    // 高开版额外列规避清单，与基准版明确区分
    let skipBlock='';
    if(isGap){
      let sk=M.gap1.skipped_detail||[];
      if(bounds)sk=sk.filter(g=>g.exec_date>=bounds.s&&g.exec_date<=bounds.e);  // 规避清单同步按区间过滤
      const nameMap={};(M.gap1.trades||[]).forEach(t=>{if(t[3])nameMap[t[3]]=t[4];});
      skipBlock=sk.length?`<details class="safe-detail" style="margin:10px 0"><summary>高开&gt;1% 规避清单：区间内 <b>${sk.length}</b> 次（点击展开）</summary>
        <div style="color:var(--muted);font-size:11px;margin:6px 0 3px">当日拟买入标的开盘高开超过阈值 → 放弃该信号、继续持币；下一交易日按新信号另行建仓。</div>
        <div style="display:flex;flex-wrap:wrap;gap:4px 10px;font-size:11px">${sk.slice().reverse().map(g=>`<span>${g.exec_date} ${nameMap[g.code]||g.code} 高开<b class="up">+${g.gap}%</b></span>`).join('')}</div></details>`:'';
      // 前10日涨幅>15%拦截清单（与高开过滤叠加，2026-12-12落地）
      let r10=M.gap1.run10_blocked||[];
      if(bounds)r10=r10.filter(g=>g.date>=bounds.s&&g.date<=bounds.e);
      skipBlock+=r10.length?`<details class="safe-detail" style="margin:10px 0"><summary>前10日涨幅&gt;15% 拦截清单：区间内 <b>${r10.length}</b> 次（点击展开）</summary>
        <div style="color:var(--muted);font-size:11px;margin:6px 0 3px">T日收盘选中的候选若前10日涨幅已超15%（追高风险）→ 整条买入信号作废、当日不买、继续持币；下一交易日重新找新信号（A节奏不变、不顺延下一名）。长历史验证：前10日涨幅是双策略唯一显著的负向因子。</div>
        <div style="display:flex;flex-wrap:wrap;gap:4px 10px;font-size:11px">${r10.slice().reverse().map(g=>`<span>${g.date} ${nameMap[g.code]||g.code} 前10涨幅<b class="up">+${g.run10}%</b></span>`).join('')}</div></details>`:'';
    }
    document.getElementById('momTrades').innerHTML=(cards||'<div class="note">暂无成交轮次</div>')+
      skipBlock+(rounds.length>24?`<div class="note">共 ${rounds.length} 轮，仅展示最近 24 轮</div>`:'');
    const verTxt=isSW?'基准+T日收盘+信号换仓（前视理想·参考备用，含前视不可实盘：每日收盘算买入候选，候选≠持仓即同日收盘卖出+同价换入；原平仓条件（趋势1-5+三段式风控）优先保留，买入价=信号日T收盘、买入日期也记T，无新信号且未触发平仓则继续持有）':isTC?'基准+T日收盘（前视理想·参考备用，含前视不可实盘：同日换仓——卖出当日收盘成交后同日生成买单、买入价=卖出当日T收盘、买入日期也记T，与RPS T日收盘档节奏一致）':isGap?'高开1% + 前10日涨幅>15%拦截版（双重防追高：买入日开盘高开>1%放弃；或T日选中候选前10涨幅>15%信号作废）':'基准版（不设高开过滤、不设涨幅拦截）';
    document.getElementById('momTradesNote').innerHTML=`当前显示：<b>${verTxt}</b>${rangeNote} · 共 ${rounds.length} 轮（买入→卖出配对，最新在前），其中已完成 ${rounds.filter(r=>!r.viewHolding).length} 轮、区间末持有 ${rounds.filter(r=>r.viewHolding).length} 轮。`+
      (isSW?`明细口径：<b>买入信号</b>=每日收盘确认（评分≥75且5项绝对动量全过、按评分降序取首个合格标的），<b>买入成交</b>=信号日T收盘价（同日换仓：卖出当日收盘成交后同日即买、买卖同价不空仓；含前视不可实盘，信号日=成交日=同一天）；<b>卖出成交</b>=当日收盘价（原平仓条件（趋势1-5+三段式风控）优先 <b>或</b> 当日买入候选≠持仓触发信号切换，与信号日同一天）；<b>卖出原因</b>=平仓条件之一 或「信号切换→新标的」。`:isTC?`明细口径：<b>买入信号</b>=当日收盘确认（评分≥75且5项绝对动量全过、按评分降序取首个合格标的），<b>买入成交</b>=信号日T收盘价（同日换仓：卖出当日收盘成交后同日即买、买卖同价不空仓；含前视不可实盘，信号日=成交日=同一天）；<b>卖出成交</b>=平仓条件触发当日收盘价（与信号日同一天）；<b>卖出原因</b>=平仓条件之一（趋势1-3连续2日 / 相对4-5连续2日 / 固定止损−8% / 守本6% / 锁利4%）。`:`明细口径：<b>买入信号</b>=T日收盘确认（评分≥75且5项绝对动量全过、按评分降序取首个合格标的），<b>买入成交</b>=T+1开盘（信号日与成交日为相邻两个交易日，不要混为一天）；<b>卖出成交</b>=平仓条件触发当日收盘价（与信号日同一天，非T+1；2026-12-12起与RPS轮动一致）；<b>卖出原因</b>=平仓条件之一（趋势1-3连续2日 / 相对4-5连续2日 / 固定止损−8% / 守本6% / 锁利4%）。`)+
      `<b>收益</b>=无费口径整轮收益（无滑点卖原价÷无滑点买原价−1，已剔除滑点，与页面展示的买入/卖出价自洽；如513290显示+1.27%）；<b>买入/卖出价</b>=无滑点原价（如收盘1.996而非含滑点1.9950）。区间明细按<b>卖出日</b>筛选（跨区间买入的轮次也会列出并标注"区间内收益"=区间起点权益→卖出日权益，与曲线同口径）；<b>持有中</b>浮盈/现价=区间末真实个券收盘价算（非账户权益口径）。全部成交 ${allTrades.length} 条（成功 ${okN} 条），失败因停牌/涨跌停/缺价保留持仓，下一交易日继续处理。`+
      (isSW?`<br><b style="color:var(--green)">参考档说明</b>：本档在 T 日收盘档基础上<b>再加信号换仓</b>——每个交易日收盘算当日买入候选，候选≠持仓即当日收盘卖出、同价换入（买入价=信号日 T 收盘、买入日期记为 T）；原 7 条平仓条件优先保留，无新信号且未触发平仓则继续持有（假设约14:55出信号即按收盘成交，<b>含前视、仅理论上限参考、不可实盘</b>，与 RPS「基准+T日收盘+信号换仓」档节奏一致）；现役口径仍为 T+1 开盘买。`:isTC?`<br><b style="color:var(--blue)">参考档说明</b>：本档<b>同日换仓</b>——卖出当日收盘价成交后立即用当日信号生成买单、买入价=卖出当日 T 收盘价、买入日期也记为 T（假设约14:55出信号即按收盘成交，<b>含前视、仅理论上限参考、不可实盘</b>，与 RPS「基准+T日收盘」档节奏一致）；卖出/平仓规则与基准版完全相同，现役口径仍为 T+1 开盘买。`:'');
  };
  const mtTabs=document.getElementById('momTradeTabs');
  // 交易明细版本切换：基准版 + 高开+拦截版（2026-12-13 用户要求加回基准版对照）+ 两个前视参考档
  if(gapAvail||tcAvail||swAvail){
    mtTabs.style.display='';
    mtTabs.innerHTML=`<button data-mm="base" class="${momTradeMode==='base'?'on':''}">基准版</button>`+
      `<button data-mm="gap" class="${momTradeMode==='gap'?'on':''}">高开+拦截版（现役）</button>`+
      (tcAvail?`<button data-mm="tc" class="${momTradeMode==='tc'?'on':''}">基准+T日收盘（前视理想）</button>`:'')+
      (swAvail?`<button data-mm="sw" class="${momTradeMode==='sw'?'on':''}">基准+T日收盘+信号换仓（前视理想）</button>`:'');
    Array.from(mtTabs.querySelectorAll('button')).forEach(b=>{
      b.onclick=()=>{ momTradeMode=b.dataset.mm;
        Array.from(mtTabs.querySelectorAll('button')).forEach(x=>x.classList.toggle('on',x===b));
        renderMomTrades(); };
    });
  }else{
    mtTabs.style.display='none';
  }
  renderMomTrades();

  // ---- 每日排名 Top10 ----
  const rank=M.ranking||{}, dates=Object.keys(rank).sort().reverse();
  const elDates=document.getElementById('momRankDates'), tbl=document.getElementById('momRankTable');
  if(!dates.length){elDates.innerHTML='';tbl.innerHTML='<tr><td>暂无排名数据</td></tr>';return;}
  let cur=0;
  const renderRank=()=>{
    Array.from(elDates.children).forEach((b,i)=>b.classList.toggle('on',i===cur));
    const d=dates[cur], rows0=rank[d]||[];
    // 按评分倒序(同分沿用当日名次), 10日涨幅可能为null
    const rows=rows0.slice().sort((a,b)=>b[3]-a[3]||a[0]-b[0]);
    const pctCell=(v)=>v==null?'—':`<span class="${v>0?'up':v<0?'down':''}">${v>0?'+':''}${v.toFixed(2)}</span>`;
    tbl.innerHTML='<thead><tr><th title="当日横截面名次">#</th><th>代码</th><th>名称</th><th>主题</th><th title="五指标百分位加权得分0-100，开仓门槛≥75">评分 ⓘ</th><th title="当前收盘价÷10交易日前收盘价−1，与20日涨幅同口径">10日涨幅% ⓘ</th><th title="M1：当前收盘价÷20日前收盘价−1">20日涨幅% ⓘ</th><th title="5项趋势条件是否全部通过（详见绩效区指标释义）">绝对动量 ⓘ</th></tr></thead><tbody>'+
      rows.map(r=>`<tr><td>${r[0]}</td><td class="code">${r[1]}</td><td>${r[2]}</td><td>${r[6]||'—'}</td><td class="up">${r[3]}</td><td>${pctCell(r[7])}</td><td class="${r[4]>0?'up':'down'}">${r[4]}</td><td>${r[5]?'<span class="tag ok">通过</span>':'<span class="tag">未过</span>'}</td></tr>`).join('')+'</tbody>';
    document.getElementById('momRankNote').textContent=`${d} · 五指标横截面评分 Top10（按评分倒序；共 ${dates.length} 个交易日，可点上方日期切换）`;
  };
  dates.slice(0,30).forEach((d,i)=>{const b=document.createElement('button');b.textContent=d.slice(5);b.title=d;b.onclick=()=>{cur=i;renderRank();};elDates.appendChild(b);});
  renderRank();
})();

(function(){
  const LAUNCH=new Date('2026-12-10T23:35:23+08:00').getTime(); // 仓库创建+首次提交（北京时间）
  const days=Math.max(1,Math.floor((Date.now()-LAUNCH)/86400000)+1);
  document.getElementById('footer').innerHTML=`数据源 腾讯行情前复权日K + 新浪长历史<br>RPS 看的是相对强弱而非绝对涨幅 · 动量看的是多指标趋势评分与绝对动量共振，而非单纯追涨<br><span title="自 2026-12-10 23:35（北京时间）仓库创建并首次部署起算，按自然日向上取整，每日自动递增">已上线 <b style="color:var(--ink)">${days}</b> 天 · 始于 2026-12-10</span>`;
})();
</script></body></html>'''

if __name__ == '__main__':
    main()
