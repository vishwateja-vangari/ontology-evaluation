# Evaluating NVIDIA Auto Ontology on Databricks Unity Catalog

Which district led in Winter Kickoff net sales at the November 30 close? This small evaluation compares a GPT-OSS 20B agent that writes SQL with an agent that calls a reviewed calculation. Both approaches use the same four managed Delta tables in Databricks Unity Catalog.

Winter Kickoff ended on November 23, 2025. The North District was ahead by $45,000. A week of completed refunds reversed the result across the two 12-store districts.

| District | Net sales on November 23 | Refunds on November sales, November 24–30 | Net sales on November 30 |
| --- | ---: | ---: | ---: |
| North | $860,000 | $78,000 | $782,000 |
| South | $815,000 | $14,000 | $801,000 |
| Both | $1,675,000 | $92,000 | $1,583,000 |

The synthetic fixture contains 24 stores, 13,416 sale lines, and 3,982 refund events. The reviewed SQL subtracts discounts and completed refunds from posted November promotion sales. It groups refunds by original sale line before joining, so a sale with multiple refunds contributes its sales amount once. The original sale determines the district and month. The refund posting date determines whether the refund counts by close. [Promotion Net Sales SQL](promotion-net-sales.sql)

Both callable versions answered all three net-sales questions correctly. One loaded the calculation from NVIDIA Auto Ontology and the other loaded the same SQL from a file. The catalog version associates the business definition and certified SQL with the source term. The application checks certification, GPT-OSS supplies the arguments, and Databricks runs the calculation.

## Run the numbers locally

Use [uv](https://docs.astral.sh/uv/). The quick start runs all five numeric checks on local Delta Lake files using DuckDB.

```bash
uv run --no-project --python 3.12 \
  --with deltalake==1.7.0 --with duckdb==1.5.5 --with pyarrow==25.0.1 \
  python evaluate.py local-delta --output results/delta
```

The command prints the district breakdowns, the source checks, and the verified answers in USD cents. To inspect the SQL or run it manually in Databricks, generate `setup.sql`, `promotion-net-sales.sql`, and `verify.sql` for a sandbox catalog and a fresh schema.

```bash
python3 evaluate.py plan --catalog retail_lab --schema november_close --output results/sql
```

## Run the agent comparison on Databricks

### 1. Install the pinned NVIDIA backend

Use Docker Compose, uv, Python 3.12, and a Databricks SQL warehouse with Unity Catalog. The deploy identity needs permission to create a schema in the chosen sandbox catalog and create and populate the managed tables. For the benchmark, use an identity with warehouse access and read access limited to the four synthetic tables. The connector ingests only the supplied schema. [NVIDIA Auto Ontology, Apache-2.0](https://github.com/NVIDIA/auto-ontology)

```bash
mkdir -p .local results
git clone https://github.com/NVIDIA/auto-ontology.git .local/auto-ontology
git -C .local/auto-ontology checkout --detach a26273764cd5fe37825b8838289ab10c873bc87a
(cd .local/auto-ontology && uv sync --frozen --no-dev --python 3.12)
export NVIDIA_PY="$PWD/.local/auto-ontology/.venv/bin/python"
```

### 2. Create and verify the four managed Delta tables

Set `DATABRICKS_WORKSPACE_URL` to your workspace URL and `DBX_WAREHOUSE_ID` to the SQL warehouse ID, then sign in with the Databricks CLI. Substitute an existing sandbox catalog for `retail_lab`. Choose an unused schema for `deploy`. The same schema can be reused with `verify` and `benchmark`.

```bash
databricks auth login --host "$DATABRICKS_WORKSPACE_URL" --profile evaluation
"$NVIDIA_PY" evaluate.py deploy --profile evaluation --warehouse-id "$DBX_WAREHOUSE_ID" \
  --catalog retail_lab --schema november_close > results/warehouse-verification.json
```

Use `verify` instead of `deploy` if you ran the generated setup SQL. Both commands check the table format, primary and foreign keys, and expected answers. The CLI option uses an OAuth access token in memory. An environment-based run reads `DATABRICKS_HOST` and `DATABRICKS_TOKEN` from your shell. [Databricks CLI authentication](https://docs.databricks.com/aws/en/dev-tools/cli/authentication)

### 3. Start the local catalog and models

Docker Compose runs PostgreSQL and pgvector for Auto Ontology. The source data and benchmark queries use the Databricks warehouse. Generate a local password for the fresh Compose volume and run the pinned migrations.

```bash
export POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=15436
export POSTGRES_USER=ontology_evaluation POSTGRES_DATABASE=ontology_evaluation
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
docker compose up -d --wait
(cd .local/auto-ontology && .venv/bin/alembic upgrade head)
```

For open-weight model, use OpenAI's **gpt-oss-20b** for chat and Nomic Embed Text v1.5 for embeddings. Both model releases use Apache 2.0. llama.cpp runs the weights locally. The MIT-licensed LiteLLM gateway exposes both models at one OpenAI-compatible endpoint for NVIDIA Auto Ontology. [OpenAI model card](https://huggingface.co/openai/gpt-oss-20b), [Nomic model card](https://huggingface.co/nomic-ai/nomic-embed-text-v1.5-GGUF), [LiteLLM license](https://github.com/BerriAI/litellm/blob/v1.112.1/LICENSE).

Download the two GGUF files and OpenAI's chat template under the ignored `.local/` directory. The chat model file is about 12 GB. [Chat GGUF files](https://huggingface.co/ggml-org/gpt-oss-20b-GGUF/tree/main).

```bash
mkdir -p .local/models
curl -fL --retry 2 \
  https://huggingface.co/ggml-org/gpt-oss-20b-GGUF/resolve/main/gpt-oss-20b-MXFP4.gguf \
  -o .local/models/gpt-oss-20b-MXFP4.gguf
curl -fL --retry 2 \
  https://huggingface.co/nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/main/nomic-embed-text-v1.5.f16.gguf \
  -o .local/models/nomic-embed-text-v1.5.f16.gguf
curl -fL --retry 2 \
  https://huggingface.co/openai/gpt-oss-20b/resolve/main/chat_template.jinja \
  -o .local/models/gpt-oss-chat.jinja
```

Install a current [llama.cpp release](https://github.com/ggml-org/llama.cpp/releases). Run each server in a separate terminal from the repository root.

```bash
llama-server --model .local/models/gpt-oss-20b-MXFP4.gguf \
  --host 127.0.0.1 --port 18080 --alias gpt-oss-20b \
  --ctx-size 16384 --parallel 1 --jinja --reasoning-effort low \
  --chat-template-file .local/models/gpt-oss-chat.jinja
```

```bash
llama-server --model .local/models/nomic-embed-text-v1.5.f16.gguf \
  --host 127.0.0.1 --port 18081 --alias nomic-embed-text \
  --embeddings --pooling mean --ctx-size 2048 --parallel 1 --batch-size 2048 --ubatch-size 2048
```

Start LiteLLM from the terminal with the PostgreSQL settings. Keep that terminal for the benchmark so it can reuse the generated gateway key. The [gateway configuration](litellm.yaml) routes the two models, and the embedding hook pads Nomic's vectors to the pinned catalog's 2,048 dimensions.

```bash
export LITELLM_MASTER_KEY="sk-$(openssl rand -hex 32)"
LITELLM_LOCAL_MODEL_COST_MAP=true \
  uv run --no-project --python 3.12 --with 'litellm[proxy]==1.112.1' \
  litellm --config litellm.yaml --host 127.0.0.1 --port 4000 > .local/litellm.log 2>&1 &
```

### 4. Run the comparison

Once LiteLLM is listening on port 4000, run the evaluation in the same terminal. Auto Ontology drafts business terms from the catalog metadata. The runner applies the definitions supplied in the project, including `P` for posted sales and `C` for completed refunds. It verifies fixture totals, registers the reviewed SQL, and sets the certification flag. Each phase saves its SQL, rows, and scores under `results/`. [Evaluation runner](experiment.py)

```bash
export DEFAULT_MODELS_ENDPOINT=http://127.0.0.1:4000/v1
export DEFAULT_MODELS_API_KEY="$LITELLM_MASTER_KEY"
export DEFAULT_MODELS_MODEL=openai/gpt-oss-20b
export EMBED_MODEL=nomic-embed-text

"$NVIDIA_PY" evaluate.py benchmark --profile evaluation --warehouse-id "$DBX_WAREHOUSE_ID" \
  --catalog retail_lab --schema november_close --output results/benchmark
```

Each evaluation needs a fresh PostgreSQL catalog and a new output directory. For a separate run, choose a new Compose project with `docker compose -p NAME` and a different local port, then run the migrations for that catalog. Retain the password for any volume you plan to reuse. Use `docker compose down` to stop the catalog and keep its data.

`retail_lab`, `november_close`, and `evaluation` are sample names. Use your own workspace, warehouse, and OAuth profile. Keep generated run outputs under the ignored `results/` directory and local downloads and logs under `.local/`.

## Databricks results

The evaluation used GPT-OSS 20B MXFP4 with low reasoning effort in llama.cpp behind LiteLLM 1.112.1, with Nomic Embed Text v1.5 F16 for embeddings. The metadata-only setup exposed table and column names, types, and keys. Each SQL-writing setup received a configured budget of nine tool calls per question.

The three net-sales questions ask for November 30 sales by district, the combined total, and the leading district. Two questions ask about completed refunds posted in the final week, one across original sale months and one limited to November sales. Scores require the exact rows from Databricks. The runner records the incremental-lift question for manual review because the fixture has no comparison group.

| Agent setup | Net-sales questions correct | Final-week refund questions correct |
| --- | ---: | ---: |
| Writes SQL from table metadata | 0/3 | 0/2 |
| Writes SQL with the compiled ontology | 0/3 | 0/2 |
| Writes SQL with the reviewed ontology | 0/3 | 0/2 |
| Calls the certified metric from Auto Ontology | 3/3 | Outside tool scope |
| Calls the same SQL from a file (control) | 3/3 | Outside tool scope |

All 15 numeric attempts in the SQL-writing setups had an empty final SQL field. Eight returned text. The two metric setups each registered a single net-sales tool, so the runner skipped both refund questions for those setups.

Both metric setups used identical SQL and arguments. They returned **North District at $782,000**, **South District at $801,000**, and a combined total of **$1,583,000**. The runner looked up the catalog metric by name before exposing the tool. Metric selection among several registered tools would be a separate evaluation.
