# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Streaming Excel writer helpers (openpyxl write_only) with formula-injection escaping."""
from __future__ import annotations

import datetime as dt
import io
from collections.abc import Iterable, Sequence

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

DANGEROUS = ("=", "+", "-", "@", "\t", "\r", "\n", "\uff1d", "\uff0b", "\uff0d", "\uff20")
BRAND = "1565C0"


def safe(v: object) -> object:
    """Neutralise spreadsheet formula injection: text starting with = + - @ (or tab/CR) is prefixed with a quote."""
    if isinstance(v, str):
        if v.startswith(DANGEROUS):
            return "'" + v
        return v
    return v


def safe_csv(v: object) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s.startswith(DANGEROUS) else s


def write_xlsx(title: str, subtitle: str, columns: Sequence[tuple[str, int]], rows: Iterable[Sequence[object]],
               sheet: str = "Report", number_formats: dict[int, str] | None = None) -> bytes:
    wb = Workbook(write_only=True)
    ws = wb.create_sheet(sheet[:31])
    for i, (_h, w) in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A5"
    t = WriteOnlyCell(ws, value=safe(title))
    t.font = Font(bold=True, size=14, color=BRAND)
    ws.append([t])
    st = WriteOnlyCell(ws, value=safe(subtitle))
    st.font = Font(size=10, color="5B6B7F")
    ws.append([st])
    ws.append([])
    hdr_font = Font(bold=True, color="FFFFFF")
    hdr_fill = PatternFill("solid", fgColor=BRAND)
    hdr = []
    for h, _w in columns:
        c = WriteOnlyCell(ws, value=h)
        c.font, c.fill = hdr_font, hdr_fill
        c.alignment = Alignment(vertical="center")
        hdr.append(c)
    ws.append(hdr)
    n = 0
    fmts = number_formats or {}
    for row in rows:
        out = []
        for i, v in enumerate(row):
            if isinstance(v, dt.datetime):
                v = v.replace(tzinfo=None)
            if i in fmts and v not in (None, ""):
                c = WriteOnlyCell(ws, value=safe(v))
                c.number_format = fmts[i]
                out.append(c)
            else:
                out.append(safe(v))
        ws.append(out)
        n += 1
    last_col = get_column_letter(len(columns))
    ws.auto_filter.ref = f"A4:{last_col}{4 + max(n, 1)}"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
