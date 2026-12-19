"""Placeholder protection for math/citations/code, and LaTeX escaping."""

from __future__ import annotations

import re
from collections.abc import Sequence

_PLACEHOLDER_RE = re.compile(r"@@P(\d+)@@")


def placeholder(index: int) -> str:
    return f"@@P{index}@@"


def find_placeholders(text: str) -> set[int]:
    return {int(m.group(1)) for m in _PLACEHOLDER_RE.finditer(text)}


def unmask(text: str, protected: Sequence[str]) -> str:
    """Replace @@Pn@@ with protected[n]. Raise if any placeholder is missing."""
    present = find_placeholders(text)
    missing = [i for i in range(len(protected)) if i not in present]
    if missing:
        raise ValueError(f"translator dropped placeholder(s): {missing}")
    if len(protected) == 0:
        return text

    def repl(m: re.Match[str]) -> str:
        return protected[int(m.group(1))]

    return _PLACEHOLDER_RE.sub(repl, text)


def mask_patterns(text: str, patterns: Sequence[str]) -> tuple[str, list[str]]:
    """Mask substrings matching any regex in `patterns` (for plain PDF text)."""
    if not patterns:
        return text, []
    combined = re.compile("|".join(f"(?:{p})" for p in patterns))
    protected: list[str] = []

    def repl(m: re.Match[str]) -> str:
        protected.append(m.group(0))
        return placeholder(len(protected) - 1)

    return combined.sub(repl, text), protected


# Patterns that must survive PDF-mode translation untouched.
PLAIN_TEXT_PATTERNS = (
    r"https?://\S+",
    r"www\.\S+",
    r"\[\d+(?:\s*[-–,]\s*\d+)*\]",
    r"`[^`]+`",
    r"\b10\.\d{4,}/\S+",
)

_LATEX_ESCAPES = {
    "\\": r"\textbackslash{}",
    "%": r"\%",
    "&": r"\&",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def escape_latex(text: str) -> str:
    """Escape a plain (already translated) string for inclusion in LaTeX."""
    return "".join(_LATEX_ESCAPES.get(ch, ch) for ch in text)
