from fastapi import Body, FastAPI, UploadFile, File
import shutil
import sqlglot
from sqlglot import exp
import json
from openai import OpenAI
# from dotenv import load_dotenv
import os

app = FastAPI()

# load_dotenv()
# api_key = os.getenv("OPENAI_APIKEY")
api_key = os.environ.get('OPENAI_APIKEY')
client = OpenAI(api_key=api_key, base_url='https://gateway.flotorch.cloud/openai/v1')

app.state.schema_info = ""

system_instructions_prefix = "### Task\
You are an expert SQL generator for MySQL. Given a user's natural language question and a database schema, generate a syntactically correct SQL query.\
### Database Schema"
system_instructions_suffix ="### Rules\
1. Use ONLY the table and column names provided in the schema. Do not make up names.\
2. Include JOINS only when necessary based on foreign key relationships.\
3. For date-related queries, use [DIALECT]-specific functions (e.g., strftime for SQLite).\
4. Provide the output strictly in a JSON object with two keys. The first key should be \"sql\" and it's value should be the SQL query generated.\
    The second key should be \"explanation\" and it's value should contain a consice explanation about how you arrived at the query.\
5. Respond ONLY with valid JSON. Do not include any extra text or formatting outside the JSON object.\
\
Example 1:\
Question: \"Top 5 users by total order value\"\
Output: {\"sql\": \"SELECT u.id, SUM(o.amount) AS total FROM users u JOIN orders o ON u.id = o.user_id GROUP BY u.id ORDER BY total DESC LIMIT 5;\", \"explanation\": \"This query joins users and orders, aggregates order amounts per user, and returns the top five by total value.\"}\
\
6. Strictly follow the format provided in the example Question, Output pair to generate the output."

app.state.system_instructions = ""

@app.post("/schema")
async def create_upload_file(file: UploadFile = File(...)):

    with open(f"uploaded_{file.filename}", "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    schema_info = parse_ddl_constraints(file.filename, dialect="mysql")
    app.state.schema_info = json.dumps(schema_info)

    app.state.system_instructions = system_instructions_prefix + "\n" + app.state.schema_info + "\n" + system_instructions_suffix

    return {"tables": list(schema_info.keys())}

@app.post("/query")
async def generate_sql_query(nl_query: str = Body(..., media_type="text/plain")):

    response = prompt_llm(nl_query)

    json_str = response.split("```json")[-1].split("```")[0].strip()
    json_output = json.loads(json_str)
    sql_query = json_output["sql"]

    detect_dest_result = detect_destructive_commands(sql_query)
    if detect_dest_result == -1:
        return {"response": "Invalid SQL generated", "SQL": sql_query}
    elif detect_dest_result == 1:
        return {"error": "Destructive operations (DELETE, DROP, TRUNCATE) are not allowed."}
    else:
        detect_com_result = detect_complex_queries(sql_query)
        if detect_com_result:
            return {"error": "This request is beyond the supported query complexity. Only simple queries with up to two joins are supported."}
        else:
            return json_output
    
def detect_complex_queries(sql_query: str) -> bool:

    expression = sqlglot.parse_one(sql_query)
    # 1. Detect CTEs
    # Note: exp.CTE specifically finds defined 'WITH' blocks
    ctes = list(expression.find_all(exp.CTE))
    has_ctes = len(ctes) > 0

    # 2. Detect Recursive Queries
    # Find the 'WITH' clause (CTE definition)
    with_clause = expression.find(exp.With)
    
    # Return True if a 'WITH' clause exists and its recursive attribute is True
    is_recursive = with_clause is not None and with_clause.args.get("recursive") is True

    # 3. Detect Subqueries
    # Includes SELECTs in FROM/JOIN clauses or WHERE conditions
    subqueries = list(expression.find_all(exp.Subquery))
    has_subqueries = len(subqueries) > 0

    # 4. Detect Window Functions
    # Identified by the presence of an 'OVER' clause (exp.Window)
    window_funcs = list(expression.find_all(exp.Window))
    has_window_funcs = len(window_funcs) > 0

    # 5. Count Unique Tables
    # We exclude aliases/CTEs by filtering for unique actual table names
    # parse_one().find_all(exp.Table) returns all table references
    all_tables = {t.name.lower() for t in expression.find_all(exp.Table)}
    cte_names = {c.alias_or_name.lower() for c in ctes}
    actual_tables = all_tables - cte_names # Subtract CTE aliases from the count
    table_count = len(actual_tables)

    return has_ctes or is_recursive or has_subqueries or has_window_funcs or table_count > 3


def detect_destructive_commands(sql_query) -> int:
    # Parse the SQL string into an expression object
    try:
        expression = sqlglot.parse_one(sql_query, dialect="mysql")
    except sqlglot.errors.ParseError:
        return -1

    # Identify the command type
    if isinstance(expression, exp.Delete):
        return 1
    elif isinstance(expression, exp.Drop):
        return 1
    elif isinstance(expression, exp.TruncateTable):
        return 1
    
    return 0

def prompt_llm(nl_query: str):
    response = client.chat.completions.create(
        model="flotorch/flotorch-claude-sonnet-4-5",
        messages=[
            {"role": "system", "content": app.state.system_instructions},
            {"role": "user", "content": "Question: " + nl_query + "\nOutput: "}
        ]
    )
    # print(response.choices[0].message.content)
    return(response.choices[0].message.content)

def parse_ddl_constraints(file_path, dialect="mysql"):

    with open(file_path, "r") as f:
        sql_content = f.read()

    schema_info = {}

    for expression in sqlglot.parse(sql_content, read=dialect):

        if not isinstance(expression, exp.Create):
            continue

        table_name = expression.this.this.this.name
        schema_info[table_name] = {"columns": {}, "primary_keys": [], "foreign_keys": []}

    # 1. Process Columns (Metadata + Inline Constraints)
        for col_def in expression.find_all(exp.ColumnDef):
            col_name = col_def.this.name
        
        # Metadata
            constraints = list(col_def.find_all(exp.ColumnConstraint))
            is_pk = any(isinstance(c.kind, exp.PrimaryKeyColumnConstraint) for c in constraints)
        
            schema_info[table_name]["columns"][col_name] = {
                "type": col_def.kind.sql(),
                "nullable": not any(isinstance(c.kind, exp.NotNullColumnConstraint) for c in constraints),
                "unique": any(isinstance(c.kind, exp.UniqueColumnConstraint) for c in constraints) or is_pk
            }
        
            if is_pk:
                schema_info[table_name]["primary_keys"].append(col_name)

        # Inline Foreign Keys
            ref = col_def.find(exp.Reference)
            # if ref and not col_def.parent(exp.ForeignKey):
            if ref:
                schema_info[table_name]["foreign_keys"].append({
                    "local_columns": [col_name],
                    "ref_table": ref.this.this.alias_or_name,
                    "ref_columns": [c.name for c in ref.this.expressions]
                })

    # 2. Table-level Primary Keys
        for pk in expression.find_all(exp.PrimaryKey):
            schema_info[table_name]["primary_keys"].extend([c.name for c in pk.expressions])

    # 3. Process Table-Level Foreign Keys
        for fk in expression.find_all(exp.ForeignKey):
            # Local columns are in fk.expressions
            local_cols = [c.name for c in fk.expressions]
        
        # Referenced table and columns are in the Reference child
            ref = fk.find(exp.Reference)
            ref_table = ref.this.this.alias_or_name
            ref_cols = [c.name for c in ref.this.expressions]
        
            schema_info[table_name]["foreign_keys"].append({
                "local_columns": local_cols,
                "ref_table": ref_table,
                "ref_columns": ref_cols
            })

    # print(json.dumps(schema_info, indent=4))
    return schema_info
