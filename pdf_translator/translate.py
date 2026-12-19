"""Translation backends and placeholder-safe segment translation."""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Protocol

from .protect import PLAIN_TEXT_PATTERNS, find_placeholders, mask_patterns, unmask


class TranslationError(RuntimeError):
    pass


class Translator(Protocol):
    identity: str
    segments_done: int = 0

    def translate_segment(self, masked_text: str, system_prompt: str) -> str:
        ...


def build_system_prompt(glossary_prompt_text: str) -> str:
    return (
        "You are a professional translator of computer-science research papers "
        "(programming languages and systems verification) from English to "
        "Simplified Chinese.\n"
        "Rules:\n"
        "- Output ONLY the translation, with no explanation or quotation marks.\n"
        "- Preserve every @@Pn@@ placeholder EXACTLY as given (same digits, "
        "do not translate, renumber, or delete them).\n"
        "- Keep proper names, tool/language names, code identifiers, and "
        "numbered references unchanged.\n"
        "- Translate for accuracy and natural academic Chinese.\n"
        f"{glossary_prompt_text}"
    )


def translate_masked_text(
    masked_text: str,
    protected: list[str],
    translator: Translator,
    system_prompt: str,
) -> str:
    """Translate masked text; verify all placeholders survive (one retry).
    Returns the still-masked translation."""
    result = translator.translate_segment(masked_text, system_prompt)
    translator.segments_done = getattr(translator, "segments_done", 0) + 1
    missing = set(range(len(protected))) - find_placeholders(result)
    if missing and protected:
        reminder = (
            system_prompt
            + "\nIMPORTANT: your previous output dropped placeholder(s) "
            + ", ".join(f"@@P{i}@@" for i in sorted(missing))
            + ". Repeat the translation preserving every placeholder exactly."
        )
        result = translator.translate_segment(masked_text, reminder)
        translator.segments_done = getattr(translator, "segments_done", 0) + 1
        missing = set(range(len(protected))) - find_placeholders(result)
    if missing:
        raise TranslationError(
            f"translator dropped placeholder(s) {sorted(missing)} "
            f"for segment starting: {masked_text[:120]!r}"
        )
    return result


def translate_with_placeholders(
    masked_text: str,
    protected: list[str],
    translator: Translator,
    system_prompt: str,
) -> str:
    """Translate masked text and restore placeholders to their originals."""
    result = translate_masked_text(masked_text, protected, translator, system_prompt)
    return unmask(result, protected)


def translate_plain_text(
    text: str, translator: Translator, system_prompt: str
) -> str:
    """Translate plain (PDF-extracted) text, protecting URLs/citations/code."""
    if not any(ch.isalpha() for ch in text):
        return text
    masked, protected = mask_patterns(text, PLAIN_TEXT_PATTERNS)
    return translate_with_placeholders(masked, protected, translator, system_prompt)


class EchoTranslator:
    """Identity translator: no network, for pipeline smoke tests."""

    identity = "echo"
    segments_done = 0

    def translate_segment(self, masked_text: str, system_prompt: str) -> str:
        return masked_text


class OpenAICompatibleTranslator:
    """Any /chat/completions endpoint: OpenAI, DeepSeek, Anthropic's
    OpenAI-compatible endpoint, local Ollama/vLLM, etc."""

    segments_done = 0

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        timeout: int = 180,
        max_retries: int = 3,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries
        self.identity = f"openai-compat:{base_url.rstrip('/')}:{model}"

    @classmethod
    def from_env(
        cls, model: str | None = None, base_url: str | None = None
    ) -> "OpenAICompatibleTranslator":
        api_key = os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise TranslationError(
                "no API key: set LLM_API_KEY (or OPENAI_API_KEY), or use --translator echo"
            )
        base = (
            base_url
            or os.environ.get("LLM_BASE_URL")
            or os.environ.get("OPENAI_BASE_URL")
            or "https://api.openai.com/v1"
        )
        mdl = model or os.environ.get("LLM_MODEL") or "gpt-4o-mini"
        return cls(api_key=api_key, base_url=base, model=mdl)

    def translate_segment(self, masked_text: str, system_prompt: str) -> str:
        payload = {
            "model": self.model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": masked_text},
            ],
        }
        body = json.dumps(payload).encode("utf-8")
        last_err: Exception | None = None
        for attempt in range(self.max_retries):
            req = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                return data["choices"][0]["message"]["content"].strip()
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:500]
                last_err = TranslationError(f"LLM API HTTP {e.code}: {detail}")
                if e.code not in (429, 500, 502, 503, 504):
                    raise last_err from e
            except (urllib.error.URLError, TimeoutError, KeyError, IndexError) as e:
                last_err = TranslationError(f"LLM API request failed: {e}")
            if attempt + 1 < self.max_retries:
                time.sleep(2**attempt)
        raise last_err or TranslationError("LLM API request failed")


class CachingTranslator:
    """Wrap a translator with a JSON on-disk cache so reruns resume cheaply."""

    def __init__(self, inner: Translator, cache_path: str | Path) -> None:
        self.inner = inner
        self.identity = getattr(inner, "identity", type(inner).__name__)
        self.segments_done = 0
        self.cache_path = Path(cache_path)
        self._cache: dict[str, str] = {}
        if self.cache_path.exists():
            try:
                self._cache = json.loads(
                    self.cache_path.read_text(encoding="utf-8")
                )
            except (json.JSONDecodeError, OSError):
                self._cache = {}

    def translate_segment(self, masked_text: str, system_prompt: str) -> str:
        key = hashlib.sha256(
            f"{self.identity}\n{system_prompt}\n{masked_text}".encode("utf-8")
        ).hexdigest()
        if key in self._cache:
            return self._cache[key]
        result = self.inner.translate_segment(masked_text, system_prompt)
        self._cache[key] = result
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(self._cache, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        return result
