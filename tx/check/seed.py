"""Export only DDL and migration numbers, never rows from a server."""
import base64, gzip, json, os, sqlite3

assert __debug__ and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
assert os.environ["GITHUB_REF"] == "refs/heads/tx/light-copy"
db = sqlite3.connect("file:empty.sqlite?mode=ro", uri=True)
migrations = list(db.execute("SELECT migration_id,name FROM effect_sql_migrations ORDER BY migration_id"))
assert migrations[-1][0] == 133
ddl = list(db.execute("""SELECT type,name,sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*'
  AND sql IS NOT NULL AND name NOT IN (SELECT name FROM pragma_table_list WHERE type='shadow')"""))
assert any(name == "orchestration_v2_message_search" for _,name,_ in ddl)
with open(os.environ["GITHUB_OUTPUT"], "a") as out:
    print("ddl="+base64.b64encode(gzip.compress(json.dumps([ddl,migrations]).encode())).decode(), file=out)
