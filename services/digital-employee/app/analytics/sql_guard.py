from __future__ import annotations

import re
from typing import Optional, Set

import sqlglot
from sqlglot import exp

from app.core.auth import ALL_WHITELISTED_CLINLIMS_TABLES, AgentUserContext
from app.core.errors import AgentError
from app.core.logging import metrics_registry

FORBIDDEN_FUNCTIONS: Set[str] = {
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_stat_file",
    "pg_sleep",
    "dblink",
    "dblink_exec",
    "dblink_connect",
    "dblink_connect_u",
    "lo_import",
    "lo_export",
    "lo_get",
    "lo_put",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "pg_reload_conf",
    "pg_rotate_logfile",
    "current_setting",
    "set_config",
    "query_to_xml",
    "copy",
    "txid_current",
}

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

            # Block dangerous system functions
            if isinstance(node, exp.Anonymous):
                fn_name = (node.name or "").strip().lower()
                if fn_name in FORBIDDEN_FUNCTIONS or fn_name.startswith("pg_"):
                    self._block(f"System or dangerous SQL function '{fn_name}' is blocked.")
            elif isinstance(node, exp.Func):
                fn_name = (node.sql_name() or "").strip().lower()
                if fn_name in FORBIDDEN_FUNCTIONS or fn_name.startswith("pg_"):
                    self._block(f"System or dangerous SQL function '{fn_name}' is blocked.")

            # Validate referenced tables & schemas
            if isinstance(node, exp.Table):
                table_name = (node.name or "").strip().lower()
                schema_name = (node.db or "").strip().lower()
                catalog_name = (node.catalog or "").strip().lower()

                if not table_name:
                    continue

                # Skip CTE references (unqualified)
                if not schema_name and not catalog_name and table_name in cte_names:
                    continue

                if catalog_name:
                    self._block(f"Cross-database catalog access '{catalog_name}' is blocked.")

                if schema_name and schema_name != "clinlims":
                    self._block(
                        f"Access to schema '{schema_name}' is blocked; only whitelisted 'clinlims' tables are allowed."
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

    @staticmethod
    def _block(reason: str) -> None:
        metrics_registry.inc("sql_guard_blocked_total")
        raise AgentError(
            code="SQL_GUARD_BLOCKED",
            status_code=403,
            message=reason,
            localized_message=f"SQL 查詢違反安全防護政策已被攔截：{reason}",
        )
