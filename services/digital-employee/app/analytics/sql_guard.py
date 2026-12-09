from __future__ import annotations

import re
from typing import Optional, Set

import sqlglot
from sqlglot import exp

from app.core.auth import ALL_WHITELISTED_CLINLIMS_TABLES, AgentUserContext
from app.core.errors import AgentError
from app.core.logging import metrics_registry

FORBIDDEN_FUNCTIONS: Set[str] = {
    "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "pg_stat_file", "pg_sleep",
    "dblink", "dblink_exec", "dblink_connect", "dblink_connect_u", "dblink_open", "dblink_fetch",
    "lo_import", "lo_export", "lo_get", "lo_put", "lo_open", "lo_creat", "lo_create", "lo_unlink", "loread", "lowrite",
    "pg_terminate_backend", "pg_cancel_backend", "pg_reload_conf", "pg_rotate_logfile",
    "current_setting", "set_config", "query_to_xml", "copy", "txid_current", "version",
    "current_database", "current_schema", "current_schemas", "current_user", "session_user", "user", "current_role",
    "inet_server_addr", "inet_client_addr", "has_table_privilege", "has_column_privilege", "has_schema_privilege",
    "xmlagg", "xpath", "xpath_exists", "xmlelement", "xmlforest", "xmlconcat", "xmlparse", "xmlroot", "xmlserialize",
    "xmlpi", "xmlcomment", "xmlexists", "xmltable", "xml_is_well_formed",
    "table_to_xml", "table_to_xmlschema", "table_to_xml_and_xmlschema", "query_to_xmlschema", "query_to_xml_and_xmlschema",
    "cursor_to_xml", "cursor_to_xmlschema", "schema_to_xml", "schema_to_xmlschema", "schema_to_xml_and_xmlschema",
    "database_to_xml", "database_to_xmlschema", "database_to_xml_and_xmlschema",
    "generate_series", "unnest", "dblink_send_query",
}

# Any function whose name matches one of these families is blocked, whatever the spelling (case / quotes / schema prefix / comments / U& escapes)
_FORBIDDEN_FN_RE = re.compile(r"^(pg_.*|lo_.*|dblink.*|.*_to_xml.*|xml.*|.*xpath.*|ts_.*|txid_.*|pgp_.*|crypt|gen_salt|set_config|current_setting)$")

# Allow-list of functions / keywords that may be followed by "(" in a (flag-gated) free SQL query.  Everything else is refused.
ALLOWED_FUNCTIONS: Set[str] = {
    "count", "sum", "avg", "min", "max", "coalesce", "nullif", "greatest", "least", "round", "floor", "ceil", "ceiling", "abs", "mod",
    "date_trunc", "date_part", "extract", "now", "age", "to_char", "lower", "upper", "length", "char_length", "substr", "substring",
    "trim", "ltrim", "rtrim", "concat", "concat_ws", "replace", "left", "right", "position", "split_part", "cast", "string_agg",
    "array_agg", "percentile_cont", "percentile_disc", "row_number", "rank", "dense_rank", "stddev", "variance", "bool_and", "bool_or",
    "numeric", "decimal", "varchar", "char", "text", "integer", "int", "bigint", "smallint", "double", "float", "timestamp", "interval", "date",
}
_SQL_KEYWORDS_BEFORE_PAREN: Set[str] = {
    "in", "not", "and", "or", "exists", "any", "all", "some", "select", "from", "where", "on", "using", "join", "as", "with", "values", "over",
    "filter", "group", "order", "by", "having", "limit", "offset", "union", "intersect", "except", "when", "then", "else", "case", "end",
    "partition", "within", "lateral", "distinct", "between", "like", "ilike", "is", "null", "asc", "desc", "nulls", "recursive", "inner",
    "left", "right", "full", "outer", "cross", "natural", "rows", "range", "unbounded", "preceding", "following", "current", "row", "by",
    "similar", "to", "escape", "only", "fetch", "first", "next", "set", "array",
}
ALLOWED_VIEWS: Set[str] = {"test_section", "test", "analysis", "sample_item", "sample", "result", "nc_event"}
ALLOWED_SCHEMAS: Set[str] = {"", "clinlims", "de_scope"}

_FORBIDDEN_NODE_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Drop",
    "Alter",
    "Create",
    "Command",
    "Grant",
    "Revoke",
    "Copy",
    "Transaction",
    "Commit",
    "Rollback",
    "Into",
    "Lock",
    "Set",
    "Use",
    "Merge",
    "TruncateTable",
)

FORBIDDEN_NODE_TYPES = tuple(
    cls for name in _FORBIDDEN_NODE_NAMES if (cls := getattr(exp, name, None)) is not None
)

# Pre-parse guard for comments or sneaky statements sqlglot might parse loosely
_DANGEROUS_KEYWORD_RE = re.compile(
    r"\b(COPY|TRUNCATE|GRANT|REVOKE|VACUUM|ANALYZE|EXECUTE|PREPARE|DEALLOCATE|DO)\b",
    re.IGNORECASE,
)


_UESC_RE = re.compile(r"\\(?:([0-9a-fA-F]{4})|\+([0-9a-fA-F]{6}))")


def _decode_u_ident(body: str) -> str:
    return _UESC_RE.sub(lambda m: chr(int(m.group(1) or m.group(2), 16)), body)


def normalize_sql_for_scan(sql: str) -> str:
    """Return a lower-cased copy of `sql` where comments are blanks, string literals are '' placeholders, quoted identifiers are unquoted
    and U&"..." unicode-escaped identifiers are decoded.  Used for the family checks so quoting / commenting / escaping cannot hide a name."""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if c == "-" and nxt == "-":                      # line comment
            j = sql.find("\n", i)
            i = n if j < 0 else j
            out.append(" ")
        elif c == "/" and nxt == "*":                    # block comment (nested in PostgreSQL)
            depth, i = 1, i + 2
            while i < n and depth:
                if sql.startswith("/*", i): depth += 1; i += 2
                elif sql.startswith("*/", i): depth -= 1; i += 2
                else: i += 1
            out.append(" ")
        elif c in "uU" and nxt == "&" and i + 2 < n and sql[i + 2] == '"':   # U&"ident" with \XXXX escapes
            j = i + 3
            buf = []
            while j < n:
                if sql[j] == '"':
                    if j + 1 < n and sql[j + 1] == '"': buf.append('"'); j += 2; continue
                    break
                buf.append(sql[j]); j += 1
            out.append(_decode_u_ident("".join(buf)))
            i = j + 1
        elif c == '"':                                   # quoted identifier -> bare text
            j, buf = i + 1, []
            while j < n:
                if sql[j] == '"':
                    if j + 1 < n and sql[j + 1] == '"': buf.append('"'); j += 2; continue
                    break
                buf.append(sql[j]); j += 1
            out.append("".join(buf))
            i = j + 1
        elif c == "'" or (c in "eEbBxX" and nxt == "'" and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == "_"))):
            j = i + (1 if c == "'" else 2)
            esc = c in "eE"
            while j < n:
                if esc and sql[j] == "\\": j += 2; continue
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'": j += 2; continue
                    break
                j += 1
            out.append("''")
            i = j + 1
        elif c == "$":                                   # dollar-quoted string  $tag$ ... $tag$
            m = re.match(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$", sql[i:])
            if m:
                tag = m.group(0)
                j = sql.find(tag, i + len(tag))
                out.append("''")
                i = n if j < 0 else j + len(tag)
            else:
                out.append(c); i += 1
        else:
            out.append(c); i += 1
    return "".join(out).lower()


_CALL_RE = re.compile(r"((?:[a-z_][a-z0-9_$]*\s*\.\s*)*)([a-z_][a-z0-9_$]*)\s*\(")
_PG_IDENT_RE = re.compile(r"(?<![a-z0-9_$])(pg_[a-z0-9_$]*|information_schema)(?![a-z0-9_$])")
_PROGRAM_RE = re.compile(r"\b(copy|program|truncate|vacuum|analyze|grant|revoke|prepare|execute|deallocate|listen|notify|call|do)\b")


class SQLGuard:
    """AST-based Read-Only SQL Security Guard (FR-004.1)."""

    def __init__(self, max_rows: int = 1000) -> None:
        self.max_rows = max(1, min(int(max_rows), 1000))

    def validate_and_rewrite(
        self,
        sql: str,
        user_ctx: Optional[AgentUserContext] = None,
    ) -> str:
        raw_sql = (sql or "").strip()
        if not raw_sql:
            self._block("Empty SQL query is not allowed.")

        # Strip a single trailing semicolon, but reject any internal semicolon (multi-statement)
        trimmed = raw_sql[:-1].strip() if raw_sql.endswith(";") else raw_sql
        if not trimmed:
            self._block("Empty SQL query is not allowed.")

        # Layer 1: text scan on a normalised copy (comments / quotes / U& escapes / schema prefixes cannot hide a name)
        self._scan_text(normalize_sql_for_scan(trimmed))

        try:
            statements = sqlglot.parse(trimmed, read="postgres")
        except Exception as exc:
            self._block(f"SQL syntax could not be safely parsed: {exc}")

        statements = [s for s in statements if s is not None]
        if len(statements) != 1:
            self._block("Only a single SELECT statement is permitted; multi-statement SQL is blocked.")

        root = statements[0]
        if not isinstance(root, (exp.Select, exp.Union)):
            self._block(f"Statement type '{type(root).__name__}' is not allowed; only SELECT is permitted.")

        # Collect CTE names so they are not mistaken for physical tables
        cte_names: Set[str] = set()
        for cte in root.find_all(exp.CTE):
            alias = cte.alias_or_name
            if alias:
                cte_names.add(alias.lower())

        # Walk the entire AST to block forbidden nodes, functions, locking clauses, and schemas/tables
        for node in root.walk():
            if isinstance(node, FORBIDDEN_NODE_TYPES):
                self._block(f"Forbidden SQL operation '{type(node).__name__}' detected.")

            # Block SELECT ... FOR UPDATE / FOR SHARE
            if isinstance(node, exp.Select) and node.args.get("locks"):
                self._block("Row-locking clauses (FOR UPDATE / FOR SHARE) are not allowed.")

            # Block dangerous system functions (Layer 2: AST)
            if isinstance(node, exp.Anonymous):
                fn_name = (node.name or "").strip().lower()
                if fn_name in FORBIDDEN_FUNCTIONS or _FORBIDDEN_FN_RE.match(fn_name) or fn_name not in ALLOWED_FUNCTIONS:
                    self._block(f"System or dangerous SQL function '{fn_name}' is blocked.")
            elif isinstance(node, exp.Func):
                fn_name = (node.sql_name() or "").strip().lower()
                if fn_name in FORBIDDEN_FUNCTIONS or _FORBIDDEN_FN_RE.match(fn_name):
                    self._block(f"System or dangerous SQL function '{fn_name}' is blocked.")

            # Validate referenced tables & schemas
            if isinstance(node, exp.Table):
                if not isinstance(node.this, exp.Identifier):   # FROM some_function(...) / table-valued function
                    self._block("Table-valued functions are not allowed in FROM.")
                table_name = (node.name or "").strip().lower()
                schema_name = (node.db or "").strip().lower()
                catalog_name = (node.catalog or "").strip().lower()

                if not table_name:
                    self._block("Unnamed table reference is not allowed.")

                # Skip CTE references (unqualified)
                if not schema_name and not catalog_name and table_name in cte_names:
                    continue

                if catalog_name:
                    self._block(f"Cross-database catalog access '{catalog_name}' is blocked.")

                if schema_name not in ALLOWED_SCHEMAS:
                    self._block(
                        f"Access to schema '{schema_name}' is blocked; only the scoped 'de_scope' views are allowed."
                    )

                if table_name not in ALL_WHITELISTED_CLINLIMS_TABLES:
                    self._block(f"Table '{table_name}' is not in the approved read-only whitelist.")

                if user_ctx is not None:
                    user_tables = user_ctx.allowed_clinlims_tables()
                    if table_name not in user_tables:
                        raise AgentError(
                            code="RBAC_FORBIDDEN",
                            status_code=403,
                            message=f"Your OpenELIS role does not have permission to query table 'clinlims.{table_name}'.",
                            localized_message=f"您的角色權限不足，無法查詢資料表 clinlims.{table_name}。",
                        )

                if table_name not in ALLOWED_VIEWS:
                    self._block(f"Table '{table_name}' is not available through the scoped views.")
                # M3: always read the lab-unit-scoped view, never the base table
                node.set("db", exp.to_identifier("de_scope"))
                node.set("catalog", None)

        # Enforce LIMIT <= self.max_rows on outer query
        limit_node = root.args.get("limit")
        if limit_node is None:
            root = root.limit(self.max_rows)
        else:
            limit_expr = limit_node.expression
            limit_val: Optional[int] = None
            if isinstance(limit_expr, exp.Literal) and limit_expr.is_int:
                try:
                    limit_val = int(limit_expr.this)
                except ValueError:
                    limit_val = None
            if limit_val is None or limit_val <= 0 or limit_val > self.max_rows:
                root.set("limit", exp.Limit(expression=exp.Literal.number(self.max_rows)))

        rewritten = root.sql(dialect="postgres")
        # Double-check no blocked keywords leaked via raw command tokens
        if _DANGEROUS_KEYWORD_RE.search(rewritten):
            # Only trigger if it's outside quoted strings — check cleanly by stripping single-quoted literals
            stripped_literals = re.sub(r"'[^']*'", "''", rewritten)
            if _DANGEROUS_KEYWORD_RE.search(stripped_literals):
                self._block("Forbidden SQL keyword detected after AST validation.")

        return rewritten

    def _scan_text(self, norm: str) -> None:
        """Family checks on the normalised text (see normalize_sql_for_scan)."""
        for prefix, name in _CALL_RE.findall(norm):
            if name in _SQL_KEYWORDS_BEFORE_PAREN and not prefix:
                continue
            if name in FORBIDDEN_FUNCTIONS or _FORBIDDEN_FN_RE.match(name):
                self._block(f"System or dangerous SQL function '{name}' is blocked.")
            if prefix.strip():
                self._block(f"Schema-qualified function call '{prefix.strip()}{name}' is blocked.")
            if name not in ALLOWED_FUNCTIONS:
                self._block(f"SQL function '{name}' is not in the allow-list.")
        m = _PG_IDENT_RE.search(norm)
        if m:
            self._block(f"System catalog reference '{m.group(1)}' is blocked.")
        m = re.search(r"(?<![a-z0-9_$])(current_user|session_user|current_role|current_database|current_schemas?|user)(?![a-z0-9_$])", norm)
        if m:
            self._block(f"Session identity expression '{m.group(1)}' is blocked.")
        m = _PROGRAM_RE.search(norm)
        if m:
            self._block(f"Forbidden SQL keyword '{m.group(1)}' detected.")

    @staticmethod
    def _block(reason: str) -> None:
        metrics_registry.inc("sql_guard_blocked_total")
        raise AgentError(
            code="SQL_GUARD_BLOCKED",
            status_code=403,
            message=reason,
            localized_message=f"SQL 查詢違反安全防護政策已被攔截：{reason}",
        )
