"""Hide secrets and home folders in text that is shown."""

from __future__ import annotations

import re

HIDDEN = "[hidden]"
_WORD = r"(?:token|secret|passw(?:or)?d|passwd|pwd|api[_-]?key|access[_-]?key|private[_-]?key|credential|auth(?!or(?!iz)))[\w.-]{0,60}"
_VALUE = r"(?:\\\"(?:[^\"\\]|\\[^\"])*\\\"|\"(?:\\.|[^\"\\])*\"|'[^']*'|[^\s\"'&;|]+)"
_RULES = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), HIDDEN),
    (re.compile(r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{12,}|\bgh[pousr]_[A-Za-z0-9]{16,}|\bgithub_pat_\w{16,}|\bglpat-[\w-]{12,}|\bxox[a-z]-[\w-]{8,}|\bhf_[A-Za-z0-9]{16,}|\bnpm_[A-Za-z0-9]{20,}|\bpypi-[\w-]{16,}|\bA(?:KIA|SIA)[A-Z0-9]{12,}|\bAIza[\w-]{20,}"), HIDDEN),
    (re.compile(r"\beyJ[\w-]{6,}\.[\w-]{6,}(?:\.[\w-]*)?"), HIDDEN),
    (re.compile(r"\b(Bearer|Basic|token)\s+[A-Za-z0-9._~+/=-]{8,}", re.I), rf"\1 {HIDDEN}"),
    (re.compile(r"(://)[^/\s:@]*:[^/\s@]+@"), rf"\1{HIDDEN}@"),
    (re.compile(rf"(--?[\w.-]{{0,60}}{_WORD}(?:\s+|=)){_VALUE}", re.I), rf"\1{HIDDEN}"),
    (re.compile(rf"({_WORD}(?:\\?[\"'])?\s*[=:]\s*)(?!\[hidden\]|(?:Bearer|Basic)\s){_VALUE}", re.I), rf"\1{HIDDEN}"),
    (re.compile(rf"(\s(?:-u|--user)(?:\s+|=)){_VALUE}"), rf"\1{HIDDEN}"),
    (re.compile(r"(\b(?:mysql|mysqldump|mariadb|sshpass)\b[^|;&]{0,200}?\s-p)\s?[^\s]+"), rf"\1{HIDDEN}"),
    (re.compile(r"[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)+"), "[address]"),
    (re.compile(r"(?:/Users|/home)/[^/\s\"']+|[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s\"']+"), "~"),
]


def mask(text: str, limit: int = 160) -> str:
    """One line of text without known kinds of secrets. This is pattern matching and can miss some."""
    text = text[:20000]
    for pattern, new in _RULES:
        text = pattern.sub(new, text)
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."
