import re
from typing import Any


_SCRUB_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # OpenAI / Anthropic / DeepSeek / Groq / GitHub / Google API keys & tokens
    (re.compile(r"\bsk-(?:proj-|ant-[a-z0-9_-]*|live-|test-)?[A-Za-z0-9_-]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{25,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]{16,}"), r"\1 [REDACTED_TOKEN]"),
    (re.compile(r"(?i)\b(Cookie|Set-Cookie)\s*:\s*[^\r\n]+"), r"\1: [REDACTED_COOKIE]"),
    # Generic key-value credentials
    (
        re.compile(
            r"(?i)\b(password|passwd|wachtwoord|secret|api[_-]?key|access[_-]?token|refresh[_-]?token)\s*([:=])\s*[^\s,;\'\"]+"
        ),
        r"\1\2 [REDACTED_SECRET]",
    ),
    # Email addresses (basis PII)
    (re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"), "[REDACTED_EMAIL]"),
)


def scrub_text_with_stats(text: str) -> tuple[str, int]:
    """Scrub secrets and PII from text and return (scrubbed_text, redaction_count)."""
    if not text:
        return "", 0
    scrubbed = str(text)
    total_redactions = 0
    for pattern, replacement in _SCRUB_PATTERNS:
        scrubbed, count = pattern.subn(replacement, scrubbed)
        total_redactions += count
    return scrubbed, total_redactions


def scrub_data(text: str) -> str:
    """
    Verwijdert API keys, tokens, cookies, wachtwoorden en andere gevoelige patronen (PII).
    Dit is de verplichte stap voordat data naar Tier 1 of 2 (Cloud) gaat.
    """
    scrubbed, _ = scrub_text_with_stats(text)
    return scrubbed


def scrub_history_messages(
    history: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None,
) -> tuple[list[dict[str, Any]], int]:
    """Return a shallow-copied list of chat history messages with text fields scrubbed."""
    if not history:
        return [], 0
    cleaned: list[dict[str, Any]] = []
    total = 0
    for item in history:
        if not isinstance(item, dict):
            continue
        copy_item = dict(item)
        content = copy_item.get("content")
        if isinstance(content, str):
            scrubbed, count = scrub_text_with_stats(content)
            copy_item["content"] = scrubbed
            total += count
        cleaned.append(copy_item)
    return cleaned, total


if __name__ == "__main__":
    test_text = (
        "Login met admin en password: MijnGeheim123. "
        "API Key: " + "sk-" + "abcdefghijklmnopqrstuvwxyz123456. Contact: piet@puk.nl"
    )
    print(f"Origineel: {test_text}")
    print(f"Gereinigd: {scrub_data(test_text)}")
