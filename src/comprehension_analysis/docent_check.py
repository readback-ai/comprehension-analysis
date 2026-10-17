"""Check that we can reach hosted Docent with our API key."""

from __future__ import annotations

import io
from dataclasses import dataclass

from comprehension_analysis.config import Settings


@dataclass(frozen=True)
class DocentStatus:
    ok: bool
    detail: str


def check_docent(settings: Settings) -> DocentStatus:
    """Authenticate and list collections. Reports only a count, never names or keys."""
    if not settings.docent_api_key:
        return DocentStatus(ok=False, detail="DOCENT_API_KEY is not set; add it to your .env")
    try:
        from docent import Docent  # imported here because the SDK is slow to import

        # Creating the client authenticates the key; its log output goes nowhere.
        client = Docent(api_key=settings.docent_api_key, log_stream=io.StringIO())
        n_collections = len(client.list_collections())
    except Exception as exc:
        return DocentStatus(ok=False, detail=settings.redact(f"{type(exc).__name__}: {exc}"))
    return DocentStatus(
        ok=True,
        detail=f"connected to {client.backend_url}, {n_collections} collections visible",
    )
