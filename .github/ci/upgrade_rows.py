"""One neutral row in a table that a DeepSteam service created (upgrade tests only)."""
from __future__ import annotations

import time


def insert(db, table: str, values: dict) -> None:
    """One row with the given values; other required columns get neutral values."""
    columns = db.execute(f'PRAGMA table_info("{table}")').fetchall()
    row = dict(values)
    for _cid, name, kind, notnull, default, primary in columns:
        if name in row or not notnull or default is not None or (primary and "INT" in (kind or "").upper()):
            continue
        upper = (kind or "").upper()
        row[name] = 0 if "INT" in upper else time.time() if "REAL" in upper else ""
    names = list(row)
    db.execute(f'INSERT INTO "{table}" ({", ".join(chr(34) + n + chr(34) for n in names)}) '
               f'VALUES ({", ".join("?" for _ in names)})', [row[n] for n in names])
