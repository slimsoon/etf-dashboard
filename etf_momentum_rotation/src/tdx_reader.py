"""通达信本地数据读取器：日线(.day) + 5分钟线(.lc5)。
纯标准库，读取本地二进制文件，毫秒级。
"""
import os
import struct

TDX_ROOT = r'D:\soft\zd_gfzq_new\vipdoc'


def _market(code):
    """6位代码 -> 市场前缀。"""
    c = str(code).zfill(6)
    if c[0] in ('5', '6', '9'):
        return 'sh'
    return 'sz'


def _tdx_date(x):
    """通达信lc5日期编码 -> YYYYMMDD。date = (year-2004)*2048 + month*100 + day
    实测该券商版基准为2004(非通用1990)，用末日20261209反推校准。"""
    try:
        y = x // 2048 + 2004
        rem = x % 2048
        m = rem // 100
        d = rem % 100
        if 1 <= m <= 12 and 1 <= d <= 31:
            return f'{y:04d}-{m:02d}-{d:02d}'
    except Exception:
        pass
    return None


def read_day(code):
    """日线: date(int) + o/h/l/c(int x100) + amount(float) + vol(int) + r(int) = 32B"""
    c = str(code).zfill(6)
    mk = _market(c)
    path = os.path.join(TDX_ROOT, mk, 'lday', f'{mk}{c}.day')
    if not os.path.exists(path):
        return []
    buf = open(path, 'rb').read()
    n = len(buf) // 32
    out = []
    for i in range(n):
        try:
            d, o, h, l, cl, amt, vol, r = struct.unpack('<IiiiifII', buf[i*32:(i+1)*32])
            out.append({'d': f'{d:08d}', 'o': o/100, 'h': h/100,
                        'l': l/100, 'c': cl/100, 'v': float(vol)})
        except Exception:
            continue
    return out


def read_lc5(code):
    """5分钟线: date(u16) + time(u16 分钟数) + o/h/l/c(float) + amount(float) + vol(u32) + r(u32) = 32B"""
    c = str(code).zfill(6)
    mk = _market(c)
    # 该券商版分钟线在 fzline 目录（新版通达信），兼容旧版 minline
    path = os.path.join(TDX_ROOT, mk, 'fzline', f'{mk}{c}.lc5')
    if not os.path.exists(path):
        path = os.path.join(TDX_ROOT, mk, 'minline', f'{mk}{c}.lc5')
    if not os.path.exists(path):
        return []
    buf = open(path, 'rb').read()
    n = len(buf) // 32
    out = []
    for i in range(n):
        try:
            dt, tm, o, h, l, cl, amt, vol, r = struct.unpack('<HHfffffII', buf[i*32:(i+1)*32])
            date = _tdx_date(dt)
            if not date:
                continue
            # time 字段: 部分版本是分钟数(570=9:30), 部分是HHMM(930/1130)
            if tm > 2400:
                hh, mm = tm // 100, tm % 100
            else:
                hh, mm = tm // 60, tm % 60
            if not (0 <= hh <= 23 and 0 <= mm <= 59):
                continue
            out.append({'d': date, 't': f'{hh:02d}{mm:02d}',
                        'hm': hh*60+mm, 'o': o, 'h': h, 'l': l, 'c': cl, 'v': float(vol)})
        except Exception:
            continue
    return out


def has_lc5(code):
    c = str(code).zfill(6)
    mk = _market(c)
    return (os.path.exists(os.path.join(TDX_ROOT, mk, 'fzline', f'{mk}{c}.lc5')) or
            os.path.exists(os.path.join(TDX_ROOT, mk, 'minline', f'{mk}{c}.lc5')))


if __name__ == '__main__':
    import sys
    code = sys.argv[1] if len(sys.argv) > 1 else '512690'
    day = read_day(code)
    print(f'[{code}] 日线 {len(day)}条', day[0] if day else None, '~', day[-1] if day else None)
    lc = read_lc5(code)
    print(f'[{code}] 5分钟 {len(lc)}条', lc[0] if lc else None, '~', lc[-1] if lc else None)
    if lc:
        for hm in ['1130', '1430', '1450', '1500']:
            # 取最新交易日
            last_d = lc[-1]['d']
            hit = [r for r in lc if r['d'] == last_d and r['t'] == hm]
            print(f'  {last_d} {hm}:', hit[0]['c'] if hit else 'NONE')
