"""JSON helpers that never emit non-finite floats.

JSON has no Infinity/NaN: Starlette refuses to serialize them and clients
may choke. Any non-finite float (inf/-inf/nan) is stored as ``null``.
Used for every result payload persisted in SQLite (jobs, experiment runs).
"""

from __future__ import annotations

import json
import math
from typing import Any


def sanitize(obj: Any) -> Any:
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: sanitize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize(v) for v in obj]
    return obj


def dumps(obj: Any) -> str:
    return json.dumps(sanitize(obj), ensure_ascii=False, default=str)


def loads(text: str | None) -> Any:
    if text is None:
        return None
    # parse_constant catches Infinity/-Infinity/NaN literals in stored JSON
    # written before this helper existed.
    return json.loads(text, parse_constant=lambda _c: None)
