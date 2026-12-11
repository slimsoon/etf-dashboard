#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ETF 候选池重建工具（系统化 / 可重复 / 带审计）。

把候选池筛选规则固化到一处，隔一段时间可一键重建。默认只跑漏斗+打印审计，
不写任何现役文件；加 --apply 才落地到本地 codes.json / 动量 CSV；加 --online
再把池文件同步到 gh_upload（线上仓库本地镜像）。

用法：
  python refresh_pool.py                       # dry run：重跑漏斗，打印结果+审计
  python refresh_pool.py --apply               # 落地本地池文件（codes.json / etf_universe.csv）
  python refresh_pool.py --apply --online      # 再同步到 gh_upload

规则（用户 2026-12-11 拍板口径，唯一参数源 = RULES）：
  R1 流动性：近20日平均成交额 >= 5000万
  R2 资产类别：剔除货币 ETF（含 511880，用户明确去掉，不再现金替代）+ 债券 ETF
  R3 上市时长 >= 60 交易日（保证 RPS20/60 可算）
  R4 同指数去重：跟踪指数字符串完全相同，每组留成交额最大
  R5 主题去重：dedupe_pool.py 的 30 个人工高置信主题组，每组留成交额最大
  R6 商品期货 ETF（159980/159981/159985/501018）单独分组保留（不在快照内，显式加回）
  海外/宽基/纳指标普纳入，溢价由买入规则(>5%不买)过滤，不在此处剔除。

数据源均为已落盘缓存（当日全市场快照 + 跟踪指数 + 上市 bars + 真实20日均额）；
换池前如需刷新缓存，手动跑 fetch_pool_meta.py / fetch_pool_amt20.py 重抓。
"""
import json, os, sys, csv, shutil, collections, datetime

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)

# ==================== 规则配置（唯一参数源） ====================
RULES = {
    # 2026-12-11 用户拍板: 1亿 -> 5000万, 扩大池多样化(106 -> 113只); 其余规则不变
    'liquidity_min_amount': 5e7,
    'listing_min_bars': 60,
    'exclude_money': True,
    'exclude_bond': True,
    'dedup_same_index': True,
    'dedup_theme': True,
    'commodity_futures_separate': True,
}
MONEY_CODES = {'511880', '511990', '159001', '511660', '511700'}
BOND_KW = ['国债', '政金债', '信用债', '可转债', '公司债', '短融', '债券ETF', '债ETF']
COMMODITY_FUTURES = ['159980', '159981', '159985', '501018']

F_SNAPSHOT = os.path.join(DATA, 'etf_universe_full.json')
F_INDEX = os.path.join(DATA, 'pool_meta_index.json')
F_BARS = os.path.join(DATA, 'pool_meta_bars.json')
F_AMT20 = os.path.join(DATA, 'pool_meta_amt20.json')
F_AUDIT = os.path.join(DATA, 'pool_rebuild_audit.json')


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def load_inputs():
    uni = json.load(open(F_SNAPSHOT, encoding='utf-8'))
    idx = json.load(open(F_INDEX, encoding='utf-8'))
    bars = json.load(open(F_BARS, encoding='utf-8'))
    amt20 = json.load(open(F_AMT20, encoding='utf-8'))
    name = {r['f12']: r['f14'] for r in uni}
    return uni, idx, bars, amt20, name


def dedup(codes, groups, amt, name, label):
    cset = set(codes)
    drops, rows = set(), []
    for g, cs in groups.items():
        present = [c for c in dict.fromkeys(cs) if c in cset]
        if len(present) < 2:
            continue
        ranked = sorted(present, key=lambda c: amt.get(c, 0), reverse=True)
        keep, drop = ranked[0], ranked[1:]
        drops.update(drop)
        rows.append({'group': g, 'keep': keep, 'keepName': name.get(keep),
                     'keepAmt': round(amt.get(keep, 0) / 1e8, 2),
                     'drop': [{'code': c, 'name': name.get(c),
                               'amt': round(amt.get(c, 0) / 1e8, 2)} for c in drop]})
    out = [c for c in codes if c not in drops]
    print(f'  {label}: {len(rows)}组 剔除{len(drops)}只 -> 剩{len(out)}')
    return out, rows, drops


def rebuild():
    from dedupe_pool import THEME_GROUPS as EXISTING_THEMES
    uni, idx, bars, amt20, name = load_inputs()
    amt20_map = {c: v.get('amt20', 0) for c, v in amt20.items()}
    # 去重排序依据：快照单日成交额（与历史 candidate_pool_funnel_amt20.json 口径一致，
    # 保证系统化重建忠实复现已拍板的池；流动性筛选仍用20日均额）
    amt = {r['f12']: num(r.get('f6')) for r in uni}

    all_c = [r['f12'] for r in uni]
    print(f'0 全市场ETF: {len(all_c)}')
    funnel = [{'step': '0 全市场', 'n': len(all_c)}]

    # R1 流动性（真实20日均额）
    s1 = [c for c in all_c if amt20_map.get(c, 0) >= RULES['liquidity_min_amount']]
    print(f'1 近20日均额>=5000万: {len(s1)}')
    funnel.append({'step': '1 流动性>=5000万(20日均额)', 'n': len(s1)})

    # R2 资产类别
    def bad_asset(c):
        n = name.get(c, '')
        if RULES['exclude_money'] and c in MONEY_CODES:
            return True
        if RULES['exclude_bond'] and any(k in n for k in BOND_KW):
            return True
        return False
    s2 = [c for c in s1 if not bad_asset(c)]
    print(f'2 剔货币+债券: {len(s2)}')
    funnel.append({'step': '2 剔除货币/债券', 'n': len(s2)})

    # R3 上市时长
    s3 = [c for c in s2 if bars.get(c, {}).get('n', 0) >= RULES['listing_min_bars']]
    print(f'3 上市>=60交易日: {len(s3)}')
    funnel.append({'step': '3 上市>=60交易日', 'n': len(s3)})

    # R4 同指数去重
    strict = collections.defaultdict(list)
    for code, meta in idx.items():
        ix = meta.get('index')
        if ix and ix != '该基金无跟踪标的':
            strict[ix].append(code)
    strict_groups = {f'同指数:{k}': v for k, v in strict.items() if len(v) > 1}
    s4, rows4, _ = dedup(s3, strict_groups, amt, name, '4 同指数去重')
    funnel.append({'step': '4 同指数去重', 'n': len(s4)})

    # R5 主题去重
    s5, rows5, _ = dedup(s4, EXISTING_THEMES, amt, name, '5 主题去重(30组)')
    funnel.append({'step': '5 主题去重', 'n': len(s5)})

    # R6 商品期货单独加回
    extra = []
    if RULES['commodity_futures_separate']:
        have = set(s5)
        extra = [c for c in COMMODITY_FUTURES if c not in have]
        s5 = sorted(set(s5) | set(COMMODITY_FUTURES))
        print(f'6 商品期货单独分组加回: +{len(extra)} -> 共{len(s5)}')
    funnel.append({'step': '6 商品期货加回(最终)', 'n': len(s5)})

    audit = {
        'rebuildDate': datetime.date.today().isoformat(),
        'rules': RULES,
        'moneyCodes': sorted(MONEY_CODES),
        'commodityFutures': COMMODITY_FUTURES,
        'funnel': funnel,
        'strictGroups': rows4,
        'themeGroups': rows5,
        'commodityAdded': extra,
        'finalCodes': sorted(s5),
        'finalCount': len(s5),
        'finalList': [{'code': c, 'name': name.get(c, idx.get(c, {}).get('name', c)),
                       'amt20': round(amt.get(c, 0) / 1e8, 2),
                       'index': idx.get(c, {}).get('index')} for c in sorted(s5)],
    }
    return audit


def apply_pool(audit, online=False):
    """落地池文件：本地 codes.json + 动量 CSV；可选同步 gh_upload。"""
    codes = audit['finalCodes']
    targets = [
        (os.path.join(ROOT, 'etf_rps', 'data', 'codes.json'), 'json'),
        (os.path.join(ROOT, 'etf_momentum_rotation', 'config', 'etf_universe.csv'), 'csv'),
    ]
    if online:
        targets += [
            (os.path.join(ROOT, 'gh_upload', 'etf_rps', 'data', 'codes.json'), 'json'),
            (os.path.join(ROOT, 'gh_upload', 'etf_momentum_rotation', 'config', 'etf_universe.csv'), 'csv'),
        ]
    uni, idx, bars, amt20, name = load_inputs()
    for path, kind in targets:
        if not os.path.exists(os.path.dirname(path)):
            print(f'  跳过(目录不存在): {path}')
            continue
        if kind == 'json':
            json.dump(codes, open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        else:
            with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                w = csv.DictWriter(f, fieldnames=['code', 'name', 'is_defensive', 'note'])
                w.writeheader()
                for c in codes:
                    w.writerow({'code': c,
                                'name': name.get(c, idx.get(c, {}).get('name', c)),
                                'is_defensive': 'false', 'note': ''})
        print(f'  已写 {len(codes)} 只 -> {path}')


if __name__ == '__main__':
    args = set(sys.argv[1:])
    apply_flag = '--apply' in args
    online_flag = '--online' in args

    audit = rebuild()
    json.dump(audit, open(F_AUDIT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f'\n审计已存 {os.path.basename(F_AUDIT)}')

    cur = set(json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8')))
    new = set(audit['finalCodes'])
    print(f'\n== 与现役池对比 ==')
    print(f'现役 {len(cur)} 只 / 新池 {len(new)} 只')
    print(f'新增 {len(new - cur)}: {sorted(new - cur)}')
    print(f'移除 {len(cur - new)}: {sorted(cur - new)}')

    if apply_flag:
        print('\n== APPLY：落地池文件 ==')
        apply_pool(audit, online=online_flag)
    else:
        print('\n[dry-run] 未改任何现役文件。要落地请加 --apply（--online 同步线上）。')
