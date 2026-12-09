"""UUID path / query / body id validation (fix1 P-03): a non-UUID id must be a clean 404, never a DB `InvalidTextRepresentation` -> HTTP 500."""
from __future__ import annotations

import uuid
from typing import Optional

from app.core.errors import AgentError


def is_uuid(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def ensure_uuid(value: Optional[str], what: str = "resource") -> Optional[str]:
    """Return *value* unchanged when it is a canonical UUID (or None); otherwise raise 404 NOT_FOUND (the id cannot exist)."""
    if value is None or is_uuid(value):
        return value
    raise AgentError(code="NOT_FOUND", status_code=404, message=f"The requested {what} was not found.", localized_message="找不到指定的資源。")
