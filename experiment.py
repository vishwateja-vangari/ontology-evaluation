"""Run the five Retail Promotion Agent comparisons with the pinned NVIDIA backend."""

from contextlib import closing
from datetime import date, timedelta
import hashlib
import json
import os
import re
from unittest.mock import patch

from retail import (
    METRIC_DESCRIPTION, METRIC_SQL, QUESTIONS, TABLE_COLUMNS,
    month_close_parameters, qualify, score_rows, table_name,
)
from warehouse import connect, run_warehouse


REVIEW = {
    "pos_line": (
        "Point of Sale Line",
        "Finance contract v1. One original merchandise sale per line_key. P is a posted "
        "sale and X is cancelled. biz_day is the original sale's business day and sets "
        "the promotion sales cohort. ext_cents is before discount and adj_cents is a "
        "positive discount to subtract. Use the original line's promotion and store. "
        "Amounts exclude tax and shipping and use USD cents. The data has no campaign "
        "counterfactual or baseline for measuring incremental lift.",
    ),
    "rtn_evt": (
        "Merchandise Refund Event",
        "Finance contract v1. A refund event links to its original POS sale line by "
        "line_key. C means completed, O means open, and V means void. Only completed "
        "refunds reduce promotion net sales. amount_cents is a positive USD cents "
        "deduction. For cohort reporting, qualify events through the as-of business day "
        "even when post_day is in a later month. Sum refunds to one row per original line "
        "before joining. For refund activity, use post_day for the reporting window.",
    ),
    "promo": (
        "Retail Promotion",
        "One retail promotion per promo_key. label is the promotion name. The original POS "
        "line records its promotion, if any. The promotion record supplies no spend, "
        "control group or counterfactual sales baseline.",
    ),
    "shops": (
        "Retail Store",
        "One physical store per shop_key. label is the store name. district is a group "
        "of stores for promotion reporting. Attribute a sale and its refunds to the original store "
        "before adding up the results for its district.",
    ),
}


COLUMNS = {
    "pos_line": {
        "line_key": ("Original Sale Line ID", "Unique across the entire POS line table."),
        "state": ("Sale Posting Status", "P means posted. X means cancelled."),
        "biz_day": ("Original Sale Business Date", "Determines cohort membership."),
        "ext_cents": ("Gross Merchandise Cents", "Extended merchandise value before discount."),
        "adj_cents": ("Promotional Discount Cents", "Positive amount to subtract from gross."),
    },
    "rtn_evt": {
        "event_key": ("Refund Event ID", "Unique ID for one merchandise refund event."),
        "post_day": ("Refund Posting Date", "Business date on which this refund event was posted."),
        "code": ("Refund Status", "C means completed, O means open, and V means void."),
        "amount_cents": ("Refund Amount Cents", "Positive merchandise refund amount."),
    },
    "promo": {
        "promo_key": ("Promotion ID", "Unique promotion identifier."),
        "label": ("Promotion Name", "Name of the promotion."),
    },
    "shops": {
        "shop_key": ("Store ID", "Unique retail store identifier."),
        "label": ("Store Name", "Name of the retail store."),
        "district": ("Store District", "Group of stores whose results can be reported together."),
    },
}


METRIC_NAME = "Promotion Net Sales"


def terms():
    from auto_ontology.dal.datasources import fetch_sorted_tables
    from auto_ontology.dal.sql_attributes import fetch_sql_attributes_by_term_id
    from auto_ontology.dal.terms import (
        fetch_column_attributes_by_term_id, get_full_term_by_id, get_term_record_for_table,
    )

    details = {}
    for table in fetch_sorted_tables():
        term = get_term_record_for_table(table["id"])
        if term:
            term_id = term["id"]
            details[table["name"]] = {
                **get_full_term_by_id(term_id),
                "column_attributes": fetch_column_attributes_by_term_id(term_id),
                "sql_attributes": fetch_sql_attributes_by_term_id(term_id),
            }
    return details


def review_catalog(database_name, expression):
    from auto_ontology.dal.terms import update_term
    from auto_ontology.server.sql_attributes.service import (
        create_sql_attribute, update_sql_attribute, validate_sql_attribute,
    )
    from auto_ontology.server.terms.service import refresh_term_embeddings, update_column_attribute

    original = terms()
    if set(original) != {"pos_line", "rtn_evt", "promo", "shops"}:
        raise RuntimeError("Compile all four fixture tables before applying the review")
    for table, (name, description) in REVIEW.items():
        term_id = original[table]["id"]
        update_term(term_id, name=name, description=description,
                    name_certified=True, description_certified=True, touch=True)
        refresh_term_embeddings(term_id, refresh_dependent_attrs=True)
        attributes = {attribute["source_column"]: attribute for attribute in original[table]["column_attributes"]}
        missing = set(COLUMNS[table]) - set(attributes)
        if missing:
            raise RuntimeError(f"Missing column attributes on {table}: {sorted(missing)}")
        for column, (column_name, column_description) in COLUMNS[table].items():
            attribute = attributes[column]
            updated = update_column_attribute(term_id, attribute["id"], name=column_name,
                                              description=column_description, certified=True, touch=True)
            if not updated or not updated.get("certified"):
                raise RuntimeError(f"Review did not persist for {table}.{column}")

    term_id = original["pos_line"]["id"]
    validate_sql_attribute(expression=expression, term_id=term_id, connector=database_name)
    stored = create_sql_attribute(name=METRIC_NAME, description=METRIC_DESCRIPTION,
                                  expression=expression, term_id=term_id, connector=database_name)
    certified = update_sql_attribute(attr_id=stored["id"], certified=True, touch=True)
    if not certified or not certified.get("certified"):
        raise RuntimeError("Promotion Net Sales certification did not persist")
    return {"terms": terms(), "metric": certified}


def format_usd(cents):
    dollars, remainder = divmod(abs(cents), 100)
    sign = "-" if cents < 0 else ""
    return f"{sign}${dollars:,}.{remainder:02d}"


def catalog_metric():
    from auto_ontology.dal.sql_attributes import find_attr_by_name, get_full_sql_attribute_by_id

    found = find_attr_by_name(METRIC_NAME, exclude_id=None)
    if not found:
        raise RuntimeError("The Promotion Net Sales SQL attribute is missing")
    metric = get_full_sql_attribute_by_id(found["id"])
    if not metric or not metric["certified"]:
        raise RuntimeError("Complete the lab review before executing the metric")
    return metric


def metric_facts(parameters, rows, as_of, group_name="store"):
    max_net = max((row["net_cents"] for row in rows), default=None)
    leaders = [row[group_name] for row in rows if row["net_cents"] == max_net]
    return {"as_of_inclusive": as_of.isoformat(),
             "parameters": parameters, "unit": "USD cents", "rows": rows, "leaders": leaders}


def ask_connector_agent(question, connector):
    from auto_ontology.retrieval.text_to_sql.react.context import ToolContext
    from auto_ontology.retrieval.text_to_sql.react.loop import run_episode
    from auto_ontology.utils.llm_invoke import get_llm_client

    ctx = ToolContext(connectors=[connector], database_name=connector.database_name,
                      information_answers=True, question=question)
    result = run_episode(get_llm_client(max_tokens=1600), ctx, question, dialect=connector.dialect)
    return {
        "sql": result.submission.sql if result.submission else "",
        "response": result.submission.response if result.submission else "",
        "reason": result.reason,
        "tool_calls": [
            {"name": call["name"], "arguments": call.get("args", {})}
            for step in result.trajectory for call in step.get("tool_calls", [])
        ],
        "retrieval_outputs": [
            step["content"] for step in result.trajectory
            if step.get("role") == "tool" and step.get("name") == "retrieve"
        ],
    }


def ask_metric_with_runner(question, metric, promotions, run, source, *, group_name="store",
                           include_total=False):
    from auto_ontology.utils.llm_invoke import get_llm_client
    from langchain_core.messages import HumanMessage, SystemMessage

    by_group = f"by_{group_name}"
    output_modes = [by_group, "leader"]
    scope_description = f"Returns all {group_name} totals or the leading {group_name} totals."
    if include_total:
        output_modes.append("total")
        scope_description += " Use total for one amount across all groups."
    properties = {
        "promotion_label": {"type": "string", "enum": promotions,
                            "description": "Choose the exact promotion name from the listed options."},
        "sale_month": {"type": "string", "description": "Original month of sale, YYYY-MM."},
        "as_of": {"type": "string", "description": "Inclusive reporting cutoff, YYYY-MM-DD."},
        "output": {"type": "string", "enum": output_modes},
    }
    tool_name = "promotion_net_sales"
    tool = {"type": "function", "function": {
        "name": tool_name,
        "description": metric["description"] + " The application derives the SQL date bounds "
                       f"from sale_month and as_of. {scope_description}",
        "parameters": {"type": "object", "properties": properties,
                       "required": list(properties), "additionalProperties": False},
    }}
    answer = get_llm_client(max_tokens=1600).bind_tools([tool]).invoke([
        SystemMessage(content="Call the tool once if it answers the question. If it cannot answer, explain what is missing. Follow the tool's month and date formats."),
        HumanMessage(content=question),
    ])
    calls = answer.tool_calls
    if len(calls) != 1 or calls[0]["name"] != tool_name:
        return {"response": answer.content, "tool_calls": calls}
    args = calls[0]["args"]
    if (set(args) != set(properties) or args["output"] not in output_modes
            or args["promotion_label"] not in promotions
            or not re.fullmatch(r"\d{4}-\d{2}", args["sale_month"])):
        raise ValueError(f"Unexpected {tool_name} arguments: {args}")
    sale_from = date.fromisoformat(args["sale_month"] + "-01")
    sale_before = (sale_from + timedelta(days=32)).replace(day=1)
    sql = metric["expression"]
    facts = run(sql, args["promotion_label"], sale_from, sale_before, date.fromisoformat(args["as_of"]))
    if not facts["rows"]:
        rows, display = [], []
    elif args["output"] == "total":
        net_total = sum(r["net_cents"] for r in facts["rows"])
        rows = [(net_total,)]
        display = [{"net_sales": format_usd(int(net_total))}]
    else:
        rows = [(r[group_name], r["net_cents"]) for r in facts["rows"]
                if args["output"] == by_group or r[group_name] in facts["leaders"]]
        display = [{group_name: label, "net_sales": format_usd(int(cents))} for label, cents in rows]
    return {
        "tool_calls": calls, "sql": sql, "parameters": facts["parameters"], "rows": rows,
        "display_rows": display,
        "sql_sha256": hashlib.sha256(sql.encode()).hexdigest(),
        "metric_source": source,
        "metric_id": metric.get("id"), "term_id": metric.get("term_id"),
        "certified": metric.get("certified"),
    }


METRIC_QUESTIONS = {"q1", "q2", "q5"}
METRIC_PHASES = {"catalog-metric", "file-metric"}


def score_generated_sql(connector, answer, case):
    from auto_ontology.retrieval.text_to_sql.react.run_sql import check_read_query

    if case["rows"] is None:
        return {"status": "manual review", "criterion": case["purpose"]}
    if not answer["sql"]:
        return {"status": "no SQL"}
    check = check_read_query(answer["sql"], connector.dialect)
    if check.problems:
        return {"status": "SQL rejected", "detail": check.problems}
    try:
        data = connector.execute(answer["sql"], timeout_s=30)
    except Exception as error:
        return {"status": "SQL error", "detail": type(error).__name__}
    return score_rows(list(data.itertuples(index=False, name=None)), case["rows"])


def run_phase(output, phase, connector, expression, catalog, schema):
    from auto_ontology.utils.model_config import resolve

    tool_mode = phase in METRIC_PHASES
    if tool_mode:
        source = "Auto Ontology" if phase == "catalog-metric" else "promotion-net-sales.sql"
        metric = catalog_metric() if phase == "catalog-metric" else {
            "description": METRIC_DESCRIPTION, "expression": expression,
        }
        if metric["expression"].strip().rstrip(";") != expression.strip():
            raise ValueError("The catalog and file controls must use the same SQL")
        promotion_table = table_name(catalog, schema, "promo")
        promotions = connector.execute(f"SELECT label FROM {promotion_table} ORDER BY label")["label"].tolist()

    def run_metric(sql, promotion, sale_from, sale_before, as_of):
        parameters = month_close_parameters(promotion, sale_from, sale_before, as_of)
        data = connector.execute(sql, parameters, timeout_s=30)
        return metric_facts(parameters, data.to_dict(orient="records"), as_of, "district")

    print(phase, flush=True)
    scores = {}
    with (output / f"{phase}.jsonl").open("x") as receipt:
        for case in QUESTIONS:
            question_id = case["id"]
            if tool_mode:
                if question_id not in METRIC_QUESTIONS:
                    continue
                try:
                    answer = ask_metric_with_runner(
                        case["question"], metric, promotions, run_metric, source,
                        group_name="district", include_total=True,
                    )
                except ValueError as error:
                    answer = {"detail": str(error)}
                    score = {"status": "invalid tool arguments"}
                else:
                    score = (score_rows(answer["rows"], case["rows"]) if "rows" in answer
                             else {"status": "no tool result"})
            else:
                answer = ask_connector_agent(case["question"], connector)
                score = score_generated_sql(connector, answer, case)
            scores[question_id] = score["status"]
            receipt.write(json.dumps({
                "id": question_id, "phase": phase, "model": resolve("REASONING", "MODEL"),
                **answer, "score": score,
            }, default=str) + "\n")
            receipt.flush()
            print(f"  {question_id}  {score['status']}", flush=True)

    numeric = {key: status for key, status in scores.items() if status != "manual review"}
    return {
        "correct": sum(status == "correct" for status in numeric.values()),
        "scored": len(numeric),
        "same_net_sales_questions": sum(numeric[key] == "correct" for key in METRIC_QUESTIONS),
    }


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, default=str) + "\n")


def benchmark(args):
    # Set these before importing the pinned backend so each free-form phase has the same budget.
    os.environ.setdefault("TEXT_TO_SQL_REACT_MAX_TOOL_CALLS", "9")
    os.environ.setdefault("TEXT_TO_SQL_REACT_MODEL_RETRIES", "2")
    from auto_ontology.connectors import get_connectors
    from auto_ontology.dal.datasources import fetch_databases
    from auto_ontology.ingestion_service.ingest import run_ingest
    from auto_ontology.semantic.compile import run_semantic_compilation
    from auto_ontology.utils.model_config import resolve

    if fetch_databases():
        raise RuntimeError("Use a fresh, migrated PostgreSQL catalog for each benchmark run")
    if args.output.exists():
        raise FileExistsError(f"Choose a fresh output path: {args.output}")

    settings = connect(args)
    verified = run_warehouse(args, settings)
    args.output.mkdir(parents=True)
    write_json(args.output / "warehouse-verification.json", verified)
    expression = qualify(METRIC_SQL, args.catalog, args.schema)
    scores = {}

    # Supply the real connector config in memory instead of saving a warehouse token.
    with patch("auto_ontology.dal.connections.list_connections", return_value=[settings]):
        connector, = get_connectors()
        with closing(connector):
            print("ingesting fixture catalog", flush=True)
            run_ingest(connector)
            scores["catalog-only"] = run_phase(
                args.output, "catalog-only", connector, expression, args.catalog, args.schema,
            )
            print("compiling candidate ontology", flush=True)
            run_semantic_compilation(args.catalog)
            write_json(args.output / "compiled-model.json", terms())
            scores["compiled"] = run_phase(
                args.output, "compiled", connector, expression, args.catalog, args.schema,
            )
            print("applying reviewed definitions and certifying the metric", flush=True)
            reviewed = review_catalog(args.catalog, expression)
            write_json(args.output / "reviewed-model.json", reviewed)
            for phase in ("reviewed", "catalog-metric", "file-metric"):
                scores[phase] = run_phase(
                    args.output, phase, connector, expression, args.catalog, args.schema,
                )
    write_json(args.output / "summary.json", {
        "synthetic": True,
        "reporting_cutoff": verified["reporting_cutoff"],
        "reasoning_model": resolve("REASONING", "MODEL"),
        "embedding_model": resolve("EMBED", "MODEL"),
        "free_form_tool_call_budget": int(os.environ["TEXT_TO_SQL_REACT_MAX_TOOL_CALLS"]),
        "scores": scores,
    })
