#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""审计 196 池中的同主题重复 ETF，并做“去重后池”的干跑回测。
保留规则：每组保留近20日平均成交额最大的 ETF；511880 作为空仓停泊永不剔除。
本脚本不修改 codes.json / 看板，只生成审计清单与对比结果。"""
import json, os, sys, collections

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)
from engine_v2 import precompute_trend, build_replay
from experiment_universe import rebuild_snapshots

CODES = json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8'))
TURN = json.load(open(os.path.join(DATA, 'etf_turnover.json'), encoding='utf-8'))
NAMES = {r['code']: r['tencent'] for r in
         json.load(open(os.path.join(DATA, 'etf_names_verified.json'), encoding='utf-8'))['rows']}
IDX = json.load(open(os.path.join(DATA, 'fund_index.json'), encoding='utf-8'))
SAFE = '511880'

# 高置信同主题组：同市场/同资产类别/指数语义高度重叠
THEME_GROUPS = {
    'A股半导体/芯片': ['159516', '561980', '159325', '512480', '159995', '512760', '516350'],
    '科创板半导体': ['588170', '588200', '589070'],
    '港股创新药': ['159316', '159506', '159570', '513120', '513780', '520500', '520880'],
    '港股通医疗': ['159366', '520510'],
    '港股通医药': ['513200', '513700'],
    '港股科技': ['159262', '159636', '159750', '513020', '513160', '513180', '513980'],
    '港股红利低波': ['159545', '159569', '513630'],
    '港股央企红利': ['513910', '513920', '520990'],
    '港股红利高股息': ['159691', '513530', '513690'],
    '港股互联网': ['159170', '159792', '513330'],
    'A股红利低波': ['159307', '512890', '515300', '515450', '560570'],
    '机器人': ['159530', '562500'],
    '卫星': ['159206', '563230'],
    '消费电子': ['159732', '562950'],
    '通信/5G': ['159583', '515880', '515050'],
    '人工智能': ['159819', '515980'],
    '有色股票': ['159157', '159876', '512400', '516650', '512940'],
    '稀土/稀有金属': ['516150', '562800'],
    '银行': ['159887', '512800'],
    '券商': ['159692', '512000'],
    '食品饮料': ['159736', '510630', '515170'],
    '军工国防': ['512660', '512670', '512710', '159227'],
    '电池': ['159566', '159755', '159796'],
    '自由现金流': ['159201', '159399', '563390'],
    '中概互联': ['159605', '513050'],
    '创业板成长': ['159597', '159967'],
    'A股医药': ['159929', '512010'],
    'A股生物医药': ['159859', '512290'],
    '软件/计算机': ['159107', '159852', '515230', '159998'],
    '地产': ['159707', '159768', '512200'],
}

# 严格口径：跟踪指数字符串完全相同（排除“无跟踪标的”）
strict = collections.defaultdict(list)
for c in CODES:
    idx = IDX.get(c, {}).get('index')
    if idx and idx != '该基金无跟踪标的':
        strict[idx].append(c)
STRICT_GROUPS = {f'同指数:{k}': v for k, v in strict.items() if len(v) > 1}


def fmt_amt(c):
    a = TURN.get(c, {}).get('amt20', 0) / 1e8
    return f'{a:.2f}亿'


def plan(groups):
    rows = []
    drops = set()
    for theme, codes in groups.items():
        cs = [c for c in codes if c in CODES and c != SAFE]
        if len(cs) < 2:
            continue
        ranked = sorted(cs, key=lambda c: TURN.get(c, {}).get('amt20', 0), reverse=True)
        keep = ranked[0]
        drop = ranked[1:]
        drops.update(drop)
        rows.append({
            'theme': theme, 'keep': keep, 'keepName': NAMES.get(keep, keep),
            'keepAmt': fmt_amt(keep), 'keepIndex': IDX.get(keep, {}).get('index'),
            'drop': [{'code': c, 'name': NAMES.get(c, c), 'amt': fmt_amt(c),
                      'index': IDX.get(c, {}).get('index')} for c in drop],
        })
    return rows, drops


def backtest(drop_set):
    codes = [c for c in CODES if c not in drop_set]
    snaps = rebuild_snapshots(codes)
    td = precompute_trend(snaps)
    r = build_replay(snaps, NAMES, codes, save=False, trend_data=td)
    return {'pool': len(codes), 'cumulative': r['cumulative'],
            'cumulativeSafe': r['cumulativeSafe'], 'maxDrawdown': r['maxDrawdown'],
            'rounds': r['rounds'], 'winRate': r['winRate'], 'avgDays': r['avgDays']}


if __name__ == '__main__':
    base = json.load(open(os.path.join(DATA, 'replay_cache.json'), encoding='utf-8'))
    print('基准:', base['cumulative'], '%', base['rounds'], '轮', base['maxDrawdown'], '%')
    out = {'strict': {}, 'theme': {}}
    for label, groups in [('strict', STRICT_GROUPS), ('theme', THEME_GROUPS)]:
        rows, drops = plan(groups)
        res = backtest(drops)
        out[label] = {'rows': rows, 'drops': sorted(drops), 'result': res}
        print(f'\n{label}: {len(rows)}组 / 剔除{len(drops)}只 / 新池{res["pool"]}只 '
              f'-> 累计{res["cumulative"]}% MDD{res["maxDrawdown"]}% '
              f'{res["rounds"]}轮 胜率{res["winRate"]}%')
        for r in rows:
            print(f'  {r["theme"]}: 留 {r["keep"]} {r["keepName"]}({r["keepAmt"]}) | '
                  + '; '.join(f'去{d["code"]} {d["name"]}({d["amt"]})' for d in r['drop']))
    json.dump(out, open(os.path.join(DATA, 'dedupe_audit.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
