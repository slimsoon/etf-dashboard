#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ETF RPS 趋势轮动看板 v1.0
数据源: 腾讯行情公开接口 (前复权日K, 300日) — 无需 token, 可独立运行
用法: python build_rps.py
输出: etf_rps_dashboard.html (单文件, 数据内嵌, 离线可看)
"""
import json, os, sys, time, urllib.request, urllib.error
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
CODES_JSON = os.path.join(DATA, 'codes.json')
KLINE_CACHE = os.path.join(DATA, 'kline_cache.json')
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

def load_klines(codes, force=False):
    cache = {}
    if os.path.exists(KLINE_CACHE) and not force:
        try:
            cache = json.load(open(KLINE_CACHE, encoding='utf-8'))
        except Exception:
            cache = {}
    today = datetime.now().strftime('%Y-%m-%d')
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
    return cache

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

def load_history():
    if os.path.exists(HISTORY_JSON):
        try: return json.load(open(HISTORY_JSON, encoding='utf-8'))
        except Exception: pass
    return []

def build_snapshots(history, rps, date):
    """历史快照: 优先用 rps_history.json 的400日截面回填(统一口径),
    再叠加当日看板截面, 供 streak / 排名变动跨日回溯。"""
    valid = sorted(rps.items(), key=lambda kv: kv[1].get(20, 0), reverse=True)
    cur_snap = {c: {'r20': v.get(20, 0), 'rank': i + 1}
                for i, (c, v) in enumerate(valid)}

    # 从 rps_history.json 回填历史(与回测同源, 400交易日)
    rebuilt = []
    if os.path.exists(RPS_HIST_JSON):
        try:
            daily = json.load(open(RPS_HIST_JSON, encoding='utf-8'))
            for day in daily:
                d = day.get('date')
                if not d or d >= date:   # 当日及以后用看板截面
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
    """强度榜趋势分 = 八周期RPS之和 + 连续强势/前10天数加分（与回测选股口径不同）"""
    base = sum(rpsv.get(p, 0) for p in PERIODS)
    return round(base + streak * 6 + top10 * 4, 1)

def phase_signal(streak, rank, r20, rank_move):
    if r20 < 20:
        return '下跌趋势', f'RPS20={r20}', '回避', f'RPS20={r20}，强势天数={streak}天'
    if streak >= 4:
        return '启动期', f'连续强势：{streak} 天', '建仓', '连续强势超过3天，进入启动观察'
    if streak >= 1 and rank <= 20:
        if rank_move and rank_move < 0:
            return '分歧期', '排名下降但仍在前 20', '观察', '排名回落，强度待确认'
        return '观察期', f'连续强势：{streak} 天', '观察', '强度尚可，但连续性不足'
    if rank <= 20:
        return '观察期', '首次进入前 20', '观察', '强度初现，等待确认'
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
    date = Counter(_lasts).most_common(1)[0][0] if _lasts else datetime.now().strftime('%Y-%m-%d')
    history = load_history()
    history = build_snapshots(history, rps, date)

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
        phase, pnote, sig, snote = phase_signal(streak, rank, r20, move)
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

    # 短线共振候选
    resonance = [r for r in rows if r['rps'].get(3,0)>=90 and r['rps'].get(5,0)>=85 and r['rps'].get(10,0)>=80]
    short_themes = []
    for r in sorted(resonance, key=lambda x: x['rps'][3], reverse=True):
        if r['theme'] not in short_themes: short_themes.append(r['theme'])
    short_themes = short_themes[:3]

    # 潜伏观察 / 确认介入
    watch = [r for r in rows if r['rps'].get(5,0)>=85 and r['rps'].get(10,0)>=70 and r['rps'].get(20,0)<60]
    confirm = resonance
    watch.sort(key=lambda r: r['trendScore'], reverse=True)
    confirm.sort(key=lambda r: r['trendScore'], reverse=True)

    # 主题地图
    tmap = []
    for t, cnt in Counter(r['theme'] for r in rows[:40]).most_common(10):
        avg = round(sum(r['rps'].get(20,0) for r in rows[:40] if r['theme']==t)/cnt, 1)
        tmap.append({'theme': t, 'count': cnt, 'avgRps20': avg, 'width': round(cnt/40*100)})

    # 主线变化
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
        for t in mainlines:
            if t not in prev_main: weekly.append('↑' + t)
        for t in prev_main:
            if t not in mainlines: weekly.append('↓' + t)

    # 数据时间戳: 抓取时刻 + 是否盘中动态K线(未收盘)。date 为全池K线最新交易日众数。
    now = datetime.now()
    fetched_at = now.strftime('%Y-%m-%d %H:%M:%S')
    _is_trade_time = (now.weekday() < 5 and
                      (now.hour * 60 + now.minute) >= 9 * 60 + 30 and
                      (now.hour * 60 + now.minute) < 15 * 60)
    is_live = bool(date == now.strftime('%Y-%m-%d') and _is_trade_time)
    payload = {
        'today': date, 'date': date,
        'dataStamp': {
            'fetchedAt': fetched_at,
            'dataDate': date,
            'isLive': is_live,
            'note': ('盘中动态数据（未收盘，收盘后会变化）' if is_live else
                     ('当日收盘数据' if date == now.strftime('%Y-%m-%d') else '历史交易日数据')),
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
            'mainlines': mainlines, 'action': action, 'position': pos, 'risk': risk,
            'topName': rows[0]['name'] if rows else '', 'topStreak': rows[0]['streak'] if rows else 0,
            'shortTermMainlines': short_themes,
            'weeklyChanges': weekly,
            'mainlineRule': '中期主线按 RPS20 前 12 的主题聚合',
            'shortTermRule': '短线异动主线按 RPS3/5/10 共振候选中 RPS3 领先的不同主题取前三',
        },
        'earlyAlerts': {
            'watch': watch[:6], 'confirm': confirm[:8],
            'watchRule': '潜伏观察：RPS5≥85 且 RPS10≥70，但 RPS20<60',
            'confirmRule': '确认介入：RPS3≥90、RPS5≥85、RPS10≥80，短线多周期共振',
        },
        'leaders': rows[:8], 'rankings': rows, 'marketMap': tmap,
        'history': [{'date': h['date'], 'title': h['date']+' ETF RPS 日报'} for h in reversed(history)],
        'poolSize': len(codes),
    }
    # 注入回测/归档数据
    replay_path = os.path.join(DATA, 'replay_cache.json')
    rps_hist_path = os.path.join(DATA, 'rps_history.json')
    if os.path.exists(replay_path):
        try: payload['replay'] = json.load(open(replay_path, encoding='utf-8'))
        except Exception: payload['replay'] = None
    else:
        payload['replay'] = None
    replay_gap_path = os.path.join(DATA, 'replay_gap_cache.json')
    if os.path.exists(replay_gap_path):
        try: payload['replayGap'] = json.load(open(replay_gap_path, encoding='utf-8'))
        except Exception: payload['replayGap'] = None
    else:
        payload['replayGap'] = None
    portfolio_path = os.path.join(DATA, 'portfolio_cache.json')
    if os.path.exists(portfolio_path):
        try: payload['portfolio'] = json.load(open(portfolio_path, encoding='utf-8'))
        except Exception: payload['portfolio'] = []
    else:
        payload['portfolio'] = []
    sigstats_path = os.path.join(DATA, 'signal_stats.json')
    if os.path.exists(sigstats_path):
        try:
            ss = json.load(open(sigstats_path, encoding='utf-8'))
            # 给单 ETF 信号回测补中文名 (names 已在主流程获取)
            for e in ss.get('etfSignals', []):
                if e['code'] in names:
                    e['name'] = names[e['code']]
            # 给候选补中文名，并把归纳 note 里的代码替换为名称
            for c in ss.get('insights', {}).get('candidates', []):
                if c['code'] in names:
                    c['name'] = names[c['code']]
            notes = ss.get('insights', {}).get('notes', [])
            for i, note in enumerate(notes):
                for c in ss.get('insights', {}).get('candidates', []):
                    if c.get('name') and c['code'] in note:
                        notes[i] = note.replace(c['code'], c['name'])
                        note = notes[i]
            payload['signalStats'] = ss
        except Exception:
            payload['signalStats'] = None
    else:
        payload['signalStats'] = None
    if os.path.exists(rps_hist_path):
        try:
            snaps = json.load(open(rps_hist_path, encoding='utf-8'))
            # 归档: 每个交易日的 RPS20 前10 + 日期, 供日期切换
            archive = []
            for s in snaps:
                order = sorted(s['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)[:10]
                archive.append({
                    'date': s['date'],
                    'rows': [{'code': c, 'name': names.get(c, c), 'theme': classify_theme(names.get(c, c)),
                              'rps': v} for c, v in order],
                })
            payload['archive'] = list(reversed(archive))
        except Exception:
            payload['archive'] = []
    else:
        payload['archive'] = []
    html = render_html(payload)
    with open(OUTPUT, 'w', encoding='utf-8') as f:
        f.write(html)
    print(f'[done] {date} | 池 {len(codes)} 只 | 温度 {temp} | 主线 {mainlines}')
    print(f'[done] 输出: {OUTPUT} ({os.path.getsize(OUTPUT)//1024} KB)')

# ---------------- HTML 渲染 ----------------
def render_html(d):
    data_json = json.dumps(d, ensure_ascii=False).replace('</', '<\\/')
    return HTML_TPL.replace('__DATA__', data_json)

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
.sig-建仓{background:#fef2f2;color:var(--red)}.sig-观察{background:#fffbeb;color:var(--gold)}.sig-回避{background:#f4f4f5;color:var(--muted)}
.note{color:var(--muted);font-size:11px;line-height:1.6;margin-top:10px}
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
</style></head><body>
<div class="shell">
<div class="hero" id="sec-hero"><span class="eyebrow">ETF RELATIVE PRICE STRENGTH</span><h1>ETF RPS 趋势轮动看板</h1><span class="meta" id="meta"></span></div>
<div class="main-tabs" id="mainTabs"><button data-pane="daily" class="on">每日观察</button><button data-pane="strategy">轮动策略</button></div>
<div class="tabpane on" id="pane-daily">
<div class="grid" id="cards"></div>
<div class="panel" id="sec-decision"><h2>今日决策</h2><div id="decision"></div></div>
<div class="panel" id="sec-alerts"><h2>短线异动预警</h2><div class="alert-grid" id="alerts"></div></div>
<div class="panel" id="sec-rank"><h2>ETF 强度榜</h2><div class="tabs" id="tabs"></div><div class="scroll"><table id="rankTable"></table></div><div class="note" id="rankNote"></div>
<details class="metric-doc"><summary>指标说明 · 趋势分 = 八周期RPS之和 + 强势天数×6 + 连续前10天数×4（点开看全部列与买卖用法）</summary>
<div class="mdoc-body">
<p><b>趋势分（强度榜口径）</b> = RPS3 + RPS5 + RPS10 + RPS20 + RPS50 + RPS60 + RPS120 + RPS250（八个周期之和） + 强势天数×6 + 连续前10天数×4。<br>
例：八周期合计 699.2、强势 2 天、连续前10 1 天 → 699.2 + 12 + 4 = <b>715.2</b> 分。分数越高＝多个周期同时强、且强势持续越久。</p>
<div class="warn"><b>注意</b>：这个趋势分只用于「强度榜排序」和「潜伏观察 / 确认介入」候选排序。<b>轮动策略下单用的趋势分公式不同</b>，见「轮动策略」标签顶部的策略指标说明；两处数字不可直接比较，也不要拿强度榜分数去推断回测收益。</div>
<table><thead><tr><th>列</th><th>含义</th><th>怎么用</th></tr></thead><tbody>
<tr><td>#</td><td>按当前切换的 RPS 周期在候选池内降序排名，1 最强</td><td>看池内相对位置，不代表绝对涨幅</td></tr>
<tr><td>代码 ↑↓</td><td>↑n＝比上一交易日上升 n 名，↓n＝下降 n 名，–＝不变</td><td>排名上升且强势天数增加＝动能改善</td></tr>
<tr><td>名称 / 主题</td><td>行情源简称；主题按名称关键词归类，不是申万行业分类</td><td>同主题多只时优先成交额大的，回避流动性差的品种</td></tr>
<tr><td>RPS3 / 5 / 10 / 20 / 50 / 60 / 120 / 250</td><td>近 n 个交易日涨幅在池内的百分位（0–100），100＝最强，90≈前 10%</td><td>短周期看启动速度，长周期看趋势厚度；RPS 是相对强弱，普跌行情里也可能出现高分</td></tr>
<tr><td>强势天数</td><td>连续 RPS20≥90 的交易日数（含当日）</td><td>≥4 天进入「启动期」；1–3 天只算观察，不足以确认</td></tr>
<tr><td>信号</td><td>建仓 / 观察 / 回避，由「阶段」映射而来</td><td>「建仓」≠立刻下单，实际下单要看轮动策略的买入信号</td></tr>
<tr><td>阶段</td><td>下跌趋势（RPS20&lt;20）、启动期（强势≥4天）、分歧期（前20但排名回落）、观察期（首次进前20或强势不足）、退潮期（跌出前20）</td><td>优先启动期 / 观察期，回避下跌趋势与退潮期</td></tr>
<tr><td>趋势分</td><td>八周期 RPS 之和 + 强势天数×6 + 连续前10天数×4</td><td>强度榜内排序用；分数高说明多周期都强且持续，不代表回测收益</td></tr>
</tbody></table>
<p><b>本页其他指标</b>：<br>
• <b>短线异动预警</b>：潜伏＝RPS5≥85 且 RPS10≥70 但 RPS20&lt;60（早于趋势形成）；确认＝RPS3≥90、RPS5≥85、RPS10≥80（多周期共振）。5日/10日＝实际涨幅，评分＝上面的强度榜趋势分，下方进度条＝RPS5 强度（满格 100）。<br>
• <b>主题地图</b>：统计 RPS20 前 40 只 ETF 的主题分布；「N只」为主题内数量，「RPS均」为主题内 RPS20 均值，红色标签表示均值≥90。<br>
• <b>历史日报归档</b>：每日 RPS20 前十的快照，可点击日期回看，用来观察主线是否持续。</p>
<p><b>使用顺序</b>：先在强度榜 / 预警里找方向和强势天数 → 再到「轮动策略」看有没有待买信号 → 由买入信号和卖出条件决定实际操作。</p>
</div></details>
</div>
<div class="panel" id="sec-map"><h2>主题地图 · 前40</h2><div id="map"></div></div>
<div class="panel" id="sec-archive"><h2>历史日报归档</h2><div class="arch-date" id="archDates"></div><div class="scroll"><table id="archTable"></table></div><div class="note" id="archNote"></div></div>
</div>
<div class="tabpane" id="pane-strategy">
<details class="metric-doc"><summary>策略指标说明 · 下单趋势分 = RPS20×强势天数 + RPS20×连续前10×0.5（点开看买卖规则与统计口径）</summary>
<div class="mdoc-body">
<table><thead><tr><th>趋势分口径</th><th>公式</th><th>用在哪</th></tr></thead><tbody>
<tr><td>强度榜趋势分</td><td>八周期 RPS 之和 + 强势天数×6 + 连续前10天数×4</td><td>每日观察页：强度榜排序、潜伏/确认候选排序</td></tr>
<tr><td><b>策略趋势分（本页）</b></td><td><b>RPS20 × 连续(RPS20≥90)天数 + RPS20 × 连续前10天数 × 0.5</b></td><td>回测选股、买入信号排序、持仓组合回测</td></tr>
</tbody></table>
<p>例：RPS20=98、连续强势 4 天、连续前10 3 天 → 98×4 + 98×3×0.5 = <b>539</b> 分。连续天数会中断重算，所以分数变化比单看 RPS 更敏感。</p>
<p><b>买入</b>：RPS20&gt;95 且 RPS60&gt;80，且连续 3 个交易日进入 RPS20 前 5；多只同时合格时选策略趋势分最高者。T 日收盘确认，<b>T+1 开盘价成交</b>，买入当天不可卖（T+0 品种除外）。高开过滤版额外要求开盘涨幅≤1%，超过则放弃信号。</p>
<p><b>卖出</b>：持仓期盘中最高价回撤≥6%（按当日收盘判定）或收盘价跌破 MA20，具体口径见下方「卖出条件口径」；触发后资金停泊 511880 货币 ETF（蓝线口径），红线口径把空仓按现金零收益处理。</p>
<table><thead><tr><th>指标</th><th>含义</th><th>怎么用</th></tr></thead><tbody>
<tr><td>累计收益</td><td>逐日盯市复利：持仓日按收盘价变化计涨跌；空仓日红线按现金 0 收益、蓝线按 511880 当日涨跌计息</td><td>与官网「交易收益连乘、空仓不计」口径不同，数值不要直接比</td></tr>
<tr><td>净值</td><td>1 + 累计收益/100</td><td>本金 × 净值 ≈ 期末金额</td></tr>
<tr><td>最大回撤 MDD</td><td>净值从历史最高点到最低点的最大跌幅</td><td>衡量最坏阶段；回撤过大要降低仓位或缩短持有</td></tr>
<tr><td>胜率</td><td>盈利笔数 ÷ 已结束交易笔数</td><td>小样本波动大，必须结合平均收益一起看</td></tr>
<tr><td>轮次</td><td>已完成「买入→卖出」的交易笔数，不含当前持仓与空仓段</td><td>轮次太少说明信号稀疏，结论参考价值有限</td></tr>
<tr><td>平均持有</td><td>已结束交易的平均持有交易日数</td><td>决定资金周转节奏与止损纪律</td></tr>
<tr><td>高开过滤版</td><td>同规则 + 买入日开盘涨幅&gt;1% 放弃信号（蓝线），及被规避的高开清单</td><td>对比追高代价；高开越多越容易次日被套</td></tr>
<tr><td>空仓段</td><td>卖出后到下次买入前的区间，资金停泊 511880 计息</td><td>空仓多＝信号少，不必强行交易</td></tr>
<tr><td>持仓组合回测</td><td>每日取 RPS20 前12 按主题聚合的前三方向，每方向选策略趋势分最高的 ETF 等权持有，统计持有 5/10/20 日收益</td><td>是独立实验，<b>不是主策略的实际持仓</b></td></tr>
<tr><td>信号胜率统计</td><td>事件统计：信号日收盘买入、持有 N 个交易日收盘卖出；同一信号连续多日会重复计入</td><td>看不同阶段信号的期望收益，不等于单笔收益承诺</td></tr>
</tbody></table>
<p><b>一句话用法</b>：有买入信号 → 下一交易日开盘按信号 ETF 调仓；无信号 → 继续持有并盯回撤6%/MA20；触发卖出 → 停泊 511880 等待新信号。</p>
</div></details>
<div class="panel" id="sec-buy"><h2>买入信号 <span style="font-size:11px;color:var(--muted);font-weight:400">T日收盘确认 · T+1开盘执行；无待买信号时显示当前持仓</span></h2><div id="buySignal"></div></div>
<div class="panel" id="sec-portfolio"><h2>持仓组合回测 <span style="font-size:11px;color:var(--muted);font-weight:400">主线前三方向各选趋势分最高 ETF · 与主策略同口径</span></h2><div id="portfolio"></div></div>
<div class="panel" id="sec-replay"><h2>轮动策略回测 <span id="replayMeta" style="font-size:11px;color:var(--muted);font-weight:400">趋势分选股 · 回撤6%/破MA20卖出</span></h2>
<div class="rule-note"><b>卖出条件口径（回撤6%）</b>：以持仓期<span class="hl">最高价</span>（取盘中最高价 high）为基准，当<span class="hl">当日收盘价</span>相对该高点回撤 ≥ 6% 时卖出。<br>
• <b>按收盘判定，不按盘中最低点</b>：盘中最低价曾跌到 −6% 以下、但收盘收回（收盘回撤不足6%）→ <b>不卖</b>；只有收盘价仍满足回撤 ≥6% 才触发。<br>
• 高点基准取持仓期内<b>盘中最高价</b>（不是收盘最高价），所以一根盘中冲高的上影线也会抬高基准。<br>
• 卖出价 = 触发日收盘价；T+1 品种买入当天不可卖，次日才可（T+0 品种不受限）。<br>
• 实测中不少交易出现过「盘中回撤≥6% 但收盘收回」，按口径均<b>未卖出</b>——若按盘中最低点算，这些会被提前洗出。<br>
• 另一卖出条件「跌破MA20」同样用<b>收盘价</b>判定：收盘价低于20日均线才卖，盘中跌破但收盘收回不算。</div>
<div class="replay-tabs" id="replayTabs"></div><div class="range-tabs" id="rangeTabs"></div><div id="replay"></div></div>
<div class="panel" id="sec-signal"><h2>信号胜率统计 <span style="font-size:11px;color:var(--muted);font-weight:400" id="sigMeta"></span></h2><div id="sigStats"></div></div>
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
let curPeriod=20;
const fmt=(v)=>Number(v||0).toFixed(1);
const cls=(v)=>v>0?'up':(v<0?'down':'');
const arrow=(m)=>m>0?`<span style="color:var(--red)">↑${m}</span>`:m<0?`<span style="color:var(--green)">↓${-m}</span>`:'<span style="color:var(--muted)">–</span>';

// ===== 主标签: 每日观察 / 轮动策略 =====
(function(){
  const bar=document.getElementById('mainTabs');
  if(!bar)return;
  const btns=bar.querySelectorAll('button');
  btns.forEach(b=>{b.onclick=()=>{
    const key=b.dataset.pane;
    btns.forEach(x=>x.classList.toggle('on',x===b));
    const d=document.getElementById('pane-daily'),s=document.getElementById('pane-strategy');
    if(d)d.classList.toggle('on',key==='daily');
    if(s)s.classList.toggle('on',key==='strategy');
    window.scrollTo&&window.scrollTo(0,0);
  };});
})();

// ===== 悬浮导航: 随主标签切换模块, 点击平滑跳转, 滚动高亮当前 =====
(function(){
  const nav=document.getElementById('sidenav'),btn=document.getElementById('snBtn'),list=document.getElementById('snList');
  if(!nav||!btn||!list)return;
  const GROUPS={
    daily:[['sec-hero','顶部总览'],['sec-decision','今日决策'],['sec-alerts','短线异动预警'],['sec-rank','ETF 强度榜'],['sec-map','主题地图'],['sec-archive','历史日报归档']],
    strategy:[['sec-buy','买入信号'],['sec-portfolio','持仓组合回测'],['sec-replay','轮动策略回测'],['sec-signal','信号胜率统计']]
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
  const stamp=st.fetchedAt?` · 抓取于 ${st.fetchedAt}${st.isLive?' <b style="color:var(--gold)">盘中实时·未收盘</b>':''}`:'';
  if(meta)meta.innerHTML=`交易日 ${D.today} · 候选池 ${D.poolSize} 只 · 8 周期 RPS${stamp}`;
  // 盘中动态数据: 顶部醒目警示条, 避免把未收盘的RPS当成定稿
  if(st.isLive){
    const hero=document.getElementById('sec-hero');
    if(hero){
      const tip=document.createElement('div');
      tip.className='live-tip';
      tip.innerHTML='<b>⚠ 盘中实时数据</b>：当前 RPS 基于 <b>'+st.fetchedAt+'</b> 抓取的未收盘动态K线，收盘前会随价格变化；本页回测/信号同步刷新。若要定稿数据，请在收盘后（15:00 之后）重新双击「一键更新.bat」。';
      hero.appendChild(tip);
    }
  }
})();
const M=D.market;
document.getElementById('cards').innerHTML=`
<div class="card"><div class="lab">市场温度</div><div class="big" style="color:var(--red)">${M.temperature}</div><div class="sub">${M.status}</div></div>
<div class="card"><div class="lab">建议仓位</div><div class="big">${M.position}%</div><div class="sub">${M.action}</div></div>
<div class="card"><div class="lab">Top10 均 RPS</div><div class="big">${fmt(M.top10AvgRps)}</div><div class="sub">RPS90+ ${M.count90} 只</div></div>
<div class="card"><div class="lab">风险等级</div><div class="big" style="font-size:20px">${M.risk}</div><div class="sub">RPS80+ ${M.count80} / RPS50+ ${M.count50}</div></div>`;

const DE=D.decision;
document.getElementById('decision').innerHTML=`
<div style="margin-bottom:10px"><b style="font-size:13px">中期主线</b> <div class="tags" style="margin-top:6px">${DE.mainlines.map((t,i)=>`<span class="tag">${i+1}. ${t}</span>`).join('')}</div></div>
<div style="margin-bottom:10px"><b style="font-size:13px">短线异动</b> <div class="tags" style="margin-top:6px">${DE.shortTermMainlines.map(t=>`<span class="tag b">${t}</span>`).join('')||'<span style="color:var(--muted);font-size:12px">暂无</span>'}</div></div>
<div style="margin-bottom:10px"><b style="font-size:13px">主线变化</b> <div class="tags" style="margin-top:6px">${(DE.weeklyChanges||[]).map(t=>`<span class="tag ${t[0]==='↑'?'g':'y'}">${t}</span>`).join('')||'<span style="color:var(--muted);font-size:12px">无变化</span>'}</div></div>
<div class="note">${DE.mainlineRule}<br>${DE.shortTermRule}<br>${M.statusRule}<br>${M.positionRule}</div>`;

function alertBox(title,items,rule,clsName){
  return `<div class="alert-box"><h3>${title}</h3>${items.map(r=>{
    const rp=r.rps;
    return `<div class="item"><div><span class="nm">${r.name}</span><span class="cd">${r.code} · ${r.theme}</span></div>
    <div class="rps-line"><span>R3 <b>${fmt(rp[3])}</b></span><span>R5 <b>${fmt(rp[5])}</b></span><span>R10 <b>${fmt(rp[10])}</b></span><span>R20 <b>${fmt(rp[20])}</b></span></div>
    <div class="rps-line"><span>5日 <b class="${cls(r.ret['5'])}">${fmt(r.ret['5'])}%</b></span><span>10日 <b class="${cls(r.ret['10'])}">${fmt(r.ret['10'])}%</b></span><span>评分 <b>${fmt(r.trendScore)}</b></span></div>
    <div class="mini"><i style="width:${Math.min(r.rps[5]||0,100)}%"></i></div></div>`;
  }).join('')||'<div style="color:var(--muted);font-size:12px">暂无符合条件标的</div>'}<div class="note">${rule}</div></div>`;
}
document.getElementById('alerts').innerHTML=
  alertBox('提前预警池 · 潜伏观察',D.earlyAlerts.watch,D.earlyAlerts.watchRule,'y')+
  alertBox('确认介入池 · 多周期共振',D.earlyAlerts.confirm,D.earlyAlerts.confirmRule,'r');

const tabs=document.getElementById('tabs');
PERIODS.forEach(p=>{const b=document.createElement('button');b.className='tab'+(p===20?' on':'');b.textContent=LABELS[p];b.onclick=()=>{curPeriod=p;document.querySelectorAll('.tab').forEach(x=>x.classList.remove('on'));b.classList.add('on');renderTable();};tabs.appendChild(b);});
function renderTable(){
  const p=curPeriod;
  const rows=[...D.rankings].filter(r=>r.rps[p]>=90).sort((a,b)=>b.rps[p]-a.rps[p]).slice(0,40);
  document.getElementById('rankTable').innerHTML=`<thead><tr><th>#</th><th>代码</th><th>名称</th><th>主题</th><th>${LABELS[p]}</th><th>强势天数</th><th>信号</th><th>阶段</th><th>趋势分</th></tr></thead><tbody>`+
   rows.map(r=>`<tr><td>${r.rank}</td><td class="code">${r.code} ${arrow(r.rankMove)}</td><td>${r.name}</td><td>${r.theme}</td><td class="up">${fmt(r.rps[p])}</td><td>${r.streak}天</td><td><span class="sig sig-${r.signal}">${r.signal}</span></td><td>${r.phase}</td><td>${fmt(r.trendScore)}</td></tr>`).join('')+'</tbody>';
  document.getElementById('rankNote').innerHTML=`${LABELS[p]} ≥ 90 共 ${D.rankings.filter(r=>r.rps[p]>=90).length} 只 · 表格展示前40 · ${LABELS[p]}代表近${p}个交易日相对价格强度，90分约等于强度排名进入前10%`;
}
renderTable();

document.getElementById('map').innerHTML='<div class="tags">'+D.marketMap.map(m=>`<span class="tag ${m.avgRps20>=90?'':'b'}" style="font-size:12px">${m.theme} · ${m.count}只 · RPS均 ${m.avgRps20}</span>`).join('')+'</div>';

// ===== 买入信号 / 当前持仓 =====
(function(){
  const el=document.getElementById('buySignal'); if(!el)return;
  const R=D.replay||{}, RG=D.replayGap||{};
  const p=R.pending;
  if(p){
    const gp=RG.pending;
    const skip=(RG.skippedGaps||[]).filter(x=>x.sigDate===p.signalDate||x.date===p.signalDate).slice(-1)[0];
    const gapTxt=gp?`高开过滤版：同样买入 ${gp.code} ${gp.name}`:
      (skip?`高开过滤版：放弃该信号（买入日高开 ${skip.gap}% ＞ ${RG.gapLimit||1}%）`:'高开过滤版：无对应信号');
    el.innerHTML=
      `<div class="bsig-top"><span class="bsig-badge">待买入</span>`+
      `<b style="font-size:17px">${p.code} ${p.name}</b>`+
      `<span style="font-size:12px;color:var(--muted)">信号日 ${p.signalDate} · ${p.execRule}</span></div>`+
      `<div class="sig-note">触发条件：RPS20&gt;95 且 RPS60&gt;80，且连续 3 个交易日进入 RPS20 前 5；多只合格时按趋势分最高选取。次日开盘价成交，买入当天不可卖出（T+0 品种除外）。</div>`+
      `<div class="bsig-grid">`+
        `<div class="bsig-kv"><div class="k">信号 RPS20</div><div class="v up">${fmt(p.sigR20)}</div></div>`+
        `<div class="bsig-kv"><div class="k">信号 RPS60</div><div class="v up">${fmt(p.sigR60)}</div></div>`+
        `<div class="bsig-kv"><div class="k">连续前5天数</div><div class="v">${p.sigStreak5||0} 天</div></div>`+
        `<div class="bsig-kv"><div class="k">趋势分</div><div class="v">${Number(p.sigScore||0).toFixed(1)}</div></div>`+
      `</div>`+
      `<div class="note" style="margin-top:10px">${gapTxt}</div>`;
    return;
  }
  const h=R.holding;
  if(h){
    const ret=(h.last_px&&h.buy_px)?(h.last_px/h.buy_px-1)*100:0;
    const dd=(h.peak&&h.last_px)?(h.peak-h.last_px)/h.peak*100:0;
    const days=(R.curve&&R.curve.length)?(R.curve.length-1-h.i):0;
    el.innerHTML=
      `<div class="bsig-top"><span class="bsig-badge hold">当前持仓</span>`+
      `<b style="font-size:17px">${h.code} ${h.name}</b>`+
      `<span style="font-size:12px;color:var(--muted)">买入 ${h.buy} · 持有 ${days} 个交易日 · ${h.t0?'T+0':'T+1'}</span></div>`+
      `<div class="bsig-grid">`+
        `<div class="bsig-kv"><div class="k">买入价</div><div class="v">${Number(h.buy_px).toFixed(3)}</div></div>`+
        `<div class="bsig-kv"><div class="k">最新价</div><div class="v">${Number(h.last_px||h.buy_px).toFixed(3)}</div></div>`+
        `<div class="bsig-kv"><div class="k">浮动收益</div><div class="v ${cls(ret)}">${ret>0?'+':''}${fmt(ret)}%</div></div>`+
        `<div class="bsig-kv"><div class="k">距持仓最高价回撤</div><div class="v">${fmt(dd)}%</div></div>`+
      `</div>`+
      `<div class="note" style="margin-top:10px">当日无新买入信号，继续持有。卖出条件：持仓期最高价回撤 ≥6%（按收盘判定），或收盘价跌破 MA20；触发后次日开盘停泊 511880。</div>`+
      `<div class="recent-sig">信号日 <b>${h.sigDate||'-'}</b> · 信号RPS20 <b>${fmt(h.sigR20)}</b> · RPS60 <b>${fmt(h.sigR60)}</b> · 连续前5 <b>${h.sigStreak5||0}天</b> · 信号日趋势分 <b>${Number(h.sigScore||0).toFixed(1)}</b></div>`+
      `<div class="note" style="margin-top:6px;font-size:11px">这里的「信号日趋势分」是 <b>${h.sigDate||'-'} 买入当天的历史快照</b>（策略趋势分公式：RPS20×连续强势天数 + RPS20×连续前10天数×0.5），<b>固定不变</b>，用于回溯当初为何买入；与下方「明日候选」表里的当前实时趋势分<b>日期不同、不可直接比较</b>。</div>`;
    return;
  }
  const last=(R.trades||[])[0];
  el.innerHTML=
    `<div class="bsig-top"><span class="bsig-badge safe">当前空仓</span>`+
    `<b style="font-size:17px">停泊 ${R.safeCode||'511880'} ${R.safeName||'银华日利ETF'}</b></div>`+
    `<div class="note" style="margin-top:0">当日无待买入信号。资金停泊货币 ETF 计息，等 RPS20&gt;95、RPS60&gt;80 且连续 3 日进入 RPS20 前 5 的信号出现后，下一交易日开盘切入。</div>`+
    (last?`<div class="recent-sig">上一笔：<b>${last.code} ${last.name}</b> · 买入 ${last.buy} · 卖出 ${last.end||'-'} · 收益 <b class="${cls(last.ret)}">${last.ret>0?'+':''}${fmt(last.ret)}%</b> · 原因 <b>${last.reason||'-'}</b></div>`:'');
})();

// ===== 明日候选: 今日收盘趋势分榜 + 真正可下单候选 =====
(function(){
  const el=document.getElementById('buySignal'); if(!el)return;
  const R=D.replay||{};
  const cs=R.candidates||[], bs=R.buyableCandidates||[];
  if(!cs.length&&!bs.length)return;
  const status=(x)=>x.buyOk?'<span class="sig sig-建仓">可买</span>':(x.r60<=80?'<span class="sig sig-回避">RPS60不足</span>':'<span class="sig sig-回避">未达标</span>');
  const move=(x)=>x.prevRank&&x.prevRank!==x.rank?` <span style="color:var(--muted);font-size:10px">昨${x.prevRank}</span>`:'';
  // 趋势分榜=纯动量排名, 不做晋级预判, 不标观察位
  const row=(x)=>`<tr><td>${x.rank}${move(x)}</td><td class="code">${x.code}</td><td>${x.name}</td><td class="up">${fmt(x.score)}</td><td>${fmt(x.r20)}</td><td>${fmt(x.r60)}</td><td>${status(x)}</td></tr>`;
  const table=(rows)=>`<table><thead><tr><th>#</th><th>代码</th><th>名称</th><th>趋势分</th><th>RPS20</th><th>RPS60</th><th>状态</th></tr></thead><tbody>${rows.map(row).join('')}</tbody></table>`;
  const top=cs[0];
  const warn=top&&!top.buyOk?`<div class="sig-note"><b>注意</b>：${top.name}（${top.code}）趋势分 ${fmt(top.score)} 为全池最高，但 RPS60=${fmt(top.r60)} ≤ 80，<b>不满足买入条件</b>，只作动量参考，不能据此调仓。真正符合买入条件的候选见下表。</div>`:'';
  el.innerHTML+=`<div class="cand-box"><h3>明日候选 <span style="font-size:11px;color:var(--muted);font-weight:400">${R.candidateDate||''} 收盘截面 · 括号内为昨日趋势分排名</span></h3>`+
    `<div class="note" style="margin-top:0"><b>两张表别混</b>：<br>① <b>趋势分榜</b>＝纯动量排名（短期强 + 连续强势天数），<b>排名 ≠ 买入资格</b>，不做晋级预判。<br>② <b>可下单候选</b>＝满足全部买入条件（RPS20&gt;95、RPS60&gt;80、连续 3 日进 RPS20 前 5），按趋势分排序，才是真正能调仓的标的。括号里的「昨8/昨9」是昨日趋势分排名，仅作参考。<br><b>此表趋势分＝${R.candidateDate||''} 当前截面实时值</b>，与上方持仓卡「信号日趋势分」是同一公式、但<b>日期不同不可直接比较</b>——强势天数衰减，分数会随时间回落。</div>`+
    warn+(cs.length?table(cs):'')+
    (bs.length?`<div style="font-size:12px;color:var(--muted);margin-top:10px"><b>真正可下单候选</b>（满足全部买入条件，按趋势分排序）</div>`+table(bs):'<div class="note">今日无满足全部买入条件的候选。</div>')+
    `</div>`;
})();

// ===== 持仓组合回测 =====
(function(){
  const el=document.getElementById('portfolio');
  const P=D.portfolio||[];
  if(!P.length){el.innerHTML='<div style="color:var(--muted);font-size:12px">组合回测数据未生成</div>';return;}
  const cards=P.map(p=>`<div class="card" style="min-width:200px"><div class="lab">持有 ${p.holdDays} 日</div><div class="big ${cls(p.avgReturn)}" style="font-size:20px">${p.avgReturn>0?'+':''}${fmt(p.avgReturn)}%</div><div class="sub">胜率 ${fmt(p.winRate)}% · 样本 ${p.samples}</div></div>`).join('');
  const recent=P[0]&&P[0].recent||[];
  const rows=recent.map(r=>`<tr><td>${r.date}</td><td>${r.end}</td><td class="${cls(r.ret)}">${r.ret>0?'+':''}${fmt(r.ret)}%</td><td>${r.picks.map(p=>p.name+(p.trend!=null?` <span style="color:var(--muted);font-size:10px">趋势分${Number(p.trend).toFixed(0)}</span>`:'')).join(' / ')}</td></tr>`).join('');
  const best=P.reduce((a,b)=>(b.avgReturn||0)>(a.avgReturn||0)?b:a,P[0]);
  el.innerHTML=`<div class="grid" style="margin-bottom:12px">${cards}</div>`+
   `<div class="note" style="margin-top:0">每日取 RPS20 前12 按主题聚合的前三方向，每方向选 <b>趋势分最高</b> ETF 等权持有（与主轮动策略同口径：RPS20×连续强势天数 + RPS20×连续前10天数×0.5）。样本覆盖 ${P[0]?P[0].samples:0} 个交易日。</div>`+
   (rows?`<table style="margin-top:10px"><thead><tr><th>买入日</th><th>卖出日</th><th>组合收益</th><th>持仓ETF（括号内为选股趋势分）</th></tr></thead><tbody>${rows}</tbody></table>`:'')+
   `<div class="note" style="margin-top:12px"><b>如何指导买卖（结论）</b><br>`+
   `① <b>持有周期</b>：实测持有 ${best.holdDays} 日最优（平均 ${best.avgReturn>0?'+':''}${fmt(best.avgReturn)}% / 胜率 ${fmt(best.winRate)}%），明显优于短周期——5日 ${P[0]&&P[0].avgReturn>0?'+':''}${fmt(P[0]?P[0].avgReturn:0)}% 基本是噪音。<br>`+
   `② <b>方向而非账户</b>：表格每一行是独立观察仓（每日开新样本、各自持有），重叠不是反复买卖。看最新一行的三个主题方向，作为「当前主线」参考。<br>`+
   `③ <b>与主策略配合</b>：主轮动是单持仓、带6%回撤/破MA20止损；本组合是3只等权、无择时、无停泊。当本组合最新方向与主策略持仓共振时更可信；不共振时只观察、不追。<br>`+
   `④ <b>风险</b>：最差样本 ${fmt(P[P.length-1]?P[P.length-1].worst.ret:0)}%（${P[P.length-1]?P[P.length-1].worst.date:''}），组合无止损机制，不可照搬满仓持有。</div>`;
})();

// ===== 轮动策略回测（原版 / 高开过滤版 / 时间区间 / 等权对比） =====
(function(){
  const el=document.getElementById('replay');
  const tabsEl=document.getElementById('replayTabs');
  const rangeEl=document.getElementById('rangeTabs');
  const R0=D.replay, RG=D.replayGap;
  if(!R0||!R0.curve||!R0.curve.length){el.innerHTML='<div style="color:var(--muted);font-size:12px">回测数据未生成，请运行 python engine_v2.py</div>';return;}
  const _meta=document.getElementById('replayMeta');
  if(_meta){_meta.textContent=`趋势分选股 · 回撤6%/破MA20卖出 · ${R0.curve[0].date} 至 ${R0.curve[R0.curve.length-1].date} · ${D.poolSize} 只 ETF`;}
  // 时间区间定义: 用交易日数, ytd=今年来
  const RANGES=[
    {k:'1m',n:21,label:'近一个月'},
    {k:'1q',n:63,label:'一季度'},
    {k:'6m',n:126,label:'半年'},
    {k:'ytd',n:0,label:'今年来'},
    {k:'1y',n:244,label:'近一年'},
    {k:'all',n:0,label:'全部'},
  ];
  let mode='orig', range='all';
  const modeR=()=>mode==='gap'&&RG&&RG.curve&&RG.curve.length?RG:R0;

  function sliceCurve(curve,rk){
    if(!curve||!curve.length) return [];
    if(rk==='all') return curve;
    if(rk==='ytd'){
      const y=curve[curve.length-1].date.slice(0,4);
      const i=curve.findIndex(p=>p.date>=y+'-01-01');
      return curve.slice(i<0?0:i);
    }
    const r=RANGES.find(x=>x.k===rk);
    return curve.slice(Math.max(0,curve.length-(r?r.n:curve.length)));
  }

  function render(){
  const R=modeR();
  const full=R.curve;
  const curve=sliceCurve(full,range);
  if(!curve.length){el.innerHTML='<div style="color:var(--muted);font-size:12px">该区间无数据</div>';return;}
  // 区间归一化: 起点=1, 便于比较区间收益
  const baseEq=curve[0].eq, baseSafe=curve[0].eqSafe!=null?curve[0].eqSafe:1;
  const eqwFull=R.eqWeight||[];
  const eqwSlice=sliceCurve(eqwFull,range);
  const baseEw=eqwSlice.length?eqwSlice[0].eq:1;
  const nEq=(v)=>v/baseEq;
  const nSafe=(v)=>v!=null?v/baseSafe:null;
  const nEw=(v)=>v/baseEw;

  const W=900,MAIN_H=190,PAD=30,RIGHT=100;
  const H=MAIN_H+PAD;
  const hasSafe=curve.some(p=>p.eqSafe!=null);
  const hasEw=eqwSlice.length===curve.length;
  const allEq=curve.flatMap((p,i)=>{const a=[nEq(p.eq)];if(hasSafe&&p.eqSafe!=null)a.push(nSafe(p.eqSafe));if(hasEw&&eqwSlice[i])a.push(nEw(eqwSlice[i].eq));return a;});
  const lo=Math.min(...allEq),hi=Math.max(...allEq);
  const rng=hi-lo||1;
  const X=i=>PAD+(i/(curve.length-1))*(W-PAD-RIGHT);
  const Y=v=>MAIN_H-PAD-((v-lo)/rng)*(MAIN_H-2*PAD);
  const pts=curve.map((p,i)=>`${X(i)},${Y(nEq(p.eq))}`).join(' ');
  const safePts=hasSafe?curve.map((p,i)=>p.eqSafe!=null?`${X(i)},${Y(nSafe(p.eqSafe))}`:'').filter(Boolean).join(' '):'';
  const ewPts=hasEw?eqwSlice.map((p,i)=>`${X(i)},${Y(nEw(p.eq))}`).join(' '):'';
  // 末端数值标注: 策略/避险/等权, 带避让防重叠
  const endVals=[{v:nEq(curve[curve.length-1].eq),c:'var(--red)',t:'策略'}];
  if(hasSafe) endVals.push({v:nSafe(curve[curve.length-1].eqSafe),c:'var(--blue)',t:'避险'});
  if(hasEw) endVals.push({v:nEw(eqwSlice[eqwSlice.length-1].eq),c:'var(--muted)',t:'等权'});
  let prevY=-99;
  const endLabels=endVals.sort((a,b)=>Y(a.v)-Y(b.v)).map(o=>{
    let y=Y(o.v); if(y-prevY<13) y=prevY+13; prevY=y;
    y=Math.max(PAD+4,Math.min(MAIN_H-PAD,y));
    const pct=(o.v-1)*100;
    return `<text x="${W-RIGHT+8}" y="${y+3}" font-size="10" fill="${o.c}">${o.t} ${pct>0?'+':''}${fmt(pct)}%</text>`;
  }).join('');
  const endDots=endVals.map(o=>`<circle cx="${X(curve.length-1)}" cy="${Y(o.v)}" r="2.5" fill="${o.c}"/>`).join('');
  const svg=`<svg class="curve" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    <line x1="${PAD}" y1="${MAIN_H-PAD}" x2="${X(curve.length-1)}" y2="${MAIN_H-PAD}" stroke="var(--line)"/>
    <line x1="${PAD}" y1="${PAD}" x2="${X(curve.length-1)}" y2="${PAD}" stroke="var(--line)" stroke-dasharray="3 3"/>
    ${hasEw?`<polyline points="${ewPts}" fill="none" stroke="var(--muted)" stroke-width="1.5" stroke-dasharray="5 4" opacity="0.8"/>`:''}
    ${hasSafe?`<polyline points="${safePts}" fill="none" stroke="var(--blue)" stroke-width="1.5"/>`:''}
    <polyline points="${pts}" fill="none" stroke="var(--red)" stroke-width="2"/>
    ${endDots}${endLabels}
  </svg>`;
  // 区间统计: 从切片曲线重算收益/回撤; 轮次按区间内买入日过滤
  const cum=(nEq(curve[curve.length-1].eq)-1)*100;
  const cumSafe=hasSafe?(nSafe(curve[curve.length-1].eqSafe)-1)*100:0;
  const cumEw=hasEw?(nEw(eqwSlice[eqwSlice.length-1].eq)-1)*100:0;
  const mddOf=(vals)=>{let pk=1,m=0;for(const v of vals){pk=Math.max(pk,v);m=Math.min(m,v/pk-1);}return m*100;};
  const mdd=mddOf(curve.map(p=>nEq(p.eq)));
  const mddSafe=hasSafe?mddOf(curve.map(p=>p.eqSafe!=null?nSafe(p.eqSafe):1)):0;
  const mddEw=hasEw?mddOf(eqwSlice.map(p=>nEw(p.eq))):0;
  const startD=curve[0].date, endD=curve[curve.length-1].date;
  const inRange=(t)=>t.buy>=startD&&t.buy<=endD;
  const periodTrades=R.trades.filter(inRange);
  const closed=periodTrades.filter(t=>t.ret!=null);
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
  if(R.holding && R.holding.status==='持有中'){
    const H=R.holding;
    const curPx=H.last_px||H.buy_px;
    const pnl=(curPx/H.buy_px-1)*100;
    const dd=H.peak>0?(H.peak-curPx)/H.peak*100:0;
    const stopPx=(H.peak*0.94).toFixed(3);
    let hd=0;
    for(let j=full.length-1;j>=0 && full[j].pos===H.code;j--) hd++;
    hld=`<div class="trade-card hold" style="margin:8px 0 12px">
      <div class="hd"><b>当前持有 · ${H.name} <span class="code">${H.code}</span></b>
        <span class="${cls(pnl)}" style="font-size:14px">浮盈 ${pnl>0?'+':''}${fmt(pnl)}%</span></div>
      <div class="pxrow">
        <span class="px">买入 <b>${H.buy}</b> @ <b>${H.buy_px}</b></span>
        <span class="px">现价 <b>${curPx}</b></span>
        <span class="px">持有 <b>${hd}</b> 个交易日</span>
        <span class="px">止损线 <b>${stopPx}</b>（回撤6%）</span>
      </div>
      ${sigBar(H)}
      <div style="color:var(--muted);margin-top:4px;font-size:11px">持仓期最高 ${H.peak} · 当前回撤 ${fmt(dd)}% · ${H.t0?'T+0 可当日回转':'T+1 次日才可卖'}</div>
    </div>`;
  }
  const trades=periodTrades.slice(0,16).map(t=>{
    const sellPx=t.sell_px!=null?t.sell_px:t.last_px;
    return `<div class="trade-card"><div class="hd"><b>${t.name} <span class="code">${t.code}</span>${t.t0?' <span class="tag b" style="font-size:10px;padding:2px 6px">T+0</span>':''}</b><span class="${cls(t.ret)}">${t.ret>0?'+':''}${fmt(t.ret)}%</span></div>
      <div class="pxrow">
        <span class="px">买 <b>${t.buy}</b> @ <b>${t.buy_px}</b></span>
        <span class="px">卖 <b>${t.end}</b> @ <b>${sellPx}</b></span>
        <span class="px">持有 <b>${t.days}</b> 天</span>
        <span class="px">卖出 <b style="color:${t.reason==='回撤6%'?'var(--green)':'var(--blue)'}">${t.reason||'—'}</b></span>
      </div>
      ${sigBar(t)}</div>`;
  }).join('');
  // 空仓停泊(511880)连续段: 从区间切片直接提取, 折叠展示
  const safeSegs=[]; let seg=null;
  for(const p of curve){
    if(p.pos==='511880'){
      if(!seg) seg={start:p.date,end:p.date,n:1};
      else {seg.end=p.date;seg.n++;}
    }else if(seg){safeSegs.push(seg);seg=null;}
  }
  if(seg) safeSegs.push(seg);
  const safeDays=safeSegs.reduce((a,s)=>a+s.n,0);
  const sellReason={};(R.trades||[]).forEach(t=>{if(t.end&&t.reason) sellReason[t.end]=t.reason;});
  const recentSegs=safeSegs.slice().reverse();
  const safeSegBlock=safeSegs.length?
    `<details class="safe-detail"><summary>空仓停泊 511880：区间内 <b>${safeDays}</b> 个交易日 / <b>${safeSegs.length}</b> 段（占区间 ${fmt(safeDays/curve.length*100)}%）· 点击展开看空仓日期</summary>
      <div style="color:var(--muted);font-size:11px;margin:7px 0 3px">每段=卖出后到下次买入前的空仓期，资金停泊 511880 货币ETF；按最近优先，最多列16段。</div>
      ${recentSegs.slice(0,16).map(s=>{
        const reason=sellReason[s.start]||'';
        return `<div class="safe-seg"><b style="color:var(--ink)">${s.start} ~ ${s.end}</b> · <b>${s.n}</b> 个交易日${reason?` · 上笔卖出原因 <b style="color:${reason==='回撤6%'?'var(--green)':'var(--blue)'}">${reason}</b>`:''}</div>`;
      }).join('')}
      ${recentSegs.length>16?`<div class="note" style="margin-top:5px">区间内共 ${safeSegs.length} 段空仓，仅列最近16段</div>`:''}
    </details>`:'';
  const safeBlock=hasSafe?
    `<div style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:10px 12px;margin:10px 0;font-size:12px">
      <b style="color:var(--blue)">避险切换版（空仓停泊 511880 货币ETF）</b><br>
      <span>区间收益 <b class="${cls(cumSafe)}">${cumSafe>0?'+':''}${fmt(cumSafe)}%</b></span> ·
      <span>最大回撤 <b class="down">${fmt(mddSafe)}%</b></span> ·
      <span style="color:var(--blue)">较纯现金版 ${cumSafe-cum>=0?'+':''}${fmt(cumSafe-cum)} 百分点</span>
      <div style="color:var(--muted);margin-top:5px">蓝线=避险版，红线=原版。511880 日均波动约 0.014%，空仓期收益贡献有限；切换摩擦会抵消部分利息。</div>
    </div>`:'';
  const ewBlock=hasEw?
    `<div style="background:#f8fafc;border:1px solid var(--line);border-radius:8px;padding:9px 12px;margin:10px 0;font-size:12px">
      <b>ETF 池等权基准（${D.poolSize} 只等权持有，灰色虚线）</b> ·
      <span>区间收益 <b class="${cls(cumEw)}">${cumEw>0?'+':''}${fmt(cumEw)}%</b></span> ·
      <span>最大回撤 <b class="down">${fmt(mddEw)}%</b></span> ·
      <span>策略超额 <b class="${cls(cum-cumEw)}">${cum-cumEw>0?'+':''}${fmt(cum-cumEw)} 百分点</b></span>
    </div>`:'';
  const gapBlock=(R.gapLimit&&R.skippedGaps&&R.skippedGaps.length)?
    `<div style="background:#fef2f2;border:1px solid #fecaca;border-radius:8px;padding:9px 12px;margin:10px 0;font-size:12px">
      <b style="color:var(--red)">高开过滤：买入日开盘较前收盘 >${R.gapLimit}% 时放弃信号（共规避 ${R.skippedGaps.length} 次）</b>
      <div style="color:var(--muted);margin-top:4px">T+1 制度下追高开会锁定一天无法止损；过滤后最差单笔由 −15.6% 收敛至 −12.5%。</div>
      <div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:4px 8px">${R.skippedGaps.filter(g=>g.date>=startD&&g.date<=endD).slice(0,12).map(g=>`<span style="font-size:11px;color:var(--muted)">${g.date} ${g.name} 高开<b class="up">+${fmt(g.gap)}%</b></span>`).join('')}</div>
    </div>`:'';
  el.innerHTML=svg+
    `<div class="statline"><span>区间 <b>${startD} ~ ${endD}</b></span><span>区间收益 <b class="${cls(cum)}">${cum>0?'+':''}${fmt(cum)}%</b></span><span>最大回撤 <b class="down">${fmt(mdd)}%</b></span><span>轮次 <b>${periodTrades.length}</b></span><span>胜率 <b>${fmt(winRate)}%</b></span><span>平均持仓 <b>${fmt(avgDays)}天</b></span></div>`+
    safeBlock+ewBlock+gapBlock+
    `<div class="note">买入：${R.buyRule}${R.gapLimit?`<br>追高过滤：开盘高开>${R.gapLimit}% 放弃`:''}<br>卖出：${R.sellRule}（回撤6%按持仓期盘中最高价→当日收盘价判定，盘中插针收盘收回不卖；跌破MA20按收盘价判定）<br><span style="color:var(--ink)">红线=策略净值，蓝线=避险版，灰色虚线=ETF池等权基准</span></div>`+
    `<div style="margin-top:12px"><b style="font-size:13px">轮动明细（区间内，最近16轮）</b></div>`+(hld+trades||'<div class="note">该区间无交易</div>')+
    (periodTrades.length>16?`<div class="note">区间内共 ${periodTrades.length} 轮，仅展示最近16轮</div>`:'')+
    safeSegBlock;
  }
  // 切换按钮: 策略版本 + 时间区间
  const hasGap=RG&&RG.curve&&RG.curve.length;
  if(hasGap){
    tabsEl.innerHTML=`<button data-mode="orig" class="on">原版策略</button><button data-mode="gap">高开&gt;${RG.gapLimit}% 不买（防追高）</button>`;
    tabsEl.querySelectorAll('button').forEach(b=>{
      b.onclick=()=>{
        tabsEl.querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b));
        mode=b.dataset.mode;render();
      };
    });
  }else{tabsEl.style.display='none';}
  rangeEl.innerHTML=RANGES.map(r=>`<button data-range="${r.k}" class="${r.k===range?'on':''}">${r.label}</button>`).join('');
  rangeEl.querySelectorAll('button').forEach(b=>{
    b.onclick=()=>{
      rangeEl.querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b));
      range=b.dataset.range;render();
    };
  });
  render();
})();

// ===== 信号胜率统计 =====
(function(){
  const el=document.getElementById('sigStats');
  const M=document.getElementById('sigMeta');
  const S=D.signalStats;
  if(!el)return;
  if(!S||!S.signalSummary||!S.signalSummary.length){el.innerHTML='<div class="note">信号统计未生成，请运行 python signal_stats.py</div>';return;}
  const pct=(v)=>`${v>0?'+':''}${fmt(v)}%`;
  const rcls=(v)=>v>0?'up':(v<0?'down':'');
  if(M)M.textContent=`${S.meta.start} 至 ${S.meta.end} · ${S.meta.samples} 个信号样本 · ${S.meta.poolSize} 只 ETF`;

  const card=(row)=>{
    const sig=row.signal;
    const rows=row.stats.map(st=>`<div class="srow"><span>持有 ${st.holdDays} 日</span><span><b class="${rcls(st.avgReturn)}">${pct(st.avgReturn)}</b> <span style="color:var(--muted);font-size:11px">· 胜率 ${fmt(st.winRate)}% · 样本 ${st.count}</span></span></div>`).join('');
    return `<div class="sig-card"><h4><span class="sig sig-${sig}" style="font-size:12px">${sig}</span></h4>${rows}</div>`;
  };
  const summary=S.signalSummary.map(card).join('');

  // 滚动窗口表
  let rollingHtml='';
  if(S.rolling&&S.rolling.length){
    const heads=['窗口'].concat(S.meta.holdDays.map(h=>`持有${h}日`));
    const body=S.rolling.map(r=>{
      const cells=S.meta.holdDays.map(h=>{
        const st=r.stats.find(x=>x.holdDays===h);
        if(!st||!st.count)return '<td>—</td>';
        const bst=r.bestHoldDays===h;
        return `<td class="${rcls(st.avgReturn)}" ${bst?'style="background:#fffbeb"':''}>${pct(st.avgReturn)}<br><span style="font-size:10px;color:var(--muted);font-weight:400">胜率${fmt(st.winRate)}% · ${st.count}次</span></td>`;
      }).join('');
      return `<tr><td>${r.label}${r.bestHoldDays?` <span class="tag y" style="font-size:10px;padding:1px 6px">最优${r.bestHoldDays}日</span>`:''}</td>${cells}</tr>`;
    }).join('');
    rollingHtml=`<div style="margin-top:14px"><b style="font-size:13px">滚动窗口 · 最优持有天数</b><div class="scroll" style="max-height:none"><table><thead><tr>${heads.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div></div>`;
  }

  // 单 ETF 回测 (下拉)
  let etfHtml='';
  const items=S.etfSignals||[];
  const preferred=items.find(x=>x.currentSignal==='持有')||items.find(x=>x.currentSignal==='建仓')||items[0];
  if(items.length){
    etfHtml=`<div style="margin-top:14px"><b style="font-size:13px">单 ETF 信号回测</b> <select class="sig-select" id="sigEtf"></select><div id="sigEtfBody"></div></div>`;
  }

  const notes=(S.insights&&S.insights.notes||[]).map(n=>`<div>${n}</div>`).join('');
  el.innerHTML=(notes?`<div class="sig-note">${notes}</div>`:'')+
    `<div class="sig-grid">${summary}</div>`+rollingHtml+etfHtml+
    `<div class="note">信号定义：${S.meta.rule}<br>收益=信号日收盘买入，持有 N 个交易日后的收盘卖出；胜率为收益>0 的样本占比。同一信号连续多日会重复计入样本，属事件统计而非独立交易。</div>`;

  if(items.length){
    const sel=document.getElementById('sigEtf');
    const body=document.getElementById('sigEtfBody');
    sel.innerHTML=items.map(e=>`<option value="${e.code}">${e.name||e.code}（${e.code}）</option>`).join('');
    const pref=items.indexOf(preferred);
    if(pref>=0)sel.selectedIndex=pref;
    const render=()=>{
      const e=items.find(x=>x.code===sel.value);
      if(!e)return;
      const stats=e.stats.map(st=>`<span class="tag ${st.avgReturn>0?'':'g'}" style="font-size:11px">持有${st.holdDays}日 ${pct(st.avgReturn)} · 胜率${fmt(st.winRate)}% · ${st.count}次</span>`).join('');
      const recent=(e.recentSignals||[]).slice(0,6).map(r=>`<div class="recent-sig"><b>${r.date}</b><span class="sig sig-${r.signal}" style="font-size:10px;padding:1px 5px">${r.signal}</span><span>RPS20 ${fmt(r.rps20)} · 连${r.streak}天 · 10日${r.ret10!=null?pct(r.ret10):'—'}</span></div>`).join('');
      body.innerHTML=`<div style="font-size:12px;color:var(--muted);margin:8px 0 6px">当前信号：<span class="sig sig-${e.currentSignal}" style="font-size:11px">${e.currentSignal}</span> · RPS20=${fmt(e.currentRps20)} · 强势 ${e.currentStreak} 天</div><div class="tags">${stats}</div><div style="margin-top:8px"><b style="font-size:12px">近期信号</b>${recent||'<div class="note">暂无</div>'}</div>`;
    };
    sel.onchange=render;render();
  }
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
    tbl.innerHTML='<thead><tr><th>#</th><th>代码</th><th>名称</th><th>主题</th><th>RPS20</th><th>RPS10</th><th>RPS5</th><th>RPS60</th></tr></thead><tbody>'+
      day.rows.map((r,i)=>`<tr><td>${i+1}</td><td class="code">${r.code}</td><td>${r.name}</td><td>${r.theme}</td><td class="up">${fmt(r.rps[20])}</td><td>${fmt(r.rps[10])}</td><td>${fmt(r.rps[5])}</td><td>${fmt(r.rps[60])}</td></tr>`).join('')+'</tbody>';
    document.getElementById('archNote').textContent=`${day.date} · RPS20 前十 · 点击查看其他交易日（共 ${A.length} 天）`;
  };
  A.forEach((d,i)=>{const b=document.createElement('button');b.textContent=d.date.slice(5);b.title=d.date;b.onclick=()=>{cur=i;render();};el.appendChild(b);});
  render();
})();

document.getElementById('footer').innerHTML=`数据源 腾讯行情前复权日K + 新浪长历史 · 生成于 ${new Date().toLocaleString('zh-CN')} · RPS 看的是相对强弱而非绝对涨幅`;
</script></body></html>'''

if __name__ == '__main__':
    main()
