# -*- coding: utf-8 -*-
"""交叉核对候选池 ETF 代码-名称：腾讯 + 新浪 双源比对。
输出 data/etf_names_verified.json 与控制台核对报告。
"""
import json, re, sys, time, urllib.request, urllib.error

BASE = __file__.rsplit('\\', 1)[0].rsplit('/', 1)[0]
CODES = json.load(open(BASE + '/data/codes.json', encoding='utf-8'))
PROXY = 'http://127.0.0.1:7890'
# 已用基金公司公告核实的同义简称（非错配）
KNOWN_SYNONYMS = {'159691'}  # 港股红利ETF工银 == 高股息HK（中证港股通高股息精选指数）


def fetch(url, encoding='gbk', referer=None, retries=3):
    last = None
    for k in range(retries):
        try:
            req = urllib.request.Request(url)
            req.add_header('User-Agent', 'Mozilla/5.0')
            if referer:
                req.add_header('Referer', referer)
            # 先直连，失败再走代理
            opener = urllib.request.build_opener()
            if k >= 1:
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({'http': PROXY, 'https': PROXY}))
            with opener.open(req, timeout=20) as r:
                return r.read().decode(encoding, errors='ignore')
        except Exception as e:
            last = e
            time.sleep(1)
    raise last


def tencent_names(codes):
    out = {}
    syms = [('sh' if c[0] == '5' else 'sz') + c for c in codes]
    for i in range(0, len(syms), 70):
        batch = syms[i:i + 70]
        raw = fetch('https://qt.gtimg.cn/q=' + ','.join(batch))
        for line in raw.strip().split(';'):
            if '=' not in line:
                continue
            parts = line.split('=', 1)[1].strip().strip('"').split('~')
            if len(parts) > 2 and re.fullmatch(r'\d{6}', parts[2]):
                out[parts[2]] = parts[1].strip()
    return out


def sina_names(codes):
    out = {}
    syms = [('sh' if c[0] == '5' else 'sz') + c for c in codes]
    for i in range(0, len(syms), 70):
        batch = syms[i:i + 70]
        raw = fetch('https://hq.sinajs.cn/list=' + ','.join(batch),
                    referer='https://finance.sina.com.cn')
        for line in raw.strip().split(';'):
            m = re.search(r'hq_str_(?:sh|sz)(\d{6})="([^"]*)"', line)
            if m and m.group(2).strip():
                out[m.group(1)] = m.group(2).split(',')[0].strip()
    return out


def norm(s):
    """归一化：去空格、扩位简称常见后缀差异不算错，仅用于比对"""
    return re.sub(r'[\s ]+', '', s or '')


def keywords(s):
    """提取中文2-gram + 完整英文/数字token，用于语义重合判断"""
    s = norm(s)
    toks = set()
    for chunk in re.findall(r'[\u4e00-\u9fff]+', s):
        toks.add(chunk)
        for i in range(len(chunk) - 1):
            toks.add(chunk[i:i + 2])
    for t in re.findall(r'[A-Za-z0-9]{2,}', s):
        toks.add(t.lower())
    return toks


def semantic_overlap(a, b):
    """返回共有关键词；非空=同一只ETF的简称/全称差异"""
    return sorted(keywords(a) & keywords(b))


def main():
    print('候选池', len(CODES), '只')
    try:
        tx = tencent_names(CODES)
        print('腾讯返回', len(tx))
    except Exception as e:
        print('腾讯失败:', e)
        tx = {}
    try:
        sn = sina_names(CODES)
        print('新浪返回', len(sn))
    except Exception as e:
        print('新浪失败:', e)
        sn = {}

    rows, mismatch, missing, suspicious = [], [], [], []
    for c in CODES:
        a, b = tx.get(c, ''), sn.get(c, '')
        same = bool(a and b and norm(a) == norm(b))
        overlap = semantic_overlap(a, b) if a and b else []
        verdict = 'exact' if same else ('style' if (overlap or c in KNOWN_SYNONYMS) else 'CONFLICT')
        rows.append({'code': c, 'tencent': a, 'sina': b,
                     'match': same, 'overlap': overlap, 'verdict': verdict})
        if not a or not b:
            missing.append({'code': c, 'tencent': a, 'sina': b})
        elif not same:
            mismatch.append({'code': c, 'tencent': a, 'sina': b,
                             'overlap': overlap, 'verdict': verdict})
        # 标记：名称含债券/货币但代码段为 15/16 (深市股票ETF段)，或含证券但代码 51
        nm = a or b
        if re.search(r'债|货币', nm) and c[:2] in ('15', '16'):
            suspicious.append({'code': c, 'name': nm, 'reason': '深市15/16段通常是股票ETF，名称含债/货币需人工确认'})

    exact = sum(1 for r in rows if r['verdict'] == 'exact')
    style = sum(1 for r in rows if r['verdict'] == 'style')
    conflict = [r for r in rows if r['verdict'] == 'CONFLICT']
    print('\n=== 完全一致', exact, '| 简称风格差异(语义重合)', style,
          '| 语义冲突', len(conflict), '| 总数', len(rows), '===')
    if conflict:
        print('\n######## 语义冲突（需人工核实）########')
        for x in conflict:
            print(' ', x['code'], x['tencent'], '|', x['sina'])
    print('\n=== 缺失 ===')
    for x in missing:
        print(' ', x)
    print('\n=== 名称不一致 ===')
    for x in mismatch:
        print(' ', x)
    print('\n=== 可疑分类（名称含债/货币但代码为深市15/16） ===')
    for x in suspicious:
        print(' ', x)
    print('\n=== 全部对照表 ===')
    for r in rows:
        print(' ', r['code'], r['tencent'], '|', r['sina'], '' if r['match'] else '  <<< 不一致')

    # 关键代码点名核对
    for c in ['513090', '511880', '513750', '515880', '513310', '159206']:
        r = next((x for x in rows if x['code'] == c), None)
        print('\nKEY', c, r)

    verified = {'source': 'tencent+sina', 'date': time.strftime('%Y-%m-%d'),
                'total': len(rows), 'matched': sum(1 for r in rows if r['match']),
                'missing': missing, 'mismatch': mismatch, 'suspicious': suspicious,
                'rows': rows}
    json.dump(verified, open(BASE + '/data/etf_names_verified.json', 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print('\nsaved data/etf_names_verified.json')


if __name__ == '__main__':
    main()
