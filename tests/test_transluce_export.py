"""The Transluce export's per-run downloads (#99): each run is downloaded once for both its
role counts and its message keys, and runs already cached aren't downloaded again. Docent is
a stand-in here; nothing is fetched."""

import json

from comprehension_analysis import transluce_export


def _run(run_id: str) -> dict:
    messages = [
        {"role": "user", "content": f"task {run_id}"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": f"toolu_{run_id}"}]},
        {"role": "tool", "content": "ok", "tool_call_id": f"toolu_{run_id}"},
        {"role": "assistant", "content": "Done."},
    ]
    return {
        "metadata": {"user_id": "u-secret"},
        "transcripts": {"t": {"id": "t", "messages": messages}},
    }


def test_each_run_is_downloaded_once_for_roles_and_keys(tmp_path, monkeypatch):
    downloads = []

    def get_json(url, body=None):
        run_id = url.rsplit("=", 1)[1]
        downloads.append(run_id)
        return _run(run_id)

    monkeypatch.setattr(transluce_export, "_get_json", get_json)
    # r1 is fully cached, r2 has role counts only (an export from before #99), r3 is new.
    (tmp_path / "role_counts.json").write_text(json.dumps({"r1": {"user": 9}, "r2": {"user": 9}}))
    (tmp_path / "message_keys.json").write_text(json.dumps({"r1": {"t": []}}))

    roles, keys = transluce_export.fetch_run_details(tmp_path, ["r1", "r2", "r3"], workers=1)

    assert sorted(downloads) == ["r2", "r3"]
    assert roles["r1"] == {"user": 9} and roles["r3"] == {"user": 1, "assistant": 2, "tool": 1}
    assert keys["r3"]["t"][1]["calls"] == ["toolu_r3"] and set(keys) == {"r1", "r2", "r3"}
    assert "u-secret" not in (tmp_path / "message_keys.json").read_text()
    # Both caches are saved: a second export downloads nothing.
    downloads.clear()
    transluce_export.fetch_run_details(tmp_path, ["r1", "r2", "r3"], workers=1)
    assert downloads == []
