"""Opt-in Gemini credential check. No generation or candidate data."""

from candidate_feedback.settings import Settings


def check_connection(settings: Settings) -> None:
    if not settings.gemini_api_key:
        raise ValueError("Set GEMINI_API_KEY in your private .env or environment.")
    try:
        import httpx
    except ImportError:
        raise RuntimeError("Install the integrations extra to check Gemini.") from None

    key = settings.gemini_api_key.get_secret_value().strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("Invalid GEMINI_API_KEY format. Copy only the key value.")
    try:
        response = httpx.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            params={"pageSize": 1},
            headers={"x-goog-api-key": key},
            timeout=15,
            follow_redirects=False,
            trust_env=False,
        )
    except httpx.HTTPError:
        raise RuntimeError("Could not reach the Gemini API.") from None
    if response.status_code != 200:
        raise RuntimeError(f"Gemini check failed (HTTP {response.status_code}).")
