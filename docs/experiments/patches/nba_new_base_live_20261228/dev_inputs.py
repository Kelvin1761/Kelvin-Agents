"""驗收輸入先按日期篩選。預測 NPZ 只抽合資格行，日期欄只用嚟揀索引。"""
import csv
from datetime import date
from itertools import groupby
import zipfile

import numpy as np

HOLDOUT = frozenset({"2026-10-29", "2026-11-01", "2026-11-02", "2026-11-03"})
CUTOFF = "2026-12-01"


def allowed(day):
    return day < CUTOFF and day not in HOLDOUT


def feature_rows(path, days=None):
    with open(path, newline="", encoding="utf-8") as handle:
        rows = csv.reader(handle)
        header = next(rows)
        date_col = header.index("date")
        columns = ["date", "player_id", *[c for c in header if c.startswith("z_")]]
        indices = [header.index(c) for c in columns]
        return columns, [dict(zip(columns, (row[i] for i in indices))) for row in rows
                         if allowed(row[date_col]) and (days is None or row[date_col] in days)]


def parquet_dates(path, field, *, before=None, days=None, columns=None):
    import pandas as pd
    if (before is None) == (days is None):
        raise ValueError("choose historical rows before a target, or specific target days")
    filters = [(field, "<", date.fromisoformat(min(before or CUTOFF, CUTOFF)))]
    if days is not None:
        filters.append((field, "in", sorted(date.fromisoformat(d) for d in days if allowed(d))))
    return pd.read_parquet(path, engine="pyarrow", filters=filters, columns=columns)


def _npy_rows(archive, field, indices):
    """只讀一維或二維 NPY 嘅指定 rows，跳過唔用嗰段。"""
    with archive.open(f"{field}.npy") as stream:
        version = np.lib.format.read_magic(stream)
        read_header = {(1, 0): np.lib.format.read_array_header_1_0,
                       (2, 0): np.lib.format.read_array_header_2_0}.get(version)
        if read_header is None:
            raise ValueError("unsupported NPY version")
        shape, fortran, dtype = read_header(stream)
        if fortran or dtype.hasobject or len(shape) not in (1, 2):
            raise ValueError("unsupported NPY row format")
        start = stream.tell()
        width = shape[1] if len(shape) == 2 else 1
        row_bytes = width * dtype.itemsize
        out = np.empty((len(indices), *shape[1:]), dtype=dtype)
        for _, group in groupby(enumerate(indices), lambda item: item[1] - item[0]):
            batch = list(group)
            oi, ni = batch[0]
            if not 0 <= ni <= batch[-1][1] < shape[0]:
                raise ValueError("prediction row outside NPY")
            stream.seek(start + ni * row_bytes)
            data = stream.read(len(batch) * row_bytes)
            out[oi:oi + len(batch)] = np.frombuffer(data, dtype=dtype).reshape((-1, *shape[1:]))
        return out


def prediction_rows(path, fields, days):
    with zipfile.ZipFile(path) as archive:
        with archive.open("date.npy") as stream:
            dates = np.load(stream, allow_pickle=False)
        indices = [i for i, d in enumerate(dates) if allowed(str(d)) and str(d) in days]
        return {"date": dates[indices], **{f: _npy_rows(archive, f, indices) for f in ("player_id", *fields)}}
