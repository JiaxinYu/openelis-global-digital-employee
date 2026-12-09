"""v1.6.1: the refusal of a free-form query keeps its error code / HTTP status but the user-visible text is friendly and leaks no internals."""
import re
from types import SimpleNamespace

import pytest

from app.analytics.templates import FREE_QUERY_UNAVAILABLE_EN, FREE_QUERY_UNAVAILABLE_ZH, AnalyticsEngine
from app.core.auth import AgentUserContext
from app.core.errors import AgentError

USER = AgentUserContext(user_id="1", login_name="u", roles=["Results"])


def _engine():
    eng = AnalyticsEngine.__new__(AnalyticsEngine)
    eng.settings = SimpleNamespace(de_allow_free_sql=False)
    eng._audit = lambda *a, **k: None
    return eng


def test_code_and_status_unchanged_message_is_friendly():
    with pytest.raises(AgentError) as ei:
        _engine().execute_guarded_sql("select 1", USER)
    e = ei.value
    assert e.code == "FREE_SQL_DISABLED" and e.status_code == 403
    assert e.message == FREE_QUERY_UNAVAILABLE_EN and e.localized_message == FREE_QUERY_UNAVAILABLE_ZH


@pytest.mark.parametrize("text", [FREE_QUERY_UNAVAILABLE_EN, FREE_QUERY_UNAVAILABLE_ZH])
def test_no_internal_mechanism_leaked(text):
    assert not re.search(r"sql|table|schema|clinlims|DE_ALLOW|template|select|資料表|模板", text, re.I)


def test_message_content_points():
    assert "編號" in FREE_QUERY_UNAVAILABLE_ZH and "不會推測或編造" in FREE_QUERY_UNAVAILABLE_ZH and "聯絡管理員" in FREE_QUERY_UNAVAILABLE_ZH
    low = FREE_QUERY_UNAVAILABLE_EN.lower()
    assert "guess or make up" in low and "accession" in low and "administrator" in low
