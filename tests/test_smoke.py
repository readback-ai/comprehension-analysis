import io
from dataclasses import replace

from conftest import FAKE_DOCENT_KEY, FAKE_HF_TOKEN, FAKE_SESSION_IDS

from comprehension_analysis.docent_check import DocentStatus
from comprehension_analysis.smoke import run

DOCENT_OK = DocentStatus(ok=True, detail="connected to https://api.docent.example/rest, 3 seen")
DOCENT_DOWN = DocentStatus(ok=False, detail="HTTP 401: unauthorized")


def run_smoke(settings, fetch, docent_status):
    out = io.StringIO()
    code = run(settings, out=out, fetch=fetch, docent_check=lambda s: docent_status)
    return code, out.getvalue()


def assert_nothing_sensitive(output):
    for secret in (FAKE_HF_TOKEN, FAKE_DOCENT_KEY, *FAKE_SESSION_IDS):
        assert secret not in output


def test_passes_and_prints_counts(settings, sessions_parquet):
    code, output = run_smoke(settings, lambda s: sessions_parquet, DOCENT_OK)
    assert code == 0
    assert "SWE-chat: SALT-NLP/SWE-chat @ f66cca95" in output
    assert "4 sessions, 2 labelled Claude Code" in output
    assert "Docent: OK" in output
    assert "Smoke test passed." in output
    assert "not the pinned release" not in output
    assert_nothing_sensitive(output)


def test_hugging_face_failure_fails_with_a_hint_and_no_token(settings):
    def failing_fetch(s):
        raise PermissionError(f"403 gated repo, token {s.hf_token} not authorized")

    code, output = run_smoke(settings, failing_fetch, DOCENT_OK)
    assert code == 1
    assert "FAILED: PermissionError" in output
    assert "accepted the dataset's terms" in output
    assert "Smoke test failed." in output
    assert_nothing_sensitive(output)


def test_docent_failure_fails_the_smoke_test(settings, sessions_parquet):
    code, output = run_smoke(settings, lambda s: sessions_parquet, DOCENT_DOWN)
    assert code == 1
    assert "Docent: FAILED: HTTP 401" in output
    assert_nothing_sensitive(output)


def test_flags_a_release_other_than_the_pinned_one(settings, sessions_parquet):
    mirror = replace(settings, swe_chat_repo_id="someone/mirror", swe_chat_revision="b" * 40)
    code, output = run_smoke(mirror, lambda s: sessions_parquet, DOCENT_OK)
    assert code == 0
    assert "not the pinned release" in output
