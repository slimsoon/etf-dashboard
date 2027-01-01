#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ETF RPS 引擎 v2 — 长历史 RPS / 组合回测 / 策略 replay / 历史归档
数据源: 腾讯行情前复权(近300日) + 新浪行情长历史(约400日, 用重叠日对齐复权因子)
"""
import bisect
import json, os, sys, time, re, urllib.request
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
CODES_JSON = os.path.join(DATA, 'codes.json')
LONG_CACHE = os.path.join(DATA, 'kline_long.json')
HIST_RPS = os.path.join(DATA, 'rps_history.json')   # 逐日RPS截面(回测基础)
REPLAY_CACHE = os.path.join(DATA, 'replay_cache.json')
REPLAY_GAP_CACHE = os.path.join(DATA, 'replay_gap_cache.json')  # 高开过滤版
REPLAY_TCLOSE_CACHE = os.path.join(DATA, 'replay_tclose_cache.json')  # 基准+T日收盘(前视理想)+70/2档(2026-12-22用户拍板替换)
REPLAY_SWITCH_CACHE = os.path.join(DATA, 'replay_switch_cache.json')  # 基准+T日收盘+信号换仓(前视理想)档(仅留档, 看板RPS区已删)
# 70/2 候选副标签缓存(2026-12-22新增): 与 orig/gap 同源, 仅叠加"持仓RPS20<70连续2日卖出", 未上线
REPLAY_ORIG_702_CACHE = os.path.join(DATA, 'replay_orig_702.json')
REPLAY_GAP_702_CACHE = os.path.join(DATA, 'replay_gap_702.json')
GAP_LIMIT = 1.0  # 买入日高开超过前收盘 1% 则放弃该信号
EQWEIGHT_CACHE = os.path.join(DATA, 'eqweight_cache.json')  # ETF池等权净值曲线
NAV_CACHE = os.path.join(DATA, 'nav_all.json')  # 全池历史单位净值(高溢价过滤)
PREMIUM_THRESHOLD = 5.0  # 信号日溢价>5%剔除，按趋势分顺延下一名（2026-12-10落地）
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
UA_SINA = {**UA, 'Referer': 'https://finance.sina.com.cn/'}


def is_t0(code, name):
    """判断 ETF 是否支持 T+0 回转交易。
    支持: 跨境QDII(港股/美股/日经等)、商品期货(黄金/豆粕/原油/有色期货)、债券货币。
    不支持(T+1): A股股票型ETF(含黄金股/有色股/行业主题等)。
    """
    n = name or ''
    # A股股票型: 含"股"字的多为股票指数(黄金股/有色股等), 明确排除
    stock_kw = ['黄金股', '有色股', '股票ETF', 'A股']
    # 商品期货ETF(非股票): 名称精确匹配
    commodity_kw = ['黄金ETF', '豆粕ETF', '原油', '石油', '油气', '有色金属期货']
    # 跨境QDII: 境外市场关键词
    cross_kw = ['港股', '恒生', '恒指', '纳指', '纳斯达克', '标普', '日经', '日本东证',
                '东证指数', '中概', '德国', '东南亚', '沙特', '美国', '美股',
                '道琼斯', '罗素', '费城半导体', '纳斯达克']
    # 债券/货币
    bond_kw = ['货币ETF', '国债ETF', '债券ETF', '短融ETF', '可转债ETF']
    if any(k in n for k in stock_kw):
        return False
    if any(k in n for k in commodity_kw + cross_kw + bond_kw):
        return True
    # 代码兜底: 511xxx 货币/债券, 518xxx 黄金商品
    if code.startswith('511') or code.startswith('518'):
        return True
    return False


def fetch(url, headers=UA, retries=4, timeout=20, encoding='utf-8'):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode(encoding, 'ignore')
        except Exception as e:
            last = e
            time.sleep(0.5 * (i + 1))
    raise last


def sym_of(code):
    return ('sh' if code[0] == '5' else 'sz') + code


def fetch_tencent(code, limit=300):
    sym = sym_of(code)
    url = f'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,,,{limit},qfq'
    d = json.loads(fetch(url))
    node = d.get('data', {}).get(sym, {})
    kl = node.get('qfqday') or node.get('day') or []
    out = []
    for r in kl:
        try:
            # 腾讯日K r[5] 单位是「手」, 新浪日K volume 单位是「股」;
            # merge_klines 以新浪为主序列, 腾讯只补最新日, 必须 ×100 统一为股,
            # 否则当日 v/前20日均量 会缩小 100 倍, 触发动量执行引擎「成交量严重不足」误杀。
            out.append({'d': r[0], 'o': float(r[1]), 'c': float(r[2]),
                        'h': float(r[3]), 'l': float(r[4]), 'v': float(r[5]) * 100})
        except (ValueError, IndexError):
            pass
    return out


def fetch_sina(code, datalen=700):
    sym = sym_of(code)
    url = ('https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_x=/'
           f'CN_MarketDataService.getKLineData?symbol={sym}&scale=240&ma=no&datalen={datalen}')
    raw = fetch(url, UA_SINA)
    m = re.search(r'\(\[(.*)\]\)', raw, re.S)
    if not m:
        return []
    arr = json.loads('[' + m.group(1) + ']')
    out = []
    for r in arr:
        try:
            out.append({'d': r['day'], 'o': float(r['open']),
                        'c': float(r['close']), 'h': float(r['high']),
                        'l': float(r['low']), 'v': float(r['volume'])})
        except (ValueError, KeyError):
            pass
    return out


def fix_split(kl):
    """修复新浪不复权数据的份额折算/分红跳变:
    识别 |日涨跌|>20% 的异常点, 把跳变之前所有价格(o/c/h/l)按比例归一化到跳变后。"""
    jumps = []
    for i in range(1, len(kl)):
        p, c = kl[i - 1].get('c', 0), kl[i].get('c', 0)
        if p > 0 and c > 0 and (c / p < 0.8 or c / p > 1.25):
            jumps.append((i, c / p))
    out = [dict(x) for x in kl]
    for i, f in jumps:
        for j in range(i):
            for k in ('o', 'c', 'h', 'l'):
                if k in out[j]:
                    out[j][k] = round(out[j][k] * f, 6)
    return out


def merge_klines(tx, sina):
    """以新浪不复权为主序列(修复份额折算跳变), 用腾讯补齐最新交易日"""
    sina = fix_split(sina)
    if not sina:
        return tx
    if not tx:
        return sina
    sina_dates = {x['d'] for x in sina}
    extra = [x for x in tx if x['d'] > max(sina_dates)]
    return sina + extra


def fetch_realtime_batch(codes, batch=50):
    """腾讯批量实时接口: 现价/今开/最高/最低/成交量(手)。返回 {code: {...}}。
    盘中为实时价, 午休为上午收盘, 收盘后为当日收盘价。"""
    out = {}
    for i in range(0, len(codes), batch):
        chunk = codes[i:i + batch]
        q = ','.join(sym_of(c) for c in chunk)
        url = f'https://qt.gtimg.cn/q={q}'
        try:
            raw = fetch(url, encoding='gbk', retries=3)
        except Exception:
            continue
        for line in raw.strip().split('\n'):
            f = line.split('~')
            if len(f) < 37:
                continue
            code = f[2]
            try:
                # f[36]是成交量(手), 日K缓存的v单位是股, 必须×100统一口径。
                # 实测4只标的: 实时f[36]×100 == 通达信当日成交量(股), 精确100倍。
                out[code] = {'o': float(f[5]), 'c': float(f[3]),
                             'h': float(f[33]), 'l': float(f[34]), 'v': float(f[36]) * 100}
            except (ValueError, IndexError):
                pass
    return out


def patch_today_realtime(klines, codes, today):
    """用实时价原地覆盖 K 线中"当日"这一根(不动历史), 让盘中/收盘刷新真正生效。
    返回 (更新只数, 实时价字典)。仅覆盖 date==today 的最后一bars。"""
    rt = fetch_realtime_batch(codes)
    n = 0
    for c in codes:
        kl = klines.get(c)
        if not kl or c not in rt:
            continue
        if kl[-1]['d'] == today:
            r = rt[c]
            kl[-1].update({'o': r['o'], 'c': r['c'], 'h': r['h'],
                           'l': r['l'], 'v': r['v']})
            n += 1
    return n, rt


def probe_market_latest():
    """探测腾讯行情最新交易日: 盘中会返回当天动态日K, 收盘后为当日收盘。
    失败返回空串。用一只活跃宽基即可, 开销极小。"""
    for c in ('510300', '588080', '159915'):
        try:
            kl = fetch_tencent(c, limit=3)
            if kl:
                return kl[-1]['d']
        except Exception:
            continue
    return ''


def load_long_klines(codes, force=False):
    cache = {}
    if os.path.exists(LONG_CACHE) and not force:
        try:
            cache = json.load(open(LONG_CACHE, encoding='utf-8'))
        except Exception:
            cache = {}
    # 判定缓存是否落后: 新浪滞后1日, 但腾讯盘中会给当日动态日K。
    # 若缓存最新交易日 < 腾讯最新交易日 → 需要增量补齐当日(支持盘中实时刷新)。
    market_latest = probe_market_latest()
    cache_latest = max((k[-1]['d'] for k in cache.values() if k), default='')
    stale = bool(market_latest and cache_latest and market_latest > cache_latest)
    print(f'[long] 腾讯最新交易日 {market_latest or "?"} / 缓存 {cache_latest or "?"} '
          f'{"→ 落后, 触发当日刷新" if stale else "→ 已最新"}')
    # 2027-01-01 用户拍板补入 13 只概念缺口 ETF，含 4 只次新股（上市 29~228 日）。
    # 长历史准入门槛由 250 日降至 20 日（可覆盖 RPS20 与 20日均量；不足周期的 RPS 在 calc_daily_rps 中自然留空，
    # 动量侧仍受 listing_min_days=120 约束，不会因短历史误入）。
    MIN_KLINE_BARS = 20
    need = [c for c in codes if force or c not in cache or
            not cache[c] or len(cache[c]) < MIN_KLINE_BARS or
            (stale and cache[c][-1]['d'] < market_latest)]
    print(f'[long] 共 {len(codes)} 只, 需拉取 {len(need)} 只')
    if need:
        done = 0
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = {}
            for c in need:
                futs[ex.submit(fetch_tencent, c)] = ('tx', c)
                futs[ex.submit(fetch_sina, c)] = ('sina', c)
            parts = {}
            for f in as_completed(futs):
                kind, c = futs[f]
                try:
                    parts.setdefault(c, {})[kind] = f.result()
                except Exception as e:
                    parts.setdefault(c, {})[kind] = []
                done += 1
                if done % 60 == 0:
                    print(f'  ... {done}/{len(need)*2}')
        for c, p in parts.items():
            merged = merge_klines(p.get('tx', []), p.get('sina', []))
            if len(merged) >= MIN_KLINE_BARS:
                cache[c] = merged
        json.dump(cache, open(LONG_CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
    # 盘中实时覆盖: 即便缓存日期已=今天, 也要用实时价刷新当日这根K线。
    # 缓存最新日 = 腾讯最新交易日时才有意义(确认今天有行情)。
    if market_latest and cache_latest == market_latest:
        n_patch, _ = patch_today_realtime(cache, codes, market_latest)
        if n_patch:
            print(f'[long] 实时覆盖当日K线 {n_patch} 只 → 强制重算截面')
            json.dump(cache, open(LONG_CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
            return cache, True
    return cache, False


PERIODS = [3, 5, 10, 20, 50, 60, 120, 250]
RPS_PERIODS = [3, 5, 10, 20, 50, 60, 120, 250]


def calc_daily_rps(klines, codes):
    """对最近约120个交易日, 逐日重算全池RPS截面"""
    # 用脚本参数控制回看天数, 默认跑满全部可用历史
    max_days = 600
    start_date = '2025-01-01'
    for a in sys.argv:
        if a.startswith('--days='):
            max_days = int(a.split('=')[1])
        if a.startswith('--start='):
            start_date = a.split('=')[1]

    # 预索引: 每只ETF的有序日期/价格数组 + date->idx映射
    series = {}
    for c in codes:
        kl = sorted(klines.get(c, []), key=lambda x: x['d'])
        if not kl:
            continue
        series[c] = {
            'dates': [x['d'] for x in kl],
            'prices': [x['c'] for x in kl],
            'high': [x.get('h', x['c']) for x in kl],
            'open': [x.get('o', x['c']) for x in kl],
            'idx': {x['d']: i for i, x in enumerate(kl)},
        }
    # 交易日轴: 取池内多数共有的日期
    from collections import Counter
    cnt = Counter()
    for c, s in series.items():
        cnt.update(s['dates'][-max_days:])
    dates = sorted([d for d, n in cnt.items() if n >= len(codes) * 0.6 and d >= start_date])[-max_days:]
    print(f'[rps] 交易日轴 {len(dates)} 天: {dates[0]} -> {dates[-1]}')

    snapshots = []
    for di, date in enumerate(dates):
        rets = {}
        px_now = {}
        high_now = {}
        open_now = {}
        ma20 = {}
        for c, s in series.items():
            i = s['idx'].get(date)
            if i is None:
                continue
            prices = s['prices']
            cur = prices[i]
            px_now[c] = cur
            high_now[c] = s['high'][i]
            open_now[c] = s['open'][i]
            r = {}
            for p in RPS_PERIODS:
                if i > p:
                    base = prices[i - p]
                    if base > 0:
                        r[p] = (cur / base - 1) * 100
            if r:
                rets[c] = r
            if i >= 19:
                ma20[c] = sum(prices[i - 19:i + 1]) / 20
        rps = {}
        for p in RPS_PERIODS:
            valid = [(c, v[p]) for c, v in rets.items() if p in v]
            valid.sort(key=lambda x: x[1], reverse=True)
            n = len(valid)
            for i, (c, _) in enumerate(valid):
                # 统一用字符串key, 与JSON序列化后一致, 避免主流程/读缓存key不一致
                rps.setdefault(c, {})[str(p)] = round(100.0 * (n - 1 - i) / max(n - 1, 1), 1)
        snapshots.append({'date': date, 'rps': rps, 'ma20': ma20, 'px': px_now,
                          'high': high_now, 'open': open_now})
        if (di + 1) % 50 == 0:
            print(f'  ... {di+1}/{len(dates)}')
    json.dump(snapshots, open(HIST_RPS, 'w', encoding='utf-8'), ensure_ascii=False)
    return snapshots


def load_snapshots():
    if os.path.exists(HIST_RPS):
        return json.load(open(HIST_RPS, encoding='utf-8'))
    return []


def precompute_trend(snapshots):
    """预计算每日 top5/top10 与趋势分（轮动回测与组合回测共用同一口径）
    趋势分 = RPS20×连续(RPS20>=90)天数 + RPS20×连续前10天数×0.5"""
    top5, top10, order_by_day, trend = [], [], [], []
    for snap in snapshots:
        order = sorted(snap['rps'].items(), key=lambda kv: kv[1].get('20', 0), reverse=True)
        order_by_day.append(order)
        top5.append(set(c for c, _ in order[:5]))
        top10.append(set(c for c, _ in order[:10]))
    for i, snap in enumerate(snapshots):
        td = {}
        for c, rv in snap['rps'].items():
            r20 = rv.get('20', 0)
            st = 0
            for j in range(i, -1, -1):
                if snapshots[j]['rps'].get(c, {}).get('20', 0) >= 90:
                    st += 1
                else:
                    break
            t10 = 0
            for j in range(i, -1, -1):
                if c in top10[j]:
                    t10 += 1
                else:
                    break
            td[c] = round(r20 * st + r20 * t10 * 0.5, 1)
        trend.append(td)
    return top5, top10, order_by_day, trend


_NAV = None


def nav_premium(code, date, px):
    """信号日溢价率(%) = 收盘价/最近单位净值 - 1；净值缺失返回None(不过滤)。"""
    global _NAV
    if _NAV is None:
        _NAV = {}
        if os.path.exists(NAV_CACHE):
            raw = json.load(open(NAV_CACHE, encoding='utf-8'))
            for c, v in raw.items():
                if v:
                    _NAV[c] = (sorted(v.keys()), v)
    if code not in _NAV or not px:
        return None
    ds, vs = _NAV[code]
    i = bisect.bisect_right(ds, date) - 1  # T日单位净值近似盘中IOPV
    if i < 0:
        return None
    nav = vs[ds[i]]
    return (px / nav - 1) * 100 if nav > 0 else None


def build_replay(snapshots, names, codes, gap_limit=0, save=True, out_path=None, trend_data=None, run10_limit=0, rank_exit_need=0, buy_px_mode='T1_open', switch_signal=False, exit_mode='b_stage', hold_rps=None, start_idx=0, init_state=None):
    """轮动策略: 买RPS20>95 & RPS60>80 & 连续3日进RPS20前5; 卖三段式风控或跌破MA20(现役)
    候选排序=趋势分(原站口径): RPS20×连续(RPS20>=90)天数 + RPS20×连续前10天数×0.5
    gap_limit>0 时, 买入日高开超过前收盘 gap_limit% 则放弃信号(T+1防追高)
    run10_limit>0 时, T日选中候选前10日涨幅>run10_limit% 则整条信号作废(保持空仓、不顺延、不当日回买)
      —— 2026-12-12 用户拍板: 基准版/高开版两版都叠加此拦截(长历史多起点验证B节奏强正贡献)
    rank_exit_need>0 时, 叠加"趋势分全池排名连续N日跌出前3即卖出"(贴动量相对4连续2日口径);
      卖出当日盘后即挂下一笔买单、选可下单第一, T+1开盘成交(换仓不空仓)。
      默认0=关闭, 现有基准/高开两版行为完全不变。
    switch_signal>0 时(2026-12-19 新增, 参考备用档), 叠加"信号换仓": 每个交易日收盘都算当日买入候选,
      若候选代码≠当前持仓代码则触发卖出(现役三段式风控/破MA20优先, 均未触发才看信号切换), 卖出当日
      收盘即生成买单、次日按 buy_px_mode 成交(T_close档=卖出当日T收盘, 买卖同价、不空仓);
      无新信号且未触发风控则继续持有。须与 buy_px_mode='T_close' 同用, 仅前视理论上限、不可实盘。
      默认False=关闭, 基准/高开/T日收盘三版行为完全不变。
    exit_mode='b_stage' 时(2026-12-20 新增对照档), 把"回撤6%"替换为三段式移动退出:
      ① 任意时点 收益≤-8% → 固定止损-8%(保命底线, 优先级最高);
      ② 峰值浮盈<5% 且 收盘价peak回撤≥6% → 守本退出(peak用最高收盘价, 不用盘中high, 防插针误杀);
      ③ 峰值浮盈≥5% 且 收盘价peak回撤≥4% → 锁利退出(移动止盈收紧)。
      分档依据=峰值浮盈(gain=peak/买入价-1), 非当前收益(ret); 2026-12-20 修正为与动量引擎/实时信号/计算器统一。
      其余卖出(跌破MA20/排名/信号切换)与买入信号完全不变。
      2026-12-20 用户拍板: 默认值改为 b_stage 作为现役口径; 'legacy'=旧回撤6%仅供对照。
    hold_rps=(阈值,连续天数) 时(2026-12-22新增), 在现役卖出链(三段式→MA20)之后叠加
      "持仓 RPS20<阈值 连续N日卖出"; 默认None=现役行为完全不变。
    start_idx/init_state(2026-12-22新增, 供影子账本增量推进): 从 start_idx 开始回放,
      并用 init_state 冻结的 holding/pending/equity/holdRpsStreak 起步; 默认 0/None=现役行为不变。"""
    out_path = out_path or (REPLAY_GAP_CACHE if gap_limit else REPLAY_CACHE)
    if trend_data is None:
        trend_data = precompute_trend(snapshots)
    top5, top10, order_by_day, trend = trend_data

    # 排名卖出用: 每日 code->趋势分全池名次(只算一次)。rank_exit_need=0 时不构建。
    rank_maps = None
    if rank_exit_need > 0:
        rank_maps = []
        for _i in range(len(snapshots)):
            _order = sorted(trend[_i].items(), key=lambda kv: (-kv[1], kv[0]))
            rank_maps.append({c: j + 1 for j, (c, _s) in enumerate(_order)})

    trades = []
    switches = []          # 现金/持仓切换记录
    holding = None
    pending = None         # T日信号, T+1执行买入
    equity = 1.0           # 空仓=持币（零收益、无交易）
    eq_curve = []
    skipped_gaps = []  # 因高开被放弃的信号
    premium_filtered = []  # 因高溢价被剔除的候选
    run10_blocked = []     # 因前10日涨幅>阈值被作废的买入信号
    rank_streak = 0        # 持仓趋势分排名连续跌出前3的天数(rank_exit_need>0时有效)
    hold_rps_streak = {}   # 持仓RPS20<阈值连续天数(hold_rps时有效)
    if init_state:
        holding = init_state.get('holding')
        pending = init_state.get('pending')
        equity = init_state.get('equity', 1.0)
        hold_rps_streak = dict(init_state.get('holdRpsStreak') or {})
    rank_exits = []        # 因排名连续跌出前3而触发的卖出记录
    switch_exits = []      # 因"当日买入候选≠当前持仓"信号切换而触发的卖出记录(switch_signal时有效)

    def _run10(code, i):
        """前10日涨幅 = 第i日收盘 / 第i-10日收盘 - 1 (固定10交易日窗口)。
        用全池交易日轴 snapshots, 与前端/实时信号展示口径一致。"""
        if i < 10:
            return None
        p1 = snapshots[i]['px'].get(code)
        p0 = snapshots[i - 10]['px'].get(code)
        if p0 and p1 and p0 > 0:
            return round((p1 / p0 - 1) * 100, 2)
        return None

    def _streak5(code, i):
        n = 0
        for j in range(i, -1, -1):
            if code in top5[j]:
                n += 1
            else:
                break
        return n

    def _pick_candidate(i, snap, record=True):
        """当日(T日)买入候选筛选, 与现役买入信号完全同口径:
        RPS20>95 & RPS60>80 & 连续3日进RPS20前5, 趋势分降序(同分代码升序),
        溢价>5%剔除后顺延, 前10涨幅>阈值则整条作废(不顺延/不回买)。
        返回 (code, score, sig_dict) 或 None。record=False 时不写 premium_filtered/run10_blocked
        (供持仓判定"信号切换"时只读探测, 不污染明细)。"""
        if i < 2:
            return None
        qualified = []
        for c in codes:
            rv = snap['rps'].get(c, {})
            if rv.get('20', 0) > 95 and rv.get('60', 0) > 80:
                if _streak5(c, i) >= 3:
                    qualified.append((c, trend[i].get(c, 0), _streak5(c, i), rv))
        qualified.sort(key=lambda x: (-x[1], x[0]))
        for c, score, streak5, rv in qualified:
            pp = nav_premium(c, snap['date'], snap['px'].get(c))
            if pp is not None and pp > PREMIUM_THRESHOLD:
                if record:
                    premium_filtered.append({
                        'date': snap['date'], 'code': c, 'name': names.get(c, c),
                        'premium': round(pp, 2), 'score': round(score, 1)})
                continue
            r10 = _run10(c, i)
            if run10_limit > 0 and r10 is not None and r10 > run10_limit:
                if record:
                    run10_blocked.append({
                        'date': snap['date'], 'code': c, 'name': names.get(c, c),
                        'run10': r10, 'score': round(score, 1)})
                return None  # 整条信号作废, 不顺延下一名
            return (c, score, {
                'sigDate': snap['date'],
                'sigR20': rv.get('20', 0), 'sigR60': rv.get('60', 0),
                'sigR5': rv.get('5', 0), 'sigStreak5': streak5,
                'sigScore': round(score, 1), 'sigRule': '趋势分', 'sigRun10': r10,
            })
        return None

    def _check_move_exit(price_now, buy_px, peak):
        """移动退出判定: b_stage=现役三段式收盘peak退出(default); legacy=旧盘中peak回撤6%(仅对照)。
        两段只替换"回撤"这一条, 不碰MA20/排名/信号切换(由调用方 elif 链负责)。"""
        if not price_now or not peak or peak <= 0:
            return False, ''
        if exit_mode != 'b_stage':
            if (peak - price_now) / peak >= 0.06:
                return True, '回撤6%'
            return False, ''
        ret = price_now / buy_px - 1 if buy_px else 0
        gain = peak / buy_px - 1 if buy_px else 0  # 峰值浮盈: 守本/锁利分档依据(与动量引擎/实时信号/计算器统一, 2026-12-20 修正)
        dd = (peak - price_now) / peak
        if ret <= -0.08:  # 固定止损按当前收益, 三口径一致
            return True, '固定止损-8%'
        if gain < 0.05 and dd >= 0.06:
            return True, '守本6%(收盘peak)'
        if gain >= 0.05 and dd >= 0.04:
            return True, '锁利4%(收盘peak)'
        return False, ''

    for i in range(start_idx, len(snapshots)):
        snap = snapshots[i]
        date = snap['date']
        price = snap['px']
        ma = snap['ma20']
        high = snap.get('high', {})
        prev_px = snapshots[i - 1]['px'] if i > 0 else {}

        # --- 待买入单: 成交价按 buy_px_mode 取(默认T1_open=现役口径), 从避险切回 ---
        # buy_px_mode: T1_open(T+1开盘,现役) / T1_close(T+1收盘) /
        #              T1_ohlc(T+1均价(O+H+L+C)/4) / T_close(T日信号收盘,含前视,仅理论上限)
        # 只改买入价格来源, 信号判定/卖出/T+1执行时点/高开拦截阈值口径均不变。
        open_px = snap.get('open', {})
        low_px = snap.get('low', {})
        if pending and not holding:
            c = pending['code']
            if buy_px_mode == 'T1_close':
                px = price.get(c) or open_px.get(c)          # T+1当日收盘
            elif buy_px_mode == 'T1_ohlc':
                _o, _h, _l, _c = open_px.get(c), high.get(c), low_px.get(c), price.get(c)
                _v = [x for x in (_o, _h, _l, _c) if x]
                px = sum(_v) / len(_v) if len(_v) == 4 else (open_px.get(c) or price.get(c))
            elif buy_px_mode == 'T_close':
                # T日信号收盘价 = 执行日(i)的前一交易日收盘; 含前视,仅理论上限
                px = (snapshots[i-1]['px'].get(c) if i > 0 else None) or open_px.get(c) or price.get(c)
            else:
                px = open_px.get(c) or price.get(c)           # T1_open 现役默认
            gap_pct = 0.0
            pc = prev_px.get(c)
            if px and pc:
                gap_pct = (px / pc - 1) * 100
            skipped_gap = bool(gap_limit and gap_pct > gap_limit)
            if skipped_gap:
                skipped_gaps.append({'date': date, 'code': c, 'name': names.get(c, c),
                                     'gap': round(gap_pct, 2),
                                     'sigDate': pending['sig'].get('sigDate', '')})
            if px and not skipped_gap:
                # T_close(前视理想)档: 买入价=信号日T收盘, 成交日也必须显示T(信号日), 不能挂T+1执行日;
                # 其余档(T1_open/T1_close/T1_ohlc)仍按T+1执行日记买入日。仅改展示字段, 不动holding['i'](收益/T+1约束)。
                buy_date = (pending['sig'].get('sigDate') if buy_px_mode == 'T_close' else None) or date
                switches.append({'date': date, 'from': '现金', 'to': c,
                                 'name': names.get(c, c), 'type': '买入股票ETF'})
                t0flag = is_t0(c, names.get(c, c))
                # b_stage 档: peak 用收盘价(买入日收盘), 不用盘中high, 防插针误杀
                _init_peak = px if exit_mode == 'b_stage' else max(px, high.get(c, px))
                holding = {'code': c, 'name': names.get(c, c), 'buy': buy_date,
                           'buy_px': px, 'peak': _init_peak,
                           'i': i, 't0': t0flag, 'status': '持有中',
                           'gapPct': round(gap_pct, 2)}
                holding.update(pending['sig'])   # 把T日信号快照带入持仓记录
                rank_streak = 0  # 新持仓重新计排名连续跌出天数
                hold_rps_streak[c] = 0  # 新持仓重新计RPS走弱天数
            pending = None

        # --- 净值更新(先盯市, 再判卖出, 确保卖出当日涨跌被计入) ---
        day_eq = 0.0
        if holding:
            c = holding['code']
            px = price.get(c)
            if px:
                # 从买入价(or上一收盘)到今日收盘的盯市收益
                base = holding.get('last_px', holding['buy_px'])
                if base > 0:
                    day_eq = px / base - 1
                    holding['last_px'] = px
        # 空仓日零收益（现金）
        equity *= (1 + day_eq)

        # --- 卖出检查(用今日收盘价判定, 当日涨跌已计入上方净值) ---
        # T+1约束: A股股票ETF买入当天(T+1日)不可卖出, 次日才可; T+0品种不受限
        if holding:
            c = holding['code']
            cur_px = price.get(c)
            peak = holding['peak']
            # b_stage 档: peak 只认最高收盘价; legacy 档维持盘中high口径
            hi = cur_px if exit_mode == 'b_stage' else high.get(c, cur_px)
            if hi and hi > peak:
                holding['peak'] = peak = hi
            sell = False
            reason = ''
            # 排名连续跌出前3计数(rank_exit_need>0时): 名次>3则+1, 否则归零
            if rank_exit_need > 0 and rank_maps is not None:
                _rk = rank_maps[i].get(c, 999)
                rank_streak = rank_streak + 1 if _rk > 3 else 0
            can_sell = holding.get('t0', False) or i > holding['i']
            if can_sell:
                _mv_sell, _mv_reason = _check_move_exit(cur_px, holding['buy_px'], peak)
                if _mv_sell:
                    sell = True; reason = _mv_reason
                elif c in ma and cur_px and cur_px < ma[c]:
                    sell = True; reason = '跌破MA20'
                elif hold_rps:
                    # 70/2 候选(2026-12-22): 现役三段式→MA20 之后叠加"持仓RPS20<阈值连续N日卖出"
                    _thr, _days = hold_rps
                    _r20 = snapshots[i]['rps'].get(c, {}).get('20', 0) or 0
                    hold_rps_streak[c] = hold_rps_streak.get(c, 0) + 1 if _r20 < _thr else 0
                    if hold_rps_streak[c] >= _days:
                        sell = True; reason = f'持仓RPS20<{_thr}连续{_days}日'
                elif rank_exit_need > 0 and rank_streak >= rank_exit_need:
                    sell = True; reason = f'排名跌出前3(连续{rank_exit_need}日)'
                    rank_exits.append({'date': date, 'code': c, 'name': names.get(c, c),
                                       'rank': rank_maps[i].get(c, 999), 'streak': rank_streak})
                elif switch_signal:
                    # 信号切换(参考备用档): 当日买入候选≠当前持仓 → 收盘卖出, 当日同口径重挂买单,
                    # 次日按 buy_px_mode 成交(T_close档=卖出当日T收盘, 买卖同价、不空仓)。
                    # 现役风控(三段式/破MA20)优先, 均未触发才看信号切换; 受同一T+1约束。
                    _cand = _pick_candidate(i, snap, record=False)
                    if _cand and _cand[0] != c:
                        sell = True
                        reason = f'信号切换→{_cand[0]}'
                        switch_exits.append({'date': date, 'from': c, 'to': _cand[0],
                                             'name': names.get(c, c),
                                             'toName': names.get(_cand[0], _cand[0]),
                                             'score': round(_cand[1], 1)})
            if sell:
                ret = (cur_px / holding['buy_px'] - 1) * 100
                holding.update({'end': date, 'sell_px': cur_px, 'ret': round(ret, 2),
                                'days': i - holding['i'], 'reason': reason,
                                'status': '已结束'})
                trades.append(holding)
                holding = None
                switches.append({'date': date, 'from': c, 'to': '现金',
                                 'name': names.get(c, c), 'type': '卖出转现金',
                                 'reason': reason})

        # --- 买入信号(空仓时): T日确认, 下一交易日执行 ---
        # 2026-12-19 口径统一: 与"信号切换"判定共用 _pick_candidate 闭包, 杜绝两处逻辑漂移。
        if not holding and not pending and i >= 2:
            cand = _pick_candidate(i, snap, record=True)
            if cand:
                pending = {'code': cand[0], 'sig': cand[2]}

        eq_curve.append({'date': date, 'eq': round(equity, 4),
                         'pos': holding['code'] if holding else 'CASH'})

    if holding:
        holding['status'] = '持有中'

    closed = [t for t in trades if t['status'] == '已结束']
    rets = [t['ret'] for t in closed]
    cumulative = round((equity - 1) * 100, 1)

    def calc_mdd(key):
        peak_v = 1.0; m = 0.0
        for p in eq_curve:
            peak_v = max(peak_v, p[key])
            m = min(m, p[key] / peak_v - 1)
        return round(m * 100, 1)

    avg_days = round(sum(t['days'] for t in closed) / len(closed), 1) if closed else 0
    wins = sum(1 for r in rets if r > 0)

    # 当日收盘确认、下一交易日开盘执行的待买入信号（供看板"买入信号"面板使用）
    pending_out = None
    if pending:
        sig = pending['sig']
        pending_out = {
            'code': pending['code'], 'name': names.get(pending['code'], pending['code']),
            'signalDate': sig.get('sigDate', ''), 'execRule': '下一交易日开盘买入（T+1）',
            'sigR20': sig.get('sigR20'), 'sigR60': sig.get('sigR60'),
            'sigR5': sig.get('sigR5'), 'sigStreak5': sig.get('sigStreak5'),
            'sigScore': sig.get('sigScore'), 'sigRule': sig.get('sigRule', '趋势分'),
            'gapLimit': gap_limit,
        }

    # 当日候选: 最新交易日趋势分排名与真正符合买入条件的候选(供看板"当日候选"面板)
    # 2026-12-12 口径统一: "可买"/可下单候选表 = 完整买入条件
    #   (RPS20>95 & RPS60>80 & 连续3日进RPS20前5 & 溢价≤5%), 与回测/backtest 及霸榜天数同口径。
    def _streak5(code, i):
        n = 0
        for j in range(i, -1, -1):
            if code in top5[j]:
                n += 1
            else:
                break
        return n

    def _qualified_at(i):
        r = snapshots[i]['rps']
        order = sorted(trend[i].items(), key=lambda kv: kv[1], reverse=True)
        out = []
        for c, s in order:
            rv = r.get(c, {})
            if rv.get('20', 0) > 95 and rv.get('60', 0) > 80:
                if _streak5(c, i) >= 3:
                    pp = nav_premium(c, snapshots[i]['date'], snapshots[i]['px'].get(c))
                    if pp is not None and pp > PREMIUM_THRESHOLD:
                        continue
                    out.append((c, s))
        return out

    def _cand_entry(code, score, rank):
        r = snapshots[-1]['rps'].get(code, {})
        r20, r60 = r.get('20', 0), r.get('60', 0)
        prev_rank = None
        if len(snapshots) >= 2:
            prev_order = sorted(trend[-2].items(), key=lambda kv: kv[1], reverse=True)
            prev_rank = next((k for k, (cc, _) in enumerate(prev_order, 1) if cc == code), None)
        st5 = _streak5(code, len(snapshots) - 1)
        pp = nav_premium(code, snapshots[-1]['date'], snapshots[-1]['px'].get(code))
        buy_ok = bool(r20 > 95 and r60 > 80 and st5 >= 3
                      and (pp is None or pp <= PREMIUM_THRESHOLD))
        return {
            'code': code, 'name': names.get(code, code), 'rank': rank,
            'prevRank': prev_rank, 'score': round(score, 1),
            'r20': r20, 'r60': r60,
            'buyOk': buy_ok,
            'streak5': st5,
            'inTop5': code in top5[-1],
        }

    ranked_all = sorted(trend[-1].items(), key=lambda kv: kv[1], reverse=True) if trend else []
    candidates = [_cand_entry(c, s, i) for i, (c, s) in enumerate(ranked_all[:6], 1)]
    buyable = _qualified_at(len(snapshots) - 1) if snapshots else []
    buyable_candidates = [_cand_entry(c, s, i) for i, (c, s) in enumerate(buyable[:5], 1)]

    # 昨日"真正可下单候选"榜首今日去向: 供看板"明日候选"面板标记掉队/蝉联
    # 口径=完整买入条件(同 _qualified_at), 与 buyableCandidates 一致。
    # 若昨日无合格候选 -> nonePrev=True, 前端显示"昨日无合格榜首 → 今日新晋"。
    prev_top1 = None
    if len(trend) >= 2 and len(snapshots) >= 2:
        bl_prev = _qualified_at(len(snapshots) - 2)
        bl_cur = buyable
        prev_date = snapshots[-2]['date']
        cur_date = snapshots[-1]['date']
        if bl_prev:
            pc, ps = bl_prev[0]
            cur_rank = next((i for i, (cc, _) in enumerate(bl_cur, 1) if cc == pc), None)
            cur_score = trend[-1].get(pc)
            prev_top1 = {
                'code': pc, 'name': names.get(pc, pc),
                'prevDate': prev_date, 'curDate': cur_date,
                'prevScore': round(ps, 1),
                'curRank': cur_rank,                       # 今日可下单榜名次, None=已不满足/掉队
                'curScore': round(cur_score, 1) if cur_score is not None else None,
                'status': ('out' if cur_rank is None else
                           'hold' if cur_rank == 1 else 'dropped'),
            }
        else:
            ct = bl_cur[0] if bl_cur else None
            prev_top1 = {
                'code': None, 'nonePrev': True,
                'prevDate': prev_date, 'curDate': cur_date,
                'curTop': ({'code': ct[0], 'name': names.get(ct[0], ct[0]),
                            'score': round(ct[1], 1)} if ct else None),
                'status': 'none',
            }

    result = {
        'cumulative': cumulative, 'equity': round(equity, 3),
        'maxDrawdown': calc_mdd('eq'),
        'avgDays': avg_days,
        'rounds': len(trades), 'wins': wins,
        'winRate': round(wins / len(rets) * 100, 1) if rets else 0,
        'curve': eq_curve,
        'trades': list(reversed(trades)),
        'switches': list(reversed(switches))[:30],
        'switchCount': len(switches),
        'holding': holding,
        'pending': pending_out,
        'candidates': candidates,
        'buyableCandidates': buyable_candidates,
        'prevTop1': prev_top1,
        'candidateDate': snapshots[-1]['date'] if snapshots else '',
        'inCash': holding is None,
        'lastDate': snapshots[-1]['date'] if snapshots else '',
        'buyRule': ('RPS20>95，RPS60>80，且连续3个交易日进入RPS20前5；多只合格时按趋势分最高选取（原站口径）；'
                    '信号日溢价>5%剔除后顺延下一名' +
                    ('；选中候选前10日涨幅>%g%%则整条信号作废、保持空仓（不顺延、不当日回买）' % run10_limit if run10_limit > 0 else '')),
        'sellRule': (('固定止损-8% / 浮盈<5%收盘peak回撤6%守本 / 浮盈≥5%收盘peak回撤4%锁利(三段式)任一触发即退出；'
                      if exit_mode == 'b_stage' else '回撤6%或跌破20日均线任一触发即退出；')
                     + (f'或趋势分全池排名连续{rank_exit_need}日跌出前3即卖出换可下单第一；' if rank_exit_need > 0 else '')
                     + (f'或持仓RPS20<{hold_rps[0]}连续{hold_rps[1]}日卖出(70/2候选,未上线)；' if hold_rps else '')
                     + '空仓期持币观望'),
        'selectRule': '趋势分 = RPS20×连续(RPS20≥90)天数 + RPS20×连续前10天数×0.5',
        'gapLimit': gap_limit,
        'exitMode': exit_mode,
        'buyPxMode': buy_px_mode,
        'buyPxLabel': {'T1_open': 'T+1开盘价', 'T1_close': 'T+1收盘价',
                       'T1_ohlc': 'T+1均价', 'T_close': 'T日收盘价(前视理想)'}.get(buy_px_mode, buy_px_mode),
        'skippedGaps': list(reversed(skipped_gaps)),
        'premiumThreshold': PREMIUM_THRESHOLD,
        'premiumFiltered': list(reversed(premium_filtered)),
        'run10Limit': run10_limit,
        'run10Blocked': list(reversed(run10_blocked)),
        'run10BlockedCount': len(run10_blocked),
        'rankExitNeed': rank_exit_need,
        'rankExits': list(reversed(rank_exits)),
        'rankExitCount': len(rank_exits),
        'switchSignal': switch_signal,
        'switchExits': list(reversed(switch_exits)),
        'switchExitCount': len(switch_exits),
        'holdRps': list(hold_rps) if hold_rps else None,
        'holdRpsStreak': dict(hold_rps_streak),
    }
    if save:
        json.dump(result, open(out_path, 'w', encoding='utf-8'), ensure_ascii=False)
    return result


def build_eqweight(snapshots):
    """ETF 池等权净值: 每日对池内所有有效 ETF 收益取算术平均, 逐日累乘"""
    eq = 1.0
    curve = [{'date': snapshots[0]['date'], 'eq': 1.0}] if snapshots else []
    for i in range(1, len(snapshots)):
        p0 = snapshots[i-1]['px']; p1 = snapshots[i]['px']
        common = set(p0) & set(p1)
        rs = [(p1[c] / p0[c] - 1) for c in common if p0[c] > 0 and p1[c] > 0]
        if rs:
            eq *= (1 + sum(rs) / len(rs))
        curve.append({'date': snapshots[i]['date'], 'eq': round(eq, 4)})
    result = {'curve': curve, 'count': len(curve)}
    json.dump(result, open(EQWEIGHT_CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
    return result


PORTFOLIO_CACHE = os.path.join(DATA, 'portfolio_cache.json')


def build_portfolio_backtest(snapshots, names, trend_data=None):
    """持仓组合回测: 主线前三方向各选趋势分最高ETF, 持有5/10/20日
    选股口径与主轮动策略一致=趋势分, 不再用 RPS20+RPS10+RPS5 求和"""
    from collections import Counter
    if trend_data is None:
        trend_data = precompute_trend(snapshots)
    _, _, _, trend = trend_data
    results = []
    for hold in (5, 10, 20):
        wins = 0
        samples = []
        for i, snap in enumerate(snapshots[:-hold]):
            # 当日主线: RPS20前12按主题聚合取前三
            top12 = sorted(snap['rps'].items(),
                           key=lambda kv: kv[1].get('20', 0), reverse=True)[:12]
            theme_cnt = Counter()
            theme_best = {}
            for c, rv in top12:
                t = classify_theme(names.get(c, c))
                theme_cnt[t] += 1
                score = trend[i].get(c, 0)
                if t not in theme_best or score > theme_best[t][1]:
                    theme_best[t] = (c, score)
            mains = [t for t, _ in theme_cnt.most_common(3)]
            picks = [{'code': theme_best[t][0], 'name': names.get(theme_best[t][0], theme_best[t][0]),
                      'theme': t, 'rps20': snap['rps'][theme_best[t][0]].get('20', 0),
                      'trend': round(theme_best[t][1], 1)}
                     for t in mains if t in theme_best]
            if not picks:
                continue
            # 持有期收益: 各ETF等权
            rets = []
            end_px = snapshots[i + hold]['px']
            for p in picks:
                b = snap['px'].get(p['code'])
                e = end_px.get(p['code'])
                if b and e:
                    rets.append((e / b - 1) * 100)
            if rets:
                avg = sum(rets) / len(rets)
                samples.append({'date': snap['date'], 'end': snapshots[i + hold]['date'],
                                'ret': round(avg, 2), 'picks': picks})
                if avg > 0:
                    wins += 1
        if samples:
            avg_ret = sum(s['ret'] for s in samples) / len(samples)
            results.append({
                'holdDays': hold, 'samples': len(samples),
                'winRate': round(wins / len(samples) * 100, 1),
                'avgReturn': round(avg_ret, 2),
                'best': max(samples, key=lambda s: s['ret']),
                'worst': min(samples, key=lambda s: s['ret']),
                'recent': list(reversed(samples))[:8],
            })
    json.dump(results, open(PORTFOLIO_CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
    return results


def classify_theme(name):
    rules = [
        ('医药', ['创新药','生物','医药','医疗','疫苗','中药','健康']),
        ('半导体', ['半导体','芯片','集成电路','存储']),
        ('科创成长', ['科创创业','科创50','科创100','双创','科创板','科创AI']),
        ('人工智能', ['人工智能','AI','机器人','大数据','云计算','软件','游戏','传媒']),
        ('通信', ['通信','5G','光模块','卫星','北斗']),
        ('消费', ['消费','食品','饮料','白酒','酒','家电','旅游','零售','农业']),
        ('黄金', ['黄金','贵金属']),
        ('红利', ['红利','低波','价值','股息','央企','国企']),
        ('港股', ['港股','恒生','H股','香港']),
        ('海外', ['纳指','标普','纳斯达克','道琼斯','日经','德国','法国','亚太']),
        ('新能源', ['新能源','光伏','锂电','电池','储能','风电','电网']),
        ('军工', ['军工','国防','航天','航空']),
        ('金融', ['证券','券商','银行','保险','金融']),
        ('地产基建', ['地产','房地产','基建','建材','钢铁']),
        ('汽车', ['汽车','智能驾驶']),
        ('化工', ['化工','化学','氟','有色','稀土','商品','原油','油气','能源']),
        ('债券', ['债券','国债','可转债']),
    ]
    for t, kws in rules:
        for kw in kws:
            if kw in name:
                return t
    return '其他'


def main():
    force = '--force' in sys.argv
    codes = json.load(open(CODES_JSON, encoding='utf-8'))
    print('=== 引擎 v2: 长历史 / 回测 / 归档 ===')
    kl, live_patched = load_long_klines(codes, force)
    # 名称
    sys.path.insert(0, BASE)
    from build_rps import fetch_names
    names = fetch_names(codes)

    force_rps = '--rps' in sys.argv or '--force' in sys.argv
    snaps = load_snapshots()
    # 检测快照是否落后于K线最新日期(日常增量更新需重算)
    kl_latest = max((x['d'] for k in kl.values() for x in k[-1:]), default='')
    snap_latest = snaps[-1].get('date', '') if snaps else ''
    stale = bool(kl_latest and snap_latest and kl_latest > snap_latest)
    if stale:
        print(f'[rps] 快照落后({snap_latest} < {kl_latest}), 触发重算')
    # 候选池变更(增删代码)时强制重算截面，避免沿用旧池的 RPS 百分位
    pool_changed = False
    if snaps:
        snap_codes = set(snaps[-1].get('rps', {}))
        kl_codes = set(c for c in codes if c in kl)
        pool_changed = snap_codes != kl_codes
        if pool_changed:
            print(f'[rps] 候选池变更(快照{len(snap_codes)}只 / 当前{len(kl_codes)}只), 触发重算')
    if force_rps or not snaps or len(snaps) < 100 or stale or pool_changed or live_patched:
        snaps = calc_daily_rps(kl, codes)

    trend_data = precompute_trend(snaps)  # 轮动/组合共用, 避免重复计算
    RUN10_LIMIT = 15.0  # 2026-12-12 用户拍板: 两版都叠加"前10日涨幅>15%拦截"
    # 基准版(现役B节奏) + run10拦截
    replay = build_replay(snaps, names, codes, trend_data=trend_data, run10_limit=RUN10_LIMIT)
    print(f'[replay] {len(snaps)}日 | {replay["rounds"]}轮 | 累计{replay["cumulative"]}% | '
          f'净值{replay["equity"]} | 回撤{replay["maxDrawdown"]}% | 平均{replay["avgDays"]}天 | '
          f'run10拦截{replay["run10BlockedCount"]}次')
    # 高开过滤版: 买入日高开>GAP_LIMIT% 放弃信号 + run10拦截
    replay_gap = build_replay(snaps, names, codes, gap_limit=GAP_LIMIT, trend_data=trend_data,
                              run10_limit=RUN10_LIMIT)
    print(f'[replay-gap>{GAP_LIMIT}%] {replay_gap["rounds"]}轮 | 累计{replay_gap["cumulative"]}% | '
          f'回撤{replay_gap["maxDrawdown"]}% | 规避高开{len(replay_gap["skippedGaps"])}次 | '
          f'run10拦截{replay_gap["run10BlockedCount"]}次')
    # 基准+T日收盘(前视理想)+70/2档: 2026-12-22 用户拍板, 把原 T日收盘档直接替换为叠加
    # "持仓RPS20<70连续2日卖出"的版本。买入价=信号日(T日)收盘价, 含前视、不可实盘, 仅理论参考。
    # 口径断点: 原无70/2版 197.9%(近两年) / 371.8%(全历史), 与 README/速查表旧数字不再追溯;
    # 新口径见 results_compare_70_2/REPORT.md 与 results_compare_70_2_fullhist/REPORT.md。
    HOLD_702 = (70, 2)
    replay_tclose = build_replay(snaps, names, codes, trend_data=trend_data,
                                 run10_limit=RUN10_LIMIT, buy_px_mode='T_close',
                                 hold_rps=HOLD_702)
    print(f'[replay-tclose+70/2 前视理想] {replay_tclose["rounds"]}轮 | 累计{replay_tclose["cumulative"]}% | '
          f'回撤{replay_tclose["maxDrawdown"]}% | T日收盘买(前视) + 持仓RPS20<70连续2日卖')
    # 70/2 候选副标签缓存: 与 orig / gap 同源, 仅多一条 70/2 卖出, 供看板"轮动明细"日常观察,
    # 未上线、现役主档仍为无70/2的 replay_cache / replay_gap_cache。
    replay_orig_702 = build_replay(snaps, names, codes, trend_data=trend_data,
                                   run10_limit=RUN10_LIMIT, hold_rps=HOLD_702)
    replay_gap_702 = build_replay(snaps, names, codes, gap_limit=GAP_LIMIT, trend_data=trend_data,
                                  run10_limit=RUN10_LIMIT, hold_rps=HOLD_702)
    print(f'[replay-orig+70/2 候选] {replay_orig_702["rounds"]}轮 | 累计{replay_orig_702["cumulative"]}% | '
          f'回撤{replay_orig_702["maxDrawdown"]}%')
    print(f'[replay-gap+70/2 候选] {replay_gap_702["rounds"]}轮 | 累计{replay_gap_702["cumulative"]}% | '
          f'回撤{replay_gap_702["maxDrawdown"]}%')
    # 基准+T日收盘+信号换仓(前视理想)档: 在T_close档基础上叠加"信号切换"——
    # 每个交易日收盘算当日买入候选, 候选代码≠持仓即卖出(现役三段式风控/破MA20优先),
    # 当日同价换入(T收盘), 无新信号且未触发风控则继续持有。含前视、仅理论上限参考、不可实盘。
    replay_switch = build_replay(snaps, names, codes, trend_data=trend_data,
                                 run10_limit=RUN10_LIMIT, buy_px_mode='T_close',
                                 switch_signal=True)
    print(f'[replay-switch 前视理想+信号换仓] {replay_switch["rounds"]}轮 | 累计{replay_switch["cumulative"]}% | '
          f'回撤{replay_switch["maxDrawdown"]}% | 信号切换{replay_switch["switchExitCount"]}次 | T日收盘买(前视)')
    # ETF 池等权净值曲线, 注入四版供对比
    eqw = build_eqweight(snaps)
    for rp, path in [(replay, REPLAY_CACHE), (replay_gap, REPLAY_GAP_CACHE),
                     (replay_tclose, REPLAY_TCLOSE_CACHE),
                     (replay_switch, REPLAY_SWITCH_CACHE),
                     (replay_orig_702, REPLAY_ORIG_702_CACHE),
                     (replay_gap_702, REPLAY_GAP_702_CACHE)]:
        rp['eqWeight'] = eqw['curve']
        json.dump(rp, open(path, 'w', encoding='utf-8'), ensure_ascii=False)
    print(f'[eqweight] {eqw["count"]}日 | 期末净值{eqw["curve"][-1]["eq"]}')
    portfolio = build_portfolio_backtest(snaps, names, trend_data=trend_data)
    for p in portfolio:
        print(f'[portfolio] 持有{p["holdDays"]}日 | 样本{p["samples"]} | 胜率{p["winRate"]}% | 平均{p["avgReturn"]}%')
    print(f'[done] 缓存: {LONG_CACHE}, {HIST_RPS}, {REPLAY_CACHE}')


if __name__ == '__main__':
    main()
