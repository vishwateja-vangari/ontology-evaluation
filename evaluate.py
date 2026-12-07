#!/usr/bin/env python3
"""Evaluate a Retail Promotion Agent with NVIDIA Auto Ontology and Databricks."""

import argparse
import json
from pathlib import Path
import re

from retail import local_delta, write_plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "local-delta", "deploy", "verify", "benchmark"))
    parser.add_argument("--catalog", default="retail_lab")
    parser.add_argument("--schema", default="november_close")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--profile", help="Databricks CLI OAuth profile")
    parser.add_argument("--warehouse-id")
    args = parser.parse_args()

    if args.command in {"plan", "local-delta", "benchmark"} and args.output is None:
        parser.error(f"{args.command} requires a fresh --output path")
    for name, value in (("catalog", args.catalog), ("schema", args.schema)):
        if not re.fullmatch(r"[a-z][a-z0-9_]*", value):
            parser.error(f"--{name} requires a lowercase Unity Catalog identifier")
    if args.command in {"deploy", "verify", "benchmark"}:
        if not args.warehouse_id or not re.fullmatch(r"[a-f0-9]{16}", args.warehouse_id):
            parser.error(f"{args.command} requires a 16-character hexadecimal --warehouse-id")

    if args.command == "plan":
        write_plan(args.output, args.catalog, args.schema)
    elif args.command == "local-delta":
        print(json.dumps(local_delta(args.output), indent=2))
    elif args.command == "benchmark":
        from experiment import benchmark

        benchmark(args)
    else:
        from warehouse import connect, run_warehouse

        result = run_warehouse(args, connect(args), deploy=args.command == "deploy")
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
