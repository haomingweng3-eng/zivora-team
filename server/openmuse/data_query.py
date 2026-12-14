"""One private in-memory database per calculation, populated only from declared workspace files."""
from __future__ import annotations

import asyncio
import csv
import json
import math
import re
import sqlite3
import statistics
import time
from contextlib import closing
from io import BytesIO, StringIO
from pathlib import PurePosixPath
from typing import Annotated

from pydantic import BaseModel, Field
from work_agent_sdk import ToolError, tool


class Source(BaseModel):
    path: str = Field(description="Existing workspace file (.csv, .tsv, .xlsx or JSON array of objects)")
    table: str = Field(default="data", pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,47}$")
    sheet: str = Field(default="", description="Excel worksheet, defaults to the first sheet")
    header_row: int = Field(default=1, ge=1)


class Series(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    values: list[int | float | None] = Field(min_length=1, max_length=5000)


def _describe(series):
    values = [v for v in series.values if v is not None]
    return (series.name, len(values), len(series.values) - len(values),
            statistics.mean(values) if values else None, statistics.median(values) if values else None,
            min(values, default=None), max(values, default=None),
            statistics.stdev(values) if len(values) > 1 else None)


def _rows(source, raw):
    suffix = source.path.lower().rsplit(".", 1)[-1]
    if suffix == "xlsx":
        from openpyxl import load_workbook
        book = load_workbook(BytesIO(raw), read_only=True, data_only=True, keep_links=False)
        try:
            sheet = book[source.sheet] if source.sheet else book.worksheets[0]
            if (sheet.max_column or 0) > 256 or (sheet.max_row or 0) > 100001:
                raise ValueError("Select a smaller worksheet.")
            yield from sheet.iter_rows(min_row=source.header_row, values_only=True)
        finally:
            book.close()
    elif suffix in ("csv", "tsv"):
        reader = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""),
                            delimiter="\t" if suffix == "tsv" else ",", strict=True)
        for index, row in enumerate(reader, 1):
            if row and index >= source.header_row:
                yield row
    elif suffix == "json":
        records = json.loads(raw)
        if not isinstance(records, list) or not records or not all(isinstance(r, dict) for r in records):
            raise ValueError("Expected a JSON array of records.")
        fields = list(dict.fromkeys(k for row in records for k in row))
        yield fields
        for row in records:
            yield [row.get(k) for k in fields]
    else:
        raise ValueError("Use a CSV, TSV, JSON or XLSX file.")


def _cell(value):
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if re.fullmatch(r"[+-]?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][-+]?\d+)?", text):
            if len(text) <= 15:
                return float(text) if any(s in text for s in ".Ee") else int(text)
        return value
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    if value is None or isinstance(value, (int, float)):
        return value
    return str(value)


def _statistic(reduce):
    class Aggregate:
        def __init__(self):
            self.values = []

        def step(self, x):
            if x is not None:
                if not isinstance(x, (int, float)) or not math.isfinite(x):
                    raise ValueError("Filter non-numeric data first.")
                self.values.append(x)

        def finalize(self):
            if not self.values or (len(self.values) == 1 and reduce is not statistics.median):
                return None
            return reduce(self.values)
    return Aggregate


def _allow(action, first, second, database, trigger):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and second.lower() in FUNCTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


FUNCTIONS = set("""
abs round floor ceil ceiling sqrt pow power exp ln log log10 sin cos tan pi mod
sum count avg min max total median stdev variance group_concat
iif nullif coalesce ifnull typeof length instr replace substr substring lower upper like glob
trim ltrim rtrim date time datetime strftime julianday unixepoch json_extract json_type
row_number rank dense_rank lag lead first_value last_value ntile percent_rank
""".split())


def _query(sql, inputs, series=None):
    if not sql.strip() and series and not inputs:
        return {"columns": ["series", "valid", "missing", "mean", "median", "min", "max", "sample_sd"],
                "rows": [_describe(group) for group in series], "count": len(series)}
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA trusted_schema=OFF")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 256 * 1024)
        db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 256)
        db.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 80)
        db.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 40)
        db.setlimit(sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 1024)
        tables = {}
        if series:
            db.execute("CREATE TABLE samples (series TEXT, value, position INTEGER)")
            db.executemany("INSERT INTO samples VALUES (?, ?, ?)", (
                (group.name, value, index) for group in series for index, value in enumerate(group.values, 1)
            ))
            tables["samples"] = {"rows": sum(len(group.values) for group in series),
                                 "columns": ["series", "value", "position"]}
        for source, raw in inputs:
            with closing(_rows(source, raw)) as rows:
                fields = [str(x or "").strip() for x in next(rows, ())]
                if not fields or not all(fields) or len(set(v.casefold() for v in fields)) != len(fields):
                    raise ValueError("Missing or duplicate column labels. Choose the correct header_row.")
                names = ", ".join('"' + name.replace('"', '""') + '"' for name in fields)
                db.execute(f'CREATE TABLE "{source.table}" ({names})')
                insert = f'INSERT INTO "{source.table}" VALUES ({",".join("?" for _ in fields)})'
                count = 0
                for row in rows:
                    if len(row) != len(fields):
                        raise ValueError(f"Inconsistent row width near row {count + source.header_row + 1}.")
                    if count >= 100000:
                        raise ValueError("Select at most 100,000 rows per source.")
                    db.execute(insert, [_cell(x) for x in row])
                    count += 1
                tables[source.table] = {"rows": count, "columns": fields}
        for name, fn in (("median", statistics.median), ("stdev", statistics.stdev), ("variance", statistics.variance)):
            db.create_aggregate(name, 1, _statistic(fn))
        db.execute("PRAGMA query_only=ON")
        db.set_authorizer(_allow)
        deadline = time.monotonic() + 2
        db.set_progress_handler(lambda: time.monotonic() > deadline, 2000)
        if not sql.strip():
            return {"sources": tables, "columns": [], "rows": [], "count": 0}
        cur = db.execute(sql)
        if not cur.description:
            raise ValueError("Provide a single SELECT statement.")
        fields = [d[0] for d in cur.description]
        rows = []
        size = 0
        for row in cur:
            size += len(json.dumps(row, ensure_ascii=False, allow_nan=False))
            if size > 750000 or len(rows) >= 10000:
                raise ValueError("Aggregate or limit the result to 10,000 rows and 750k characters.")
            rows.append(row)
        return {"sources": tables, "columns": fields, "rows": rows, "count": len(rows)}


async def _calculate(ctx, sql, sources, series):
    if not (sql.strip() or sources or series):
        raise ToolError("Provide series, sources or a SELECT query.", code="invalid_query")
    try:
        inputs = [(source, await ctx.workspace.files.read_file(source.path, 4 * 1024 * 1024))
                  for source in sources or []]
        return await asyncio.to_thread(_query, sql, inputs, series)
    except (ValueError, KeyError, csv.Error, OverflowError, sqlite3.Error) as err:
        raise ToolError(f"Calculation failed: {err}", code="invalid_query") from None


@tool(
    description=(
        "Calculate and verify data. For measurements in chat, supply series ONLY (null for missing) to get exact "
        "counts, mean, median, range and sample deviation per group. For tables provide sources to inspect "
        "headers, then use SQLite SELECT with joins, window functions, median(), stdev(), variance(). "
        "Empty cells are NULL. Other missing markers are text; explicitly filter them. Excel uses cached values. "
        "To attach results without retyping rows, use export_query_csv with the same inputs."
    ), requires=["workspace"], annotations={"read_only": True},
)
async def query_data(
    ctx,
    series: Annotated[list[Series] | None, Field(max_length=50)] = None,
    sources: Annotated[list[Source] | None, Field(max_length=6)] = None,
    sql: Annotated[str, Field(max_length=24000, description="Optional single SELECT on sources and/or samples(series,value,position). Omit for descriptive statistics.")] = "",
) -> str:
    result = await _calculate(ctx, sql, sources, series)
    return json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


@tool(description="Compute and attach full query results as CSV without retyping the data. Same inputs as query_data. Returns a short preview and file link.", requires=["workspace"])
async def export_query_csv(
    ctx, path: str,
    series: Annotated[list[Series] | None, Field(max_length=50)] = None,
    sources: Annotated[list[Source] | None, Field(max_length=6)] = None,
    sql: Annotated[str, Field(max_length=24000)] = "",
    revision_of: str = "",
) -> str:
    from openmuse.document_tools import save_document
    if PurePosixPath(path).suffix.lower() != ".csv" or any(s.path == path for s in sources or []):
        raise ToolError("Choose a new CSV filename.", code="invalid_path")
    result = await _calculate(ctx, sql, sources, series)
    if not result["columns"]:
        raise ToolError("Select columns to export.", code="invalid_query")
    buf = StringIO(newline="")
    writer = csv.writer(buf)
    for row in [result["columns"], *result["rows"]]:
        writer.writerow(["'" + cell if isinstance(cell, str) and cell.lstrip().startswith(("=", "+", "-", "@"))
                         else cell for cell in row])
    content = buf.getvalue()
    if len(content.encode()) > 1024 * 1024:
        raise ToolError("Aggregate or reduce the output below 1 MiB.", code="output_size")
    receipt = await save_document.function(ctx, path, content, revision_of=revision_of)
    return json.dumps({**result, "rows": result["rows"][:8], "delivery": receipt}, ensure_ascii=False)
