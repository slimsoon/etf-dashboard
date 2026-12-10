# -*- coding: utf-8 -*-
"""公共工具：配置加载、路径、交易日历。"""
import os, json, yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT, 'config', 'config.yaml')


def load_config(path=CONFIG_PATH):
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f)


def abs_path(rel):
    """配置里的相对路径相对本工程根目录解析。"""
    if os.path.isabs(rel):
        return rel
    return os.path.normpath(os.path.join(ROOT, rel))


def load_json(rel):
    with open(abs_path(rel), encoding='utf-8') as f:
        return json.load(f)


def build_calendar(all_bars):
    """从所有K线日期并集构建交易日历（升序）。"""
    return sorted({b['d'] for bars in all_bars.values() for b in bars})


def next_trading_day(calendar, idx):
    """交易日历下一个交易日；idx为calendar中的位置。"""
    return calendar[idx + 1] if idx + 1 < len(calendar) else None
