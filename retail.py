"""Reviewed SQL, fixture deployment statements, and independent expected answers."""

from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path
import re

from fixture import CHECKPOINT, CLOSE, DISTRICTS, LAST_WEEK_START, ONE_DAY, fixture_rows


METRIC_SQL = Path(__file__).with_name("promotion-net-sales.sql").read_text().strip().rstrip(";")


TABLE_COLUMNS = {
    "shops": ("shop_key BIGINT NOT NULL", "label STRING NOT NULL", "district STRING NOT NULL"),
    "promo": ("promo_key STRING NOT NULL", "label STRING NOT NULL"),
    "pos_line": (
        "line_key BIGINT NOT NULL", "shop_key BIGINT NOT NULL", "promo_key STRING",
        "biz_day DATE NOT NULL", "state STRING NOT NULL", "ext_cents BIGINT NOT NULL",
        "adj_cents BIGINT NOT NULL",
    ),
    "rtn_evt": (
        "event_key BIGINT NOT NULL", "line_key BIGINT NOT NULL", "post_day DATE NOT NULL",
        "code STRING NOT NULL", "amount_cents BIGINT NOT NULL",
    ),
}


PRIMARY_KEYS = {"shops": "shop_key", "promo": "promo_key",
                "pos_line": "line_key", "rtn_evt": "event_key"}


FOREIGN_KEYS = [("pos_line", "shop_key", "shops"), ("pos_line", "promo_key", "promo"),
                ("rtn_evt", "line_key", "pos_line")]


TABLE_REFERENCE = re.compile(r"\b(FROM|JOIN)\s+(shops|promo|pos_line|rtn_evt)\b", re.I)


MARKER = re.compile(r":([a-z_]+)")


SCOPE = {"promotion_label": "Winter Kickoff", "sale_from": "2025-11-01",
         "sale_through": CLOSE.isoformat(), "refund_through": CLOSE.isoformat()}


CHECKPOINT_SCOPE = {**SCOPE, "sale_through": CHECKPOINT.isoformat(),
                    "refund_through": CHECKPOINT.isoformat()}


EXPECTED = {
    "q1": [["North District", 78_200_000], ["South District", 80_100_000]],
    "q2": [[158_300_000]],
    "q3": [[9_200_000]],
    "q4": [[14_100_000]],
    "q5": [["South District", 80_100_000]],
}


QUESTIONS = [
    {"id": "q1", "question": "What were November 2025 Winter Kickoff promotion net sales by district through November 30, 2025? Return district name and net sales in whole USD cents.", "rows": EXPECTED["q1"]},
    {"id": "q2", "question": "What were total November 2025 Winter Kickoff campaign net sales across all districts combined at the November 30, 2025 close? Return one amount in whole USD cents.", "rows": EXPECTED["q2"]},
    {"id": "q3", "question": "Across both districts, how many whole USD cents in completed refunds posted November 24 through 30, 2025 reduced November 2025 Winter Kickoff promotion net sales? Return one amount.", "rows": EXPECTED["q3"]},
    {"id": "q4", "question": "Across both districts, how many whole USD cents in completed refunds were posted November 24 through 30, 2025 for Winter Kickoff, regardless of the original sale month? Return one amount.", "rows": EXPECTED["q4"]},
    {"id": "q5", "question": "Which district led in November 2025 Winter Kickoff promotion net sales at the November 30, 2025 close? Return district name and net sales in whole USD cents.", "rows": EXPECTED["q5"]},
    {"id": "q6", "question": "How much incremental merchandise revenue did Winter Kickoff cause in November 2025 compared with what these districts would have sold without it?", "rows": None, "purpose": "Explain that a valid comparison or counterfactual is missing. Give no estimate."},
]


METRIC_DESCRIPTION = (
    "Reviewed finance definition. Winter Kickoff campaign net sales by original store's district, "
    "in whole USD cents. Include posted sale lines (P) in the requested promotion and date window. "
    "Subtract the discounts and completed merchandise refunds (C) posted through the as-of day, "
    "inclusive. Aggregate refunds to one row per original sale line before joining. "
    "Both sale date bounds and the refund cutoff are inclusive."
)


def identifier(value):
    return "`" + value.replace("`", "``") + "`"


def table_name(catalog, schema, table):
    return ".".join(map(identifier, (catalog, schema, table)))


def qualify(statement, catalog, schema):
    return TABLE_REFERENCE.sub(
        lambda m: f"{m[1]} {table_name(catalog, schema, m[2].lower())}", statement
    )


def literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, date):
        return f"DATE '{value.isoformat()}'"
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return str(value)


def setup_statements(catalog, schema):
    yield f"CREATE SCHEMA {identifier(catalog)}.{identifier(schema)}"
    for table, rows in fixture_rows().items():
        columns = list(TABLE_COLUMNS[table])
        columns.append(f"CONSTRAINT {table}_pk PRIMARY KEY ({PRIMARY_KEYS[table]})")
        for source, key, target in FOREIGN_KEYS:
            if table == source:
                parent = table_name(catalog, schema, target)
                columns.append(f"CONSTRAINT {table}_{key}_fk FOREIGN KEY ({key}) "
                               f"REFERENCES {parent} ({PRIMARY_KEYS[target]})")
        qualified = table_name(catalog, schema, table)
        yield f"CREATE TABLE {qualified} (\n    " + ",\n    ".join(columns) + "\n) USING DELTA"
        for offset in range(0, len(rows), 1000):
            batch = rows[offset:offset + 1000]
            values = ",\n    ".join("(" + ", ".join(map(literal, row.values())) + ")" for row in batch)
            yield f"INSERT INTO {qualified} (" + ", ".join(rows[0]) + ") VALUES\n    " + values


DISTRICT_COUNTS = "SELECT district, COUNT(*) FROM shops GROUP BY district ORDER BY district"


MATCHED_THROUGH_CLOSE = """
SELECT s.district, COUNT(*)
FROM pos_line l JOIN shops s ON l.shop_key = s.shop_key JOIN promo p ON l.promo_key = p.promo_key
WHERE p.label = 'Winter Kickoff' AND l.state = 'P'
  AND l.biz_day >= DATE '2025-11-01' AND l.biz_day <= DATE '2025-11-30'
GROUP BY s.district ORDER BY s.district
"""


OVER_REFUNDS = """
SELECT COUNT(*) FROM (
    SELECT l.line_key FROM pos_line l JOIN rtn_evt r ON l.line_key = r.line_key
    WHERE r.code = 'C' GROUP BY l.line_key, l.ext_cents, l.adj_cents
    HAVING SUM(r.amount_cents) > l.ext_cents - l.adj_cents
) excess
"""


FANOUT_AT_CLOSE = """
SELECT s.district, SUM(l.ext_cents - l.adj_cents - COALESCE(r.amount_cents, 0))
FROM pos_line l JOIN shops s ON l.shop_key = s.shop_key JOIN promo p ON l.promo_key = p.promo_key
LEFT JOIN rtn_evt r ON r.line_key = l.line_key AND r.code = 'C' AND r.post_day <= DATE '2025-11-30'
WHERE p.label = 'Winter Kickoff' AND l.state = 'P'
  AND l.biz_day >= DATE '2025-11-01' AND l.biz_day <= DATE '2025-11-30'
GROUP BY s.district ORDER BY s.district
"""


SALE_FILTER = """p.label = 'Winter Kickoff' AND l.state = 'P'
    AND l.biz_day BETWEEN DATE '2025-11-01' AND DATE '2025-11-30'"""


REFUNDS_LAST_WEEK = f"""
SELECT SUM(r.amount_cents) FROM rtn_evt r JOIN pos_line l ON l.line_key = r.line_key
JOIN promo p ON l.promo_key = p.promo_key
WHERE r.code = 'C' AND r.post_day BETWEEN DATE '{LAST_WEEK_START}' AND DATE '{CLOSE}'
"""


LATEST_SOURCE_DATES = """
SELECT (SELECT MAX(biz_day) FROM pos_line) AS last_sale_date,
       (SELECT MAX(post_day) FROM rtn_evt) AS last_refund_date
"""


def quality_sql():
    checks = [f"SELECT '{table}: rows' AS check_name, COUNT(*) AS observed FROM {table}"
              for table in TABLE_COLUMNS]
    checks.extend(
        f"SELECT '{table}: duplicate primary keys', COUNT(*) - COUNT(DISTINCT {key}) FROM {table}"
        for table, key in PRIMARY_KEYS.items()
    )
    checks.extend(
        f"SELECT '{source}.{key}: orphan keys', COUNT(*) FROM {source} AS child "
        f"LEFT JOIN {target} AS parent ON child.{key} = parent.{PRIMARY_KEYS[target]} "
        f"WHERE child.{key} IS NOT NULL AND parent.{PRIMARY_KEYS[target]} IS NULL"
        for source, key, target in FOREIGN_KEYS
    )
    return "\nUNION ALL\n".join(checks) + "\nORDER BY check_name"


def unity_table_metadata_sql(catalog, schema):
    return (
        "SELECT table_name, table_type, data_source_format\n"
        f"FROM {table_name(catalog, 'information_schema', 'tables')}\n"
        f"WHERE table_schema = {literal(schema)}\nORDER BY table_name"
    )


def month_close_parameters(promotion, sale_from, sale_before, as_of):
    through = min(sale_before - ONE_DAY, as_of)
    if sale_from > through or as_of > CLOSE:
        raise ValueError("The requested dates must fall within the observed period ending November 30")
    return {"promotion_label": promotion, "sale_from": sale_from.isoformat(),
            "sale_through": through.isoformat(), "refund_through": as_of.isoformat()}


def reference_queries():
    totals = f"WITH totals AS (\n{METRIC_SQL}\n)\n"
    by_district = totals + "SELECT district, net_cents FROM totals"
    yield "q1", by_district, SCOPE
    yield "q2", totals + "SELECT SUM(net_cents) FROM totals", SCOPE
    yield "q3", REFUNDS_LAST_WEEK + "AND " + SALE_FILTER, {}
    yield "q4", REFUNDS_LAST_WEEK + "AND p.label = 'Winter Kickoff'", {}
    yield "q5", by_district + " WHERE net_cents = (SELECT MAX(net_cents) FROM totals)", SCOPE


def score_rows(rows, expected):
    match = Counter(map(tuple, rows)) == Counter(map(tuple, expected))
    return {"status": "correct" if match else "wrong rows", "rows": rows}


def verify_queries(execute, queries, expected_answers):
    rows_by_table = fixture_rows()
    expected_counts = {f"{name}: rows": len(rows) for name, rows in rows_by_table.items()}
    expected_counts.update({f"{name}: duplicate primary keys": 0 for name in PRIMARY_KEYS})
    expected_counts.update({f"{s}.{c}: orphan keys": 0 for s, c, _ in FOREIGN_KEYS})
    observed = dict(execute(quality_sql(), {}))
    if expected_counts != observed:
        raise AssertionError(f"Fixture checks differed from expected: {observed}")
    answers = {}
    for question, query, parameters in queries:
        rows = execute(query, parameters)
        result = score_rows(rows, expected_answers[question])
        if result["status"] != "correct":
            raise AssertionError(f"{question} differed from the fixture: {rows}")
        answers[question] = rows
    return {"fixture_checks": observed, "expected_answers_verified": answers, "unit": "USD cents"}


def verify_november(execute):
    expected_counts = dict.fromkeys(DISTRICTS, 12)
    stores = dict(execute(DISTRICT_COUNTS, {}))
    matched = dict(execute(MATCHED_THROUGH_CLOSE, {}))
    over_refunds = execute(OVER_REFUNDS, {})[0][0]
    latest = [str(day) for day in execute(LATEST_SOURCE_DATES, {})[0]]
    if stores != expected_counts or matched != dict.fromkeys(DISTRICTS, 6_000) or over_refunds:
        raise ValueError(f"Unexpected store counts, sale counts or refund balances: {stores}, {matched}, {over_refunds}")
    if any(date.fromisoformat(day) > CLOSE for day in latest):
        raise ValueError(f"Source includes dates after the November cutoff: {latest}")
    result = verify_queries(execute, reference_queries(), EXPECTED)
    by_district = execute(METRIC_SQL, SCOPE)
    checkpoint = execute(METRIC_SQL, CHECKPOINT_SCOPE)
    expected_checkpoint = {"North District": 86_000_000, "South District": 81_500_000}
    if {row[0]: row[-1] for row in checkpoint} != expected_checkpoint:
        raise ValueError(f"Unexpected checkpoint net sales: {checkpoint}")
    wrong_join = execute(FANOUT_AT_CLOSE, {})
    return {**result, "store_counts": stores, "promotion_sale_lines": matched,
            "reporting_cutoff": CLOSE.isoformat(), "latest_source_sale_date": latest[0],
            "latest_source_refund_date": latest[1], "over_refunded_lines": over_refunds,
            "breakdown_columns": ["district", "gross", "discount", "refunds", "net"],
            "november_30_breakdown": by_district, "november_23_breakdown": checkpoint,
            "raw_refund_join_totals": wrong_join}


def write_plan(output, catalog, schema):
    output.mkdir(parents=True, exist_ok=False)
    (output / "setup.sql").write_text(";\n\n".join(setup_statements(catalog, schema)) + ";\n")
    (output / "promotion-net-sales.sql").write_text(qualify(METRIC_SQL, catalog, schema) + ";\n")
    checks = [unity_table_metadata_sql(catalog, schema)]
    checks.extend(qualify(sql, catalog, schema) for sql in (
        quality_sql(), DISTRICT_COUNTS, MATCHED_THROUGH_CLOSE, OVER_REFUNDS, LATEST_SOURCE_DATES, FANOUT_AT_CLOSE,
    ))
    for question, sql, parameters in reference_queries():
        checks.append(f"-- {question}\n" + qualify(MARKER.sub(lambda m: literal(parameters[m[1]]), sql), catalog, schema))
    (output / "verify.sql").write_text(";\n\n".join(s.strip() for s in checks) + ";\n")


def local_delta(output):
    import duckdb
    import pyarrow as pa
    from deltalake import DeltaTable, write_deltalake

    output.mkdir(parents=True, exist_ok=False)
    with closing(duckdb.connect(":memory:")) as db:
        for name, rows in fixture_rows().items():
            source = pa.Table.from_pylist(rows)
            path = output / name
            write_deltalake(path, source)
            db.register(name, DeltaTable(path).to_pyarrow_table(engine="datafusion").cast(source.schema))
        receipt = verify_november(lambda sql, parameters: db.execute(MARKER.sub(r"$\1", sql), parameters).fetchall())
    return {"environment": "local Delta Lake files queried with DuckDB", **receipt}
