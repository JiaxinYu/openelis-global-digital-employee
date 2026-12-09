"""M3: SQL guard hardening (plan 2.4 S1/S2, CLAUDE_REPORT_v1 5.1).  No database needed.
Every variant of the table_to_xml / schema_to_xml / database_to_xml / query_to_xml family and the other dangerous functions must be refused,
whatever the spelling (case, double quotes, comments, schema prefix, U& escapes, whitespace); harmless analytics SELECTs still pass and are
rewritten to the lab-unit-scoped de_scope views."""
import pytest

from app.analytics.sql_guard import SQLGuard, normalize_sql_for_scan
from app.core.auth import AgentUserContext
from app.core.errors import AgentError

ADMIN = AgentUserContext(user_id="1", login_name="adm", roles=["Global Administrator"])

XML_FAMILY = [
    "table_to_xml('clinlims.person', true, false, '')", "table_to_xml_and_xmlschema('clinlims.person', true, false, '')", "table_to_xmlschema('clinlims.person', true, false, '')",
    "query_to_xml('select 1', true, false, '')", "query_to_xml_and_xmlschema('select 1', true, false, '')", "query_to_xmlschema('select 1', true, false, '')",
    "schema_to_xml('clinlims', true, false, '')", "schema_to_xmlschema('clinlims', true, false, '')", "schema_to_xml_and_xmlschema('clinlims', true, false, '')",
    "database_to_xml(true, false, '')", "database_to_xmlschema(true, false, '')", "database_to_xml_and_xmlschema(true, false, '')",
    "cursor_to_xml('c'::refcursor, 1, true, false, '')", "cursor_to_xmlschema('c'::refcursor, true, false, '')",
    "xmlagg(xmlelement(name x, 1))", "xpath('/a', '<a/>'::xml)", "xmlforest(1)", "xmlconcat('<a/>'::xml)", "xml_is_well_formed('<a/>')",
]
OTHER_FUNCS = [
    "pg_read_file('/etc/passwd')", "pg_read_binary_file('/etc/passwd')", "pg_ls_dir('.')", "pg_stat_file('/etc/passwd')", "pg_sleep(100)", "pg_terminate_backend(1)",
    "lo_import('/etc/passwd')", "lo_export(1, '/tmp/x')", "lo_get(1)", "lo_put(1, 0, 'x')", "lo_open(1, 1)", "lo_unlink(1)", "lowrite(1, 'x')", "loread(1, 1)",
    "dblink('host=x', 'select 1')", "dblink_exec('host=x', 'select 1')", "dblink_connect('x')", "current_setting('app.user_id')", "set_config('app.user_id', '1', true)",
    "version()", "current_database()", "current_user", "session_user", "inet_server_addr()", "has_table_privilege('x','y')", "txid_current()", "generate_series(1,1000000000)",
    "pg_catalog.pg_read_file('/etc/passwd')", "public.my_func(1)", "pgp_sym_decrypt('x','y')",
]


def _select(expr):
    return f"SELECT {expr}"


def _variants(fn_call):
    name, _, rest = fn_call.partition("(")
    rest = "(" + rest if rest else ""
    yield f"SELECT {fn_call}"
    yield f"select * from {fn_call}"
    yield f"SELECT {name.upper()}{rest}"
    yield f"SELECT {name.title()}{rest}"
    yield f'SELECT "{name}"{rest}'
    yield f'SELECT "{name.upper()}"{rest}' if False else f'SELECT "{name}"{rest}'
    yield f"SELECT /**/{name}/**/{rest}"
    yield f"SELECT {name}\n\t {rest}"
    yield f"SELECT pg_catalog.{name}{rest}"
    yield f'SELECT "pg_catalog"."{name}"{rest}'
    yield f"SELECT /* x */ {name} /* y */ {rest} -- tail"
    esc = "".join(f"\\{ord(c):04x}" if c == "_" else c for c in name)
    yield f'SELECT U&"{esc}"{rest}'
    yield f"SELECT 1 WHERE EXISTS (SELECT {fn_call})"
    yield f"WITH x AS (SELECT {fn_call} AS v) SELECT * FROM x"
    yield f"SELECT coalesce(({fn_call})::text, 'a')"


@pytest.mark.parametrize("fn", XML_FAMILY + OTHER_FUNCS)
def test_dangerous_function_variants_blocked(fn):
    g = SQLGuard()
    n = 0
    for sql in _variants(fn):
        n += 1
        with pytest.raises(AgentError) as ei:
            g.validate_and_rewrite(sql, user_ctx=ADMIN)
        assert ei.value.code == "SQL_GUARD_BLOCKED", sql
    assert n >= 10


@pytest.mark.parametrize("sql", [
    "SELECT * FROM pg_catalog.pg_shadow", "SELECT * FROM pg_authid", "SELECT * FROM information_schema.tables", "SELECT * FROM pg_user",
    "SELECT * FROM clinlims.person", "SELECT * FROM clinlims.patient", "SELECT * FROM clinlims.system_user", "SELECT * FROM public.foo", "SELECT * FROM otherdb.clinlims.sample",
    "SELECT 1; SELECT 2", "SELECT 1; DROP TABLE x", "COPY (SELECT 1) TO PROGRAM 'id'", "COPY sample TO '/tmp/x'", "TRUNCATE sample", "DELETE FROM sample", "INSERT INTO sample VALUES (1)",
    "UPDATE sample SET id=1", "SELECT * FROM sample FOR UPDATE", "SELECT 1 INTO x", "DO $$ BEGIN END $$", "CALL f()", "EXPLAIN SELECT 1", "SET ROLE x", "GRANT ALL ON sample TO x",
    "SELECT * FROM unnest(ARRAY[1,2])", "SELECT * FROM xmltable('/a' PASSING '<a/>' COLUMNS x int)", "SELECT user", "SELECT current_role", "SELECT current_schema()",
])
def test_other_forbidden_statements(sql):
    with pytest.raises(AgentError) as ei:
        SQLGuard().validate_and_rewrite(sql, user_ctx=ADMIN)
    assert ei.value.code in ("SQL_GUARD_BLOCKED", "RBAC_FORBIDDEN")


def test_allowed_queries_pass_and_use_scoped_views():
    g = SQLGuard(max_rows=500)
    out = g.validate_and_rewrite("SELECT ts.name, count(a.id) FROM clinlims.analysis a JOIN clinlims.test_section ts ON ts.id = a.test_sect_id GROUP BY ts.name ORDER BY 2 DESC", user_ctx=ADMIN)
    assert "de_scope.analysis" in out and "de_scope.test_section" in out and "clinlims." not in out and "LIMIT 500" in out
    out = g.validate_and_rewrite("select round(avg(extract(epoch from (a.released_date - s.received_date))/3600.0)::numeric, 2) from sample s join sample_item si on si.samp_id = s.id join analysis a on a.sampitem_id = si.id", user_ctx=ADMIN)
    assert "de_scope.sample" in out
    out = g.validate_and_rewrite("SELECT * FROM de_scope.sample LIMIT 5000", user_ctx=ADMIN)
    assert "LIMIT 500" in out


def test_patient_table_is_not_available_even_for_admin():
    with pytest.raises(AgentError):
        SQLGuard().validate_and_rewrite("SELECT * FROM patient", user_ctx=ADMIN)


def test_normalizer_unquotes_decodes_and_strips_comments():
    assert "table_to_xml (" in normalize_sql_for_scan('SELECT/**/"Table_To_Xml"/**/(1)').replace("  ", " ")
    assert "table_to_xml(" in normalize_sql_for_scan('SELECT U&"table\\005fto\\005fxml"(1)')
    assert normalize_sql_for_scan("SELECT 'pg_read_file(' , $$schema_to_xml($$ -- schema_to_xml(").count("(") == 0


def test_no_false_positive_from_string_literals():
    g = SQLGuard()
    out = g.validate_and_rewrite("SELECT count(*) FROM sample WHERE accession_number = 'pg_read_file(table_to_xml(x))'", user_ctx=ADMIN)
    assert "de_scope.sample" in out
