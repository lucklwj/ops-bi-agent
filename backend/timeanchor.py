"""Resolve relative time phrases against a dataset anchor instead of wall clock.

The retail dataset ends on 2011-12-09; "last 12 months" must mean the twelve
months before that date, otherwise every trend question returns zero rows.
"""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta

_MONTHS = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "十一": 11,
    "十二": 12,
}


@dataclass(frozen=True)
class ResolvedRange:
    start: date
    end: date
    label: str
    relative: str


def _shift_months(anchor: date, months: int) -> date:
    month_index = anchor.month - 1 + months
    year = anchor.year + month_index // 12
    month = month_index % 12 + 1
    day = min(anchor.day, monthrange(year, month)[1])
    return date(year, month, day)


def _last_n_months(anchor: date, n: int) -> ResolvedRange:
    start = _shift_months(anchor, -(n - 1)).replace(day=1)
    end = date(anchor.year, anchor.month, monthrange(anchor.year, anchor.month)[1])
    return ResolvedRange(start, min(end, anchor), f"近{n}个月", f"近{n}个月")


def resolve_relative(text: str | None, anchor: date) -> ResolvedRange | None:
    """Best-effort parse of common Chinese relative ranges. Returns None if absent."""
    if not text:
        return None
    phrase = text.strip().replace(" ", "")

    if match := re.search(r"近(\d+)个?月", phrase) or re.search(r"最近(\d+)个?月", phrase):
        return _last_n_months(anchor, max(1, int(match.group(1))))
    if match := re.search(r"近([一二两三四五六七八九十]{1,2})个?月", phrase):
        return _last_n_months(anchor, _MONTHS.get(match.group(1), 3))
    if re.search(r"近半年|最近半年|半年", phrase):
        return _last_n_months(anchor, 6)
    if re.search(r"近一年|最近一年|近12个月|过去一年|全年", phrase):
        return _last_n_months(anchor, 12)
    if re.search(r"近(三|3)个月", phrase):
        return _last_n_months(anchor, 3)
    if re.search(r"本季度|这个季度", phrase):
        quarter_start_month = (anchor.month - 1) // 3 * 3 + 1
        return ResolvedRange(date(anchor.year, quarter_start_month, 1), anchor, "本季度", "本季度")
    if re.search(r"上季度|上个季度", phrase):
        quarter_start_month = (anchor.month - 1) // 3 * 3 + 1
        start = _shift_months(date(anchor.year, quarter_start_month, 1), -3)
        end = date(start.year, start.month + 3, 1) - timedelta(days=1) if start.month <= 9 else date(start.year + 1, start.month - 9, 1) - timedelta(days=1)
        return ResolvedRange(start, end, "上季度", "上季度")
    if re.search(r"本月|这个月", phrase):
        return ResolvedRange(anchor.replace(day=1), anchor, "本月", "本月")
    if re.search(r"上月|上个月", phrase):
        end = anchor.replace(day=1) - timedelta(days=1)
        return ResolvedRange(end.replace(day=1), end, "上月", "上月")
    if re.search(r"今年|年初至今", phrase):
        return ResolvedRange(date(anchor.year, 1, 1), anchor, "今年", "今年")
    if re.search(r"去年", phrase):
        return ResolvedRange(date(anchor.year - 1, 1, 1), date(anchor.year - 1, 12, 31), "去年", "去年")
    return None


def default_range(anchor: date, months: int = 12) -> ResolvedRange:
    return _last_n_months(anchor, months)


def detect_relative(text: str) -> str | None:
    """Return the matched phrase so the UI can show what was interpreted."""
    for pattern in (
        r"近\s*\d+\s*个?月",
        r"最近\s*\d+\s*个?月",
        r"近[一二两三四五六七八九十]{1,2}个?月",
        r"近半年|最近半年|半年",
        r"近一年|最近一年|过去一年|全年|近12个月",
        r"本季度|这个季度|上季度|上个季度",
        r"本月|这个月|上月|上个月",
        r"今年|去年|年初至今",
    ):
        match = re.search(pattern, text or "")
        if match:
            return match.group(0)
    return None
