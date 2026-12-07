"""SIM-LOG-01 的 canary：刻意失敗，驗證失敗時原始輸出會完整寫入 logs。不會被預設收集（檔名不以 test_ 開頭）。"""


def test_sim_canary_pass_first():
    assert True


def test_sim_canary_deliberate_failure(record_raw):
    print("canary-stdout-marker")
    record_raw("canary prompt", {"content": "canary raw agent response", "n": 1}, prompt="canary prompt", persona="qa_admin", status=200)
    assert False, "deliberate canary failure"
