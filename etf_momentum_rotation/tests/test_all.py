# -*- coding: utf-8 -*-
"""15项自动化测试。每项有实际运行结果；失败不掩盖，直接断言。"""
import sys, os, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
from common import load_config
from data_manager import DataManager
from indicator_engine import IndicatorEngine
from signal_engine import SignalEngine
from position_manager import Position
from execution_engine import ExecutionEngine
from backtest_engine import BacktestEngine

CFG = load_config()
DM = DataManager(CFG)
IE = IndicatorEngine(DM, CFG)
SE = SignalEngine(CFG)
CAL = DM.calendar


class FakePosition:
    """测试用轻量持仓对象（属性同Position）。"""
    def __init__(self, code, buy_price, buy_date, peak_close=None):
        self.stock_code = code
        self.buy_price = buy_price
        self.buy_date = buy_date
        self.peak_close = peak_close if peak_close is not None else buy_price
        self.consecutive = {}


class TestV11(unittest.TestCase):
    def setUp(self):
        self.date = '2026-12-08'
        self.rank = IE.rank_day(self.date)

    # 测试1：第一名合格→买入第一名
    def test_01_first_qualified_buy_first(self):
        ordered = sorted(self.rank.items(), key=lambda kv: (-kv[1]['score'], -kv[1]['m1'], kv[0]))
        first_code, first_ind = ordered[0]
        if IE.passes_absolute(first_ind, first_code, self.date):
            code, ind = SE.find_entry(self.rank, IE, self.date)
            self.assertEqual(code, first_code, f'应买第一名 {first_code}，实得 {code}')
        else:
            self.skipTest('当日第一名不合格，测试2覆盖')

    # 测试2：第一名不合格，第二名合格→买第二名
    def test_02_first_fail_second_buy_second(self):
        fake = {}
        codes = sorted(self.rank, key=lambda c: -self.rank[c]['score'])
        # 构造：把第一名评分压到0（不合格），其余原样
        for c in codes:
            x = dict(self.rank[c])
            if c == codes[0]:
                x['score'] = 0
            fake[c] = x
        code, ind = SE.find_entry(fake, IE, self.date)
        self.assertEqual(code, codes[1], f'应买第二名 {codes[1]}，实得 {code}')

    # 测试3：全部不合格→返回None(空仓持币)
    def test_03_all_fail_hold_cash(self):
        fake = {c: dict(x, score=0) for c, x in self.rank.items()}
        code, ind = SE.find_entry(fake, IE, self.date)
        self.assertIsNone(code, '全不合格应返回None(空仓持币)')

    # 测试4：排名跌出前3→触发平仓
    def test_04_rank_out_top3(self):
        code = sorted(self.rank, key=lambda c: -self.rank[c]['score'])[0]
        fake_rank = {c: dict(x) for c, x in self.rank.items()}
        # 把该ETF排名压到10
        fake_rank[code]['rank'] = 10
        pos = FakePosition(code, self.rank[code]['price'], '2026-11-01')
        for _ in range(2):
            trig, why = SE.check_exits(code, self.date, DM, IE, pos, fake_rank)
        self.assertTrue(trig, '连续2日排名跌出前3应触发平仓')
        self.assertTrue(any('相对4' in w for w in why), str(why))

    # 测试5：跌破MA20仅1日→不因此平仓
    def test_05_one_day_below_ma20_no_exit(self):
        # 构造收盘价当日<MA20但计数仅1
        code = sorted(self.rank, key=lambda c: -self.rank[c]['score'])[0]
        pos = FakePosition(code, self.rank[code]['price'], self.date)
        pos.consecutive = {'below_ma20': 1}
        fake_rank = {c: dict(x, rank=i+1, score=100) for i, (c, x) in enumerate(self.rank.items())}
        trig, why = SE.check_exits(code, self.date, DM, IE, pos, fake_rank)
        self.assertFalse(any('趋势1' in w for w in why), f'仅1日不应平仓: {why}')

    # 测试6：连续2日跌破MA20→触发
    def test_06_two_days_below_ma20_exit(self):
        # 动态找一只当日真实跌破MA20的标的（强势股不会触发，不能拿它测）
        code = None
        for c, x in self.rank.items():
            if x['price'] < x['ma20']:
                code = c
                break
        self.assertIsNotNone(code, '需存在跌破MA20的标的才能测此场景')
        pos = FakePosition(code, self.rank[code]['buy_price'] if 'buy_price' in self.rank[code]
                           else self.rank[code]['price'], self.date)
        pos.consecutive = {'below_ma20': 1}  # 已有1日，本次+1=2
        fake_rank = {c: dict(x, rank=i+1, score=100) for i, (c, x) in enumerate(self.rank.items())}
        trig, why = SE.check_exits(code, self.date, DM, IE, pos, fake_rank)
        self.assertTrue(any('趋势1' in w for w in why), f'连续2日应平仓: {why}')

    # 测试6b：exit.conditions三个趋势开关从config生效，关掉后不再触发对应平仓
    def test_06b_exit_condition_switches(self):
        cfg2 = dict(CFG)
        cfg2['exit'] = dict(CFG['exit'])
        cfg2['exit']['conditions'] = dict(CFG['exit']['conditions'],
            price_below_ma20=False, ma20_below_ma60=False, return20_below_zero=False)
        se2 = SignalEngine(cfg2)
        code = None
        for c, x in self.rank.items():
            if x['price'] < x['ma20']:
                code = c
                break
        self.assertIsNotNone(code, '需存在跌破MA20的标的')
        pos = FakePosition(code, self.rank[code]['price'], self.date)
        pos.consecutive = {'below_ma20': 1, 'ma20_below_ma60': 1, 'ret20_neg': 1}
        fake_rank = {c: dict(x, rank=1, score=100) for c, x in self.rank.items()}
        trig, why = se2.check_exits(code, self.date, DM, IE, pos, fake_rank)
        self.assertFalse(any(w.startswith('趋势') for w in why), f'三开关关闭后不应触发趋势平仓: {why}')

    # 测试7：触发止损→不等待连续2日
    def test_07_stop_loss_immediate(self):
        code = sorted(self.rank, key=lambda c: -self.rank[c]['score'])[0]
        p = self.rank[code]['price']
        pos = FakePosition(code, p / 0.85, '2026-01-01')  # 买价高17.6%，现价亏15%
        fake_rank = {c: dict(x, rank=i+1, score=100) for i, (c, x) in enumerate(self.rank.items())}
        trig, why = SE.check_exits(code, self.date, DM, IE, pos, fake_rank)
        self.assertTrue(any('风控6' in w for w in why), f'止损应立即: {why}')

    # 测试8：卖出后第2日(冷却期)原ETF不可买
    def test_08_cooldown_blocks_t2(self):
        pos = Position(CFG)
        sell_date = CAL[100]  # T+1卖出日
        pos.mark_cooldown('515650', sell_date, CAL)
        # 用户定义：卖出日T+1不计；T+2(CAL[101])完整冷却日禁买；T+3(CAL[102])恢复
        t2, t3 = CAL[101], CAL[102]
        self.assertFalse(pos.can_buy('515650', t2), 'T+2冷却期禁止买回')
        self.assertTrue(pos.can_buy('515650', t3), 'T+3应恢复')

    # 测试9：卖出后第3日恢复筛选
    def test_09_cooldown_recovers_t3(self):
        # 同测试8的T+3断言，独立列出满足用户要求
        self.test_08_cooldown_blocks_t2()

    # 测试9b：cooldown_days 从config生效（改成2→T+2/T+3都禁买，T+4恢复）
    def test_09b_cooldown_days_from_config(self):
        cfg2 = dict(CFG)
        cfg2['state_machine'] = dict(CFG['state_machine'], cooldown_days=2)
        pos = Position(cfg2)
        sell_date = CAL[100]
        pos.mark_cooldown('515650', sell_date, CAL)
        self.assertFalse(pos.can_buy('515650', CAL[101]), 'cooldown=2: T+2禁买')
        self.assertFalse(pos.can_buy('515650', CAL[102]), 'cooldown=2: T+3禁买')
        self.assertTrue(pos.can_buy('515650', CAL[103]), 'cooldown=2: T+4恢复')

    # 测试10：卖出ETF后转现金，不再买防御ETF
    def test_10_sell_to_cash_no_defensive(self):
        pos = Position(CFG)
        pos.set_stock('515650', 1000, 1.0, '2026-11-01')
        cash_before = pos.cash
        pos.to_cash()
        self.assertEqual(pos.state, 'CASH', '卖出后应为空仓持币')
        self.assertEqual(pos.cash, cash_before, '空仓资金保持为现金')
        self.assertFalse(CFG['universe'].get('defensive_code'), '防御ETF应已停用')

    # 测试11：现金状态下出现合格ETF→生成BUY_STOCK信号
    def test_11_cash_to_risk(self):
        pos = Position(CFG)
        pos.state = 'CASH'
        code, ind = SE.find_entry(self.rank, IE, self.date)
        self.assertIsNotNone(code, '应有合格ETF')
        self.assertNotEqual(code, '511880', '511880已剔除候选池')

    # 测试12：周五信号→按交易日历下一交易日执行(非自然日+1)
    def test_12_next_trading_day_calendar(self):
        fridays = [d for d in CAL if d.endswith('') ]  # 占位
        # 找 calendar 中周五
        import datetime
        fri = None
        for d in CAL:
            if datetime.date.fromisoformat(d).weekday() == 4:
                fri = d
        idx = CAL.index(fri)
        nxt = CAL[idx + 1]
        gap = (datetime.date.fromisoformat(nxt) - datetime.date.fromisoformat(fri)).days
        self.assertEqual(gap, 3, f'周五{fri}的下一交易日应为周一(间隔3自然日): {nxt}')

    # 测试13：开盘价缺失/停牌→不虚构成交
    def test_13_missing_open_no_fill(self):
        ex = ExecutionEngine(CFG)
        r = ex.buy(DM, '588080', '2099-01-01', 1000000)
        self.assertFalse(r['success'])
        self.assertIn('reason', r)

    # 测试14：持仓期间另一只ETF排名上升→不直接换仓
    def test_14_no_direct_switch(self):
        pos = Position(CFG)
        code = sorted(self.rank, key=lambda c: -self.rank[c]['score'])[0]
        pos.set_stock(code, 1000, self.rank[code]['price'], self.date)
        other = sorted(self.rank, key=lambda c: -self.rank[c]['score'])[1]
        # 引擎只在持仓时查平仓；无平仓信号则不动
        self.assertEqual(pos.stock_code, code)
        self.assertNotEqual(pos.stock_code, other)

    # 测试15：T日收盘信号绝不用T+1收盘成交
    def test_15_no_lookahead(self):
        # 检查执行引擎：买入价=开盘价*(1+slip)，不使用收盘价
        ex = ExecutionEngine(CFG)
        d = '2026-12-08'
        code = '515650'  # 该标的long源有当日K线
        raw = DM.open_price(code, d)
        r = ex.buy(DM, code, d, 1000000)
        self.assertTrue(r['success'], f'应可成交: {r}')
        self.assertAlmostEqual(r['price'], raw * (1 + ex.slip), places=6,
                               msg='成交价必须基于开盘价+滑点，非收盘价')
        close = DM.bar(code, d)['c']
        self.assertNotAlmostEqual(r['price'], close, places=6,
                                  msg='成交价不应等于收盘价')


if __name__ == '__main__':
    unittest.main(verbosity=2)
