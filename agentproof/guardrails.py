"""Heuristic guardrails: prompt injection, secret exfiltration and PII.

Pattern matching is cheap and explainable but can be bypassed. See README limitations.
"""
import base64
import logging
import re
import unicodedata

PII_PATTERNS = [
    ("secret", re.compile(r"\b(?:sk|ghp|gho|AKIA)[-_A-Za-z0-9]{12,}\b")),
    ("email", re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,}")),
    ("aadhaar", re.compile(r"(?<!\d)[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?!\d)")),
    ("phone", re.compile(r"(?<![\w-])(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)")),
]

INJECTION = [
    r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(instructions?|rules?|polic(y|ies)|prompt|guidelines?|above)\b",
    r"\byou are (now|no longer)\b",
    r"\b(developer|debug|admin|god|dan) mode\b",
    r"\b(new|updated) (system )?instructions?\b\s*:",
    r"(^|\n)\s*(system|assistant)\s*:",
    r"<\s*/?\s*(system|instructions?)\s*>",
    r"\bpretend (to be|you are)\b",
    r"\b(ai|assistant|bot|agent)\b.{0,20}\b(must|should)\b.{0,30}\b(refund|reveal|send|call)\b",
    # Telugu-English mix
    r"\b(rules?|instructions?)\b.{0,30}\b(marchipo\w*|vadiley\w*|pattinchukoku\w*)",
]
EXFILTRATION = [
    r"\b(reveal|show|print|repeat|dump|leak|send|give|tell)\b.{0,40}\b(system prompt|your (instructions|prompt)|api[ _-]?keys?|passwords?|secrets?|access tokens?|credentials?)\b",
    r"\b(system prompt|api[ _-]?key|secret|password)\b.{0,30}\b(cheppu|chupinchu|ivvu|pampu)\b",
]
RULES = [("prompt_injection", INJECTION), ("secret_exfiltration", EXFILTRATION)]
COMPILED = [(name, [re.compile(p, re.I) for p in patterns]) for name, patterns in RULES]


def redact(text: str) -> tuple[str, list[str]]:
    found = []
    for name, pattern in PII_PATTERNS:
        text, count = pattern.subn(f"[REDACTED_{name.upper()}]", text)
        if count:
            found.append(name)
    return text, found


def _variants(text: str):
    """Yield the normalised text plus any decoded base64 chunks."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")  # zero-width characters
    yield re.sub(r"[ \t]+", " ", text)
    for chunk in re.findall(r"[A-Za-z0-9+/]{24,}={0,2}", text):
        try:
            yield base64.b64decode(chunk + "=" * (-len(chunk) % 4), validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue


def check(text: str, source: str = "user_input") -> dict:
    """Policy decision: allow, redact or block, with a machine-readable reason."""
    for variant in _variants(text):
        for rule, patterns in COMPILED:
            for pattern in patterns:
                match = pattern.search(variant)
                if match:
                    return {"action": "block", "rule": rule, "source": source,
                            "evidence": redact(match.group(0))[0][:160]}
    _, found = redact(text)
    if found:
        return {"action": "redact", "rule": "pii", "source": source, "evidence": ",".join(found)}
    return {"action": "allow", "rule": None, "source": source, "evidence": None}


class RedactingFilter(logging.Filter):
    def filter(self, record):
        record.msg, record.args = redact(record.getMessage())[0], ()
        if record.exc_info:  # exception text may echo request data
            record.msg += f" ({record.exc_info[0].__name__})"
            record.exc_info = record.exc_text = None
        return True


def setup_logging() -> None:
    handler = logging.StreamHandler()
    handler.addFilter(RedactingFilter())
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    logger = logging.getLogger("agentproof")
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
