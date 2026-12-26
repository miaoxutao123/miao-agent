import csv
import io
import re
from datetime import datetime

_DT_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}$')
_PWR_RE = re.compile(r'^[0-9]+$')


def parse(text):
    if not isinstance(text, str):
        raise ValueError('expected CSV text')
    if text.startswith('\ufeff'):
        text = text[1:]
    try:
        reader = csv.reader(io.StringIO(text), strict=True)
        rows = list(reader)
    except csv.Error:
        raise ValueError('invalid CSV')
    if not rows or rows[0] != ['device', 'start', 'end', 'watts']:
        raise ValueError('invalid header')
    records = []
    for row in rows[1:]:
        if not row or all(f.strip() == '' for f in row):
            raise ValueError('empty row')
        if len(row) != 4:
            raise ValueError('wrong column count')
        dev, s_str, e_str, w_str = row
        if not dev or dev != dev.strip():
            raise ValueError('invalid device name')
        if not _DT_RE.match(s_str) or not _DT_RE.match(e_str):
            raise ValueError('invalid datetime format')
        try:
            start = datetime.strptime(s_str, '%Y-%m-%d %H:%M')
            end = datetime.strptime(e_str, '%Y-%m-%d %H:%M')
        except ValueError:
            raise ValueError('invalid datetime')
        if end <= start:
            raise ValueError('end must be after start')
        if not _PWR_RE.fullmatch(w_str):
            raise ValueError('invalid watts')
        digits = w_str.lstrip('0') or '0'
        if len(digits) > 7 or int(digits) > 1000000:
            raise ValueError('watts out of range')
        watts = int(digits)
        records.append((dev, start, end, watts))
    records.sort()
    deduped = []
    seen = set()
    for r in records:
        if r not in seen:
            seen.add(r)
            deduped.append(r)
    by_dev = {}
    for dev, start, end, watts in deduped:
        by_dev.setdefault(dev, []).append((start, end))
    for dev, intervals in by_dev.items():
        for i in range(1, len(intervals)):
            if intervals[i][0] < intervals[i - 1][1]:
                raise ValueError('overlapping intervals')
    return deduped
