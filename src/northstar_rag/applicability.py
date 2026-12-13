"""Conservative lexical matching for the approved support corpus."""

import re
import unicodedata
from collections.abc import Sequence

from .retrieval import SearchHit

_WORD = re.compile(r"[^\W_]+")
_CLAUSE = re.compile(
    r"[?!]+|\band\s+(?=(?:how|what|when|where|why|which|who|can|should|"
    r"does|is|replace|reset|report|correct|request)\b)",
    re.IGNORECASE,
)
_CONDITION = re.compile(
    r"\b(?:if|unless|because|after|before|during|within|without|while)\s+([^,;]+)"
)
_STOP_WORDS = frozenset(
    [
        "a",
        "about",
        "all",
        "am",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "got",
        "had",
        "has",
        "have",
        "how",
        "i",
        "in",
        "include",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "please",
        "must",
        "s",
        "should",
        "so",
        "some",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "up",
        "us",
        "use",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
        "handle",
        "help",
        "need",
        "northstar",
        "policy",
        "say",
        "tell",
        "want",
        "get",
    ]
)
_TOPICS = frozenset(
    [
        "absence",
        "assignment",
        "authentication",
        "cancellation",
        "discount",
        "duplicate",
        "extension",
        "incident",
        "invoice",
        "outage",
        "password",
        "personal",
        "refund",
        "subscription",
        "throttle",
    ]
)
_ALIASES = {
    word: canonical
    for canonical, words in (
        ("absence", "absences absent"),
        ("assign", "assigns assigned"),
        ("assignment", "assignments"),
        ("authentication", "authenticator authenticators mfa 2fa"),
        ("backoff", "backoffs"),
        ("bill", "bills"),
        ("cancel", "cancels cancelled canceled canceling cancelling"),
        ("cancellation", "cancellations"),
        ("client", "clients integration integrations"),
        ("correct", "correction correcting corrections corrected"),
        ("day", "days"),
        ("detail", "details"),
        ("device", "devices"),
        ("disruption", "disruptions"),
        ("email", "emails"),
        ("expire", "expires expired expiration expiring"),
        ("feature", "features"),
        ("identifier", "identifiers"),
        ("incident", "incidents"),
        ("invoice", "invoices"),
        ("key", "keys"),
        ("link", "links"),
        ("lost", "lose loses losing"),
        ("minute", "minutes"),
        ("outage", "outages unavailable"),
        ("password", "passwords"),
        ("post", "posts posted posting"),
        ("payment", "payments charge charges charged"),
        ("receive", "receiving received receives"),
        ("redact", "redacting redacted redacts redaction"),
        ("reference", "references"),
        ("refund", "refunds refunded refunding"),
        ("replace", "replaces replaced replacing replacement"),
        ("report", "reports reported reporting"),
        ("request", "requests requested requester requesting"),
        ("retry", "retries retrying attempts"),
        ("session", "sessions"),
        ("submit", "submitting submission submissions submitted"),
        ("throttle", "throttles throttled throttling"),
        ("ticket", "tickets"),
        ("time", "times"),
        ("token", "tokens"),
        ("transaction", "transactions"),
        ("update", "updates updating"),
        ("verify", "verifies verified verification"),
    )
    for word in words.split()
}
_PHRASES = tuple(
    (re.compile(rf"\b{pattern}\b"), replacement)
    for pattern, replacement in (
        (r"multi[\s-]+factor\s+authentication", "authentication"),
        (r"rate[\s-]+limit(?:s|ing|ed)?", "throttle"),
        (r"http\s+(?:status\s+)?(?=\d)", ""),
        (r"how\s+often", ""),
        (r"space\s+out", "wait"),
        (r"next\s+attempts?", "retry"),
        (r"payment\s+details?", "payment reference"),
        (r"report(?:ing|ed|s)?\s+(?:a\s+)?duplicate", "request duplicate"),
    )
)


def _words(text: str) -> tuple[str, ...]:
    text = unicodedata.normalize("NFKC", text).casefold()
    for pattern, replacement in _PHRASES:
        text = pattern.sub(replacement, text)
    return tuple(
        _ALIASES.get(word, word)
        for word in _WORD.findall(text)
        if word not in _STOP_WORDS
    )


def matching_evidence(
    question: str, hits: Sequence[SearchHit], min_coverage: float
) -> tuple[SearchHit, ...]:
    """Require every clause to find a paragraph that covers its main terms."""
    evidence = [
        (set(_words(hit.chunk.text)), set(_words(hit.chunk.title)))
        for hit in hits
    ]
    selected = set()
    for clause in _CLAUSE.split(question):
        words = set(_words(clause))
        if not words:
            continue
        required = {word for word in words if word.isdecimal()} | (
            words & _TOPICS
        )
        condition = {
            word
            for phrase in _CONDITION.findall(clause.casefold())
            for word in _words(phrase)
        }
        matches = set()
        for position, (body, title) in enumerate(evidence):
            covered = body | title
            if (
                len(words & body) >= min(2, len(words))
                and required <= covered
                and condition <= body
                and len(words & covered) / len(words) >= min_coverage
            ):
                matches.add(position)
        if not matches:
            return ()
        selected.update(matches)
    return tuple(
        hit for position, hit in enumerate(hits) if position in selected
    )
