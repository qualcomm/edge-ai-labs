import json
import re

from client.session_log import SessionLog


def read(log):
    return [json.loads(line) for line in log.path.read_text().splitlines()]


def test_filename_starts_with_a_sortable_timestamp(tmp_path):
    log = SessionLog(directory=tmp_path)
    log.close()
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-chat\.jsonl", log.path.name)
    # Windows forbids colons in filenames and the repo ships PowerShell helpers.
    assert ":" not in log.path.name


def test_log_is_always_written_and_trace_only_under_debug(tmp_path):
    log = SessionLog(directory=tmp_path)
    log.log("user", text="sit")
    log.trace("request", body={"messages": []})
    log.close()
    records = read(log)
    assert [record["event"] for record in records] == ["user"]
    assert records[0]["text"] == "sit" and records[0]["ts"]


def test_debug_keeps_the_detail_and_echoes_each_entry(tmp_path):
    shown = []
    log = SessionLog(debug=True, directory=tmp_path, echo=shown.append)
    log.log("tool_call", name="perform_action", raw_arguments='{"action": "sit"}')
    log.trace("delta", chunk={"choices": []})
    log.close()
    assert [record["event"] for record in read(log)] == ["tool_call", "delta"]
    assert len(shown) == 1 and '"perform_action"' in shown[0]


def test_log_directory_comes_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIDGE_LOG_DIR", str(tmp_path / "elsewhere"))
    log = SessionLog()
    log.log("session", mcp_url="http://127.0.0.1:8000/mcp")
    log.close()
    assert log.path.parent == tmp_path / "elsewhere"
    assert read(log)[0]["mcp_url"] == "http://127.0.0.1:8000/mcp"
