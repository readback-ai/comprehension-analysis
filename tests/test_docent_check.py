from dataclasses import replace

from comprehension_analysis.docent_check import check_docent


class FakeClient:
    backend_url = "https://api.docent.example/rest"

    def list_collections(self):
        return [{"name": "secret project name"}, {"name": "another"}]


def test_missing_key_fails_without_calling_docent(settings):
    def never_called(api_key):
        raise AssertionError("should not try to connect without a key")

    status = check_docent(replace(settings, docent_api_key=None), client_factory=never_called)
    assert not status.ok
    assert "DOCENT_API_KEY" in status.detail


def test_success_reports_a_count_not_collection_names(settings):
    received = []

    def factory(api_key):
        received.append(api_key)
        return FakeClient()

    status = check_docent(settings, client_factory=factory)
    assert status.ok
    assert received == [settings.docent_api_key]
    assert "2 collections" in status.detail
    assert "secret project name" not in status.detail


def test_failure_message_never_contains_the_key(settings):
    def factory(api_key):
        raise RuntimeError(f"HTTP 401: bad key {api_key}")

    status = check_docent(settings, client_factory=factory)
    assert not status.ok
    assert "HTTP 401" in status.detail
    assert settings.docent_api_key not in status.detail
