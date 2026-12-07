"""Connect to a Databricks SQL warehouse and verify the synthetic Unity Catalog schema."""

import configparser
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import quote, urlparse

from retail import (
    FOREIGN_KEYS, PRIMARY_KEYS, TABLE_COLUMNS, qualify, setup_statements,
    unity_table_metadata_sql, verify_november,
)


def workspace_credentials(profile):
    if profile:
        settings = configparser.RawConfigParser()
        config = os.environ.get("DATABRICKS_CONFIG_FILE", str(Path.home() / ".databrickscfg"))
        settings.read(config)
        if profile not in settings or not settings[profile].get("host"):
            raise ValueError("The Databricks profile must contain a workspace host")
        host = settings[profile]["host"]
        request = subprocess.run(
            ["databricks", "auth", "token", "--profile", profile, "--output", "json", "--timeout", "15s"],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if request.returncode:
            raise RuntimeError("The Databricks profile needs a valid OAuth sign-in")
        token = json.loads(request.stdout)["access_token"]
    else:
        host = os.environ["DATABRICKS_HOST"]
        token = os.environ["DATABRICKS_TOKEN"]
    hostname = urlparse(host).hostname
    if not hostname or not token:
        raise ValueError("A Databricks workspace URL and access token are required")
    return hostname, token


def check_connector(host, path, token, catalog, schema):
    from auto_ontology.catalog.extract import extract_tabular_db_data
    from auto_ontology.connectors.databricks import DatabricksDatabase

    dsn = f"databricks://token:{quote(token, safe='')}@{host}/{quote(catalog, safe='')}?http_path={quote(path, safe='')}"
    with closing(DatabricksDatabase(dsn, schemas=[schema])) as connector:
        with connector.reuse_connection():
            data = extract_tabular_db_data(connector)
    tables = sorted(data["tables"]["table_name"].tolist())
    column_count = len(data["columns"])
    visible_schemas = set(data["tables"]["table_schema"])
    pk = set(zip(data["pks"]["table_name"], data["pks"]["column_name"]))
    fk = set(zip(data["fks"]["table_name"], data["fks"]["column_name"],
                 data["fks"]["referenced_schema"], data["fks"]["referenced_table"],
                 data["fks"]["referenced_column"]))
    expected_fk = {(source, column, schema, target, PRIMARY_KEYS[target])
                   for source, column, target in FOREIGN_KEYS}
    if (tables != sorted(TABLE_COLUMNS) or column_count != sum(map(len, TABLE_COLUMNS.values()))
            or visible_schemas != {schema} or pk != set(PRIMARY_KEYS.items()) or fk != expected_fk):
        raise AssertionError(f"Unexpected connector metadata: {tables}, {column_count}, {pk}, {fk}")
    return {"tables": tables, "column_count": column_count, "primary_keys": sorted(pk),
            "foreign_keys": sorted(fk), "schema_allowlist": [schema]}


def connect(args):
    """Resolve credentials only for this process."""
    host, token = workspace_credentials(args.profile)
    return {
        "type": "databricks",
        "host": host,
        "http_path": f"/sql/1.0/warehouses/{args.warehouse_id}",
        "password": token,
        "database": args.catalog,
        "schemas": [args.schema],
    }


def run_warehouse(args, settings, *, deploy=False):
    from databricks import sql

    with closing(sql.connect(
        server_hostname=settings["host"], http_path=settings["http_path"],
        access_token=settings["password"], catalog=args.catalog,
        enable_telemetry=False,
    )) as connection, closing(connection.cursor()) as cursor:
        if deploy:
            for statement in setup_statements(args.catalog, args.schema):
                cursor.execute(statement)

        metadata = cursor.execute(unity_table_metadata_sql(args.catalog, args.schema)).fetchall()
        tables = {name: [kind.lower(), fmt.lower()] for name, kind, fmt in metadata}
        if tables != {name: ["managed", "delta"] for name in TABLE_COLUMNS}:
            raise AssertionError(f"Unexpected Unity Catalog table types: {tables}")

        def execute(statement, parameters):
            query = qualify(statement, args.catalog, args.schema)
            return cursor.execute(query, parameters or None).fetchall()

        result = verify_november(execute)

    connector_metadata = check_connector(
        settings["host"], settings["http_path"], settings["password"], args.catalog, args.schema,
    )
    return {
        "environment": "Databricks Unity Catalog and SQL warehouse",
        "table_types_and_formats": tables,
        **result,
        "nvidia_connector": connector_metadata,
    }
