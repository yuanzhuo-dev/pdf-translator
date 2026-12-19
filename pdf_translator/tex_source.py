"""Translate LaTeX source in place: prose is translated segment by segment,
while commands, math, figures, citations, code, etc. are kept verbatim."""

from __future__ import annotations

import re
import shutil
import tarfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .protect import placeholder
from .translate import Translator, translate_masked_text

PROTECTED_ENVS = {
    "equation", "equation*", "align", "align*", "alignat", "alignat*",
    "gather", "gather*", "multline", "multline*", "eqnarray", "eqnarray*",
    "displaymath", "math", "figure", "figure*", "table", "table*",
    "tabular", "tabularx", "lstlisting", "verbatim", "Verbatim", "minted",
    "tikzpicture", "algorithm", "algorithmic", "thebibliography",
}

# Commands kept wholly verbatim, braced arguments included.
KEEP_COMMANDS = {
    "cite", "citep", "citet", "parencite", "autocite", "footcite",
    "fullcite", "ref", "eqref", "autoref", "pageref", "label", "cref", "Cref",
    "eqref", "includegraphics", "input", "include", "bibliography",
    "bibliographystyle", "usepackage", "documentclass", "url",
    "texttt", "textsf", "textmono", "lstinline", "verb", "mbox", "fbox",
    "color", "definecolor", "setlength", "addtolength", "vspace", "hspace",
    "newcommand", "renewcommand", "providecommand", "def", "let", "newenvironment",
    "renewenvironment", "lstset", "lstdefinestyle", "lstinputlisting",
    "hypersetup", "settopmatter", "acmConference", "acmYear", "acmDOI",
    "acmISBN", "copyrightyear", "copyright", "setcopyright", "keywords",
    "ccsdesc", "printccs", "printacmref", "affiliation", "institution",
    "author", "authorrunning",
    "city", "country", "postcode", "streetaddress", "email", "orcid",
    "correspondingauthor", "authornote", "proofnote",
}

BLANK_LINE_RE = re.compile(r"(\n[ \t]*\r?\n)")


@dataclass
class Token:
    kind: str  # "text" | "raw"
    value: str


@dataclass
class SourceResult:
    main_tex: Path
    tex_files: int
    segments: int


def _find_balanced(s: str, start: int) -> tuple[int, int]:
    """s[start] == '{'. Return (index of matching '}', index after it)."""
    depth = 0
    i = start
    while i < len(s):
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i, i + 1
        i += 1
    return len(s), len(s)


def _find_optional(s: str, start: int) -> int:
    """s[start] == '['. Return index just after the matching ']'."""
    depth = 0
    i = start
    while i < len(s):
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(s)


def _parse_braced(s: str, pos: int) -> tuple[int, int] | None:
    """Skip spaces/tabs then parse {...} at pos. Return (content_end, after)."""
    j = pos
    while j < len(s) and s[j] in " \t":
        j += 1
    if j < len(s) and s[j] == "{":
        content_end, after = _find_balanced(s, j)
        return content_end, after
    return None


def _consume_protected_env(s: str, start: int, env: str) -> int:
    """From just after \\begin{env}, return index after matching \\end{env}."""
    pattern = re.compile(r"\\(begin|end)\{" + re.escape(env) + r"\}")
    depth = 1
    for m in pattern.finditer(s, start):
        if m.group(1) == "begin":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return m.end()
    return len(s)


def tokenize_tex(s: str) -> list[Token]:
    tokens: list[Token] = []
    buf: list[str] = []

    def flush_text() -> None:
        if buf:
            tokens.append(Token("text", "".join(buf)))
            buf.clear()

    def emit_raw(value: str) -> None:
        flush_text()
        tokens.append(Token("raw", value))

    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "%":
            j = s.find("\n", i)
            j = n if j == -1 else j
            emit_raw(s[i:j])
            i = j
            continue
        if ch == "$":
            if s.startswith("$$", i):
                j = s.find("$$", i + 2)
                j = n if j == -1 else j + 2
            else:
                j = i + 1
                while j < n:
                    if s[j] == "\\":
                        j += 2
                        continue
                    if s[j] == "$":
                        j += 1
                        break
                    j += 1
            emit_raw(s[i:j])
            i = j
            continue
        if ch == "~":
            emit_raw("~")
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            nxt = s[i + 1]
            if not (nxt.isalpha() or nxt == "@"):
                # \{ \} \\ \, \[ \] \( \) etc.
                if nxt == "[":
                    j = s.find("\\]", i + 2)
                    j = n if j == -1 else j + 2
                elif nxt == "(":
                    j = s.find("\\)", i + 2)
                    j = n if j == -1 else j + 2
                else:
                    j = i + 2
                emit_raw(s[i:j])
                i = j
                continue
            j = i + 1
            while j < n and (s[j].isalpha() or s[j] == "@"):
                j += 1
            name = s[i + 1:j]
            if j < n and s[j] == "*":
                j += 1
            # \verb|...| / \lstinline|...| style: delimiter-quoted verbatim
            # content is a single protected unit (it may contain %, _, etc.).
            if name in ("verb", "Verb", "lstinline"):
                k = j
                if k < n and s[k] == "[":
                    k = _find_optional(s, k)
                if k < n and s[k] not in "{ \t\r\n" and not s[k].isalpha():
                    delim = s[k]
                    end = s.find(delim, k + 1)
                    nl = s.find("\n", k + 1)
                    if end == -1 or (nl != -1 and nl < end):
                        end = nl if nl != -1 else n
                    else:
                        end += 1
                    emit_raw(s[i:end])
                    i = end
                    continue
            # \begin{env} / \end{env}
            if name in ("begin", "end"):
                parsed = _parse_braced(s, j)
                if parsed is None:
                    emit_raw(s[i:j])
                    i = j
                    continue
                content_end, after = parsed
                env = s[s.index("{", i, content_end) + 1:content_end].strip()
                if name == "begin" and env in PROTECTED_ENVS:
                    end = _consume_protected_env(s, after, env)
                    emit_raw(s[i:end])
                    i = end
                else:
                    emit_raw(s[i:after])
                    i = after
                continue
            # optional [...] argument
            pos = j
            k = pos
            while k < n and s[k] in " \t":
                k += 1
            opt_end = _find_optional(s, k) if k < n and s[k] == "[" else pos
            parsed = _parse_braced(s, opt_end)
            if parsed is None:
                emit_raw(s[i:opt_end])
                i = opt_end
                continue
            content_end, after = parsed
            # locate the '{' that starts this argument
            arg_open = s.find("{", opt_end, content_end + 1)
            if name in KEEP_COMMANDS:
                emit_raw(s[i:after])
                i = after
                continue
            if name == "href":
                second = _parse_braced(s, after)
                if second is None:
                    emit_raw(s[i:after])
                    i = after
                    continue
                c2, a2 = second
                open2 = s.find("{", after, c2 + 1)
                emit_raw(s[i:open2 + 1])
                tokens.extend(tokenize_tex(s[open2 + 1:c2]))
                emit_raw("}")
                i = a2
                continue
            # Default (incl. \section, \emph, \textbf, unknown commands):
            # keep the command, translate inside its first braced argument.
            emit_raw(s[i:arg_open + 1])
            tokens.extend(tokenize_tex(s[arg_open + 1:content_end]))
            emit_raw("}")
            i = after
            continue
        buf.append(ch)
        i += 1
    flush_text()
    return tokens


def _split_paragraphs(tokens: list[Token]) -> list[list[Token]]:
    paragraphs: list[list[Token]] = []
    current: list[Token] = []
    for tok in tokens:
        if tok.kind == "raw":
            current.append(tok)
            continue
        parts = BLANK_LINE_RE.split(tok.value)
        for idx, part in enumerate(parts):
            if not part:
                continue
            if idx % 2 == 1:  # blank-line separator ends the paragraph
                current.append(Token("raw", part))
                paragraphs.append(current)
                current = []
            else:
                current.append(Token("text", part))
    if current:
        paragraphs.append(current)
    return paragraphs


def _join(tokens: list[Token]) -> str:
    return "".join(t.value for t in tokens)


_PLACEHOLDER_RE = re.compile(r"@@P(\d+)@@")
_BARE_CONTROL_WORD_RE = re.compile(r"\\[a-zA-Z@]+\*?$")


def _is_cjk(ch: str) -> bool:
    return (
        "㐀" <= ch <= "鿿"
        or "\uf900" <= ch <= "\ufaff"
        or "　" <= ch <= "〿"
        or "＀" <= ch <= "￯"
    )


def _restore_placeholders(masked_result: str, protected: list[str]) -> str:
    """Restore placeholders, inserting a {} barrier when a bare control word
    (e.g. \\rust, \\verus) ends up immediately before a CJK character.
    XeTeX treats CJK characters as letters, so `\\rust将...` would be read
    as a single (undefined) control sequence; `\\rust{}将...` is safe."""

    def repl(m: re.Match[str]) -> str:
        value = protected[int(m.group(1))]
        following = masked_result[m.end():m.end() + 1]
        if following and _is_cjk(following) and _BARE_CONTROL_WORD_RE.search(value):
            return value + "{}"
        return value

    return _PLACEHOLDER_RE.sub(repl, masked_result)


def translate_tex_body(
    body: str, translator: Translator, system_prompt: str
) -> str:
    out: list[str] = []
    for para in _split_paragraphs(tokenize_tex(body)):
        plain = "".join(t.value for t in para if t.kind == "text")
        if len(re.findall(r"[A-Za-z]", plain)) < 3:
            out.append(_join(para))
            continue
        protected: list[str] = []
        masked_parts: list[str] = []
        for tok in para:
            if tok.kind == "text":
                masked_parts.append(tok.value)
            else:
                masked_parts.append(placeholder(len(protected)))
                protected.append(tok.value)
        masked = "".join(masked_parts)
        if any(0xDC80 <= ord(c) <= 0xDCFF for c in masked):
            out.append(_join(para))  # undecodable bytes: leave untouched
            continue
        masked_result = translate_masked_text(
            masked, protected, translator, system_prompt
        )
        out.append(_restore_placeholders(masked_result, protected))
    return "".join(out)


def _translate_preamble_title(
    pre: str, cmd: str, translator: Translator, system_prompt: str
) -> str:
    m = re.search(r"\\" + cmd + r"(?![a-zA-Z])", pre)
    if not m:
        return pre
    pos = m.end()
    k = pos
    while k < len(pre) and pre[k] in " \t":
        k += 1
    if k < len(pre) and pre[k] == "[":
        pos = _find_optional(pre, k)
    parsed = _parse_braced(pre, pos)
    if parsed is None:
        return pre
    content_end, _after = parsed
    arg_open = pre.find("{", pos, content_end + 1)
    arg = pre[arg_open + 1:content_end]
    new_arg = translate_tex_body(arg, translator, system_prompt)
    return pre[:arg_open + 1] + new_arg + pre[content_end:]


def translate_tex_document(
    text: str, translator: Translator, system_prompt: str
) -> str:
    idx = text.find("\\begin{document}")
    if idx == -1:
        raise ValueError("no \\begin{document} found; not a LaTeX document")
    pre, rest = text[:idx], text[idx:]
    m = re.search(r"\\end\{document\}", rest)
    if m:
        body, post = rest[:m.start()], rest[m.start():]
    else:
        body, post = rest, ""
    pre = _translate_preamble_title(pre, "title", translator, system_prompt)
    pre = _translate_preamble_title(pre, "subtitle", translator, system_prompt)
    return pre + translate_tex_body(body, translator, system_prompt) + post


def inject_cjk(
    text: str,
    serif_font: str,
    sans_font: str,
    cjk_scale: float = 0.92,
    line_spread: float = 1.15,
) -> str:
    """Add xeCJK setup (once) before \\begin{document}; drop inputenc/fontenc.
    CJK glyphs are scaled down slightly (Scale) since they look larger than
    Latin glyphs at the same point size."""
    text = re.sub(
        r"(?m)^([ \t]*)\\usepackage(?:\[[^\]]*\])?\{(?:inputenc|fontenc)\}[^\n]*$",
        r"\1% (disabled for XeLaTeX by pdf-translator)",
        text,
    )
    if "xeCJK" in text:
        return text
    block = (
        "\n% --- CJK support added by pdf-translator ---\n"
        "\\usepackage{xeCJK}\n"
        f"\\setCJKmainfont[Scale={cjk_scale}]{{{serif_font}}}\n"
        f"\\setCJKsansfont[Scale={cjk_scale}]{{{sans_font}}}\n"
        f"\\setCJKmonofont[Scale={cjk_scale}]{{{sans_font}}}\n"
        f"\\linespread{{{line_spread}}}\n"
        # acmart raises a ClassError at \\end{document} if \\baselinestretch
        # differs from the value it saved at class-load time. Sync its saved
        # copy (when present) so the requested line spread is accepted.
        "% acmart: sync saved \\baselinestretch after \\linespread\n"
        "\\makeatletter\\@ifundefined{ACM@origbaselinestretch}{}{"
        "\\let\\ACM@origbaselinestretch\\baselinestretch}\\makeatother\n"
    )
    idx = text.find("\\begin{document}")
    if idx == -1:
        return text + block
    return text[:idx] + block + text[idx:]


def _safe_extract_tar(tar_path: Path, dest: Path) -> None:
    dest_resolved = dest.resolve()
    with tarfile.open(tar_path, "r:*") as tf:
        for member in tf.getmembers():
            target = (dest_resolved / member.name).resolve()
            if not str(target).startswith(str(dest_resolved) + os_sep()):
                continue
            if member.issym() or member.islnk():
                link_target = (dest_resolved / member.linkname).resolve()
                if not str(link_target).startswith(str(dest_resolved) + os_sep()):
                    continue
            tf.extract(member, dest_resolved)


def os_sep() -> str:
    import os

    return os.sep


def download_arxiv_source(arxiv_id: str, dest_tar: Path) -> Path:
    if not re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", arxiv_id):
        raise ValueError(f"invalid arXiv id: {arxiv_id!r}")
    dest_tar.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://arxiv.org/e-print/{arxiv_id}"
    with urllib.request.urlopen(url, timeout=120) as resp:
        dest_tar.write_bytes(resp.read())
    return dest_tar


def _stage_source(source: Path, out_dir: Path) -> None:
    if source.is_file() and source.suffix in (".gz", ".tgz", ".tar") or (
        source.is_file() and source.name.endswith(".tar.gz")
    ):
        _safe_extract_tar(source, out_dir)
    elif source.is_dir():
        shutil.copytree(
            source, out_dir, dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(".git", "__pycache__"),
        )
    else:
        raise ValueError(f"source must be a directory or tarball: {source}")


def find_main_tex(root: Path) -> Path:
    candidates: list[Path] = []
    for tex in sorted(root.rglob("*.tex")):
        try:
            head = tex.read_text(encoding="utf-8", errors="ignore")[:200_000]
        except OSError:
            continue
        if "\\documentclass" in head:
            candidates.append(tex)
    if not candidates:
        raise ValueError(f"no .tex file with \\documentclass under {root}")
    for preferred in ("paper.tex", "main.tex"):
        for c in candidates:
            if c.name == preferred:
                return c
    return sorted(candidates, key=lambda p: (len(p.parts), str(p)))[0]


def _resolve_input(from_file: Path, name: str) -> Path | None:
    name = name.strip()
    candidates = [from_file.parent / name]
    if not Path(name).suffix:
        candidates.append(from_file.parent / (name + ".tex"))
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _classify_tex_files(main_tex: Path) -> tuple[list[Path], set[Path]]:
    """Follow \\input/\\include from the main file. Files included before
    \\begin{document} are preamble fragments (left verbatim); files included
    in the body are prose fragments to translate. Returns (body_files,
    visited_resolved_paths)."""
    body_files: list[Path] = []
    visited: set[Path] = set()

    def visit(path: Path, context: str, is_main: bool = False) -> None:
        resolved = path.resolve()
        if resolved in visited:
            return
        visited.add(resolved)
        if context == "body" and not is_main:
            body_files.append(path)
        try:
            text = path.read_text(encoding="utf-8", errors="surrogateescape")
        except OSError:
            return
        begin_idx = text.find("\\begin{document}")
        for m in re.finditer(r"\\(?:input|include)\s*\{([^}]+)\}", text):
            child = _resolve_input(path, m.group(1))
            if child is None:
                continue
            if is_main and begin_idx != -1:
                child_context = "body" if m.start() > begin_idx else "pre"
            else:
                child_context = context
            visit(child, child_context)

    visit(main_tex, "pre", is_main=True)
    return body_files, visited


def translate_tex_source(
    source: str | Path,
    out_dir: str | Path,
    translator: Translator,
    system_prompt: str,
    serif_font: str,
    sans_font: str,
) -> SourceResult:
    src = Path(source)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    _stage_source(src, out)
    main_tex = find_main_tex(out)
    tex_files = sorted(out.rglob("*.tex"))
    body_files, visited = _classify_tex_files(main_tex)
    before = getattr(translator, "segments_done", 0)

    def rewrite(path: Path, new_text: str) -> None:
        old = path.read_text(encoding="utf-8", errors="surrogateescape")
        if new_text != old:
            path.write_text(new_text, encoding="utf-8", errors="surrogateescape")

    main_text = main_tex.read_text(encoding="utf-8", errors="surrogateescape")
    rewrite(
        main_tex,
        inject_cjk(
            translate_tex_document(main_text, translator, system_prompt),
            serif_font, sans_font,
        ),
    )
    for tex_path in body_files:
        text = tex_path.read_text(encoding="utf-8", errors="surrogateescape")
        rewrite(tex_path, translate_tex_body(text, translator, system_prompt))
    # Orphan .tex files not reachable via \input: translate only if they
    # look like prose fragments (contain sectioning or an abstract).
    for tex_path in tex_files:
        if tex_path.resolve() in visited:
            continue
        text = tex_path.read_text(encoding="utf-8", errors="surrogateescape")
        if re.search(r"\\(?:section|subsection|subsubsection|chapter)\b|\\begin\{abstract\}", text):
            rewrite(tex_path, translate_tex_body(text, translator, system_prompt))
    segments = getattr(translator, "segments_done", 0) - before
    return SourceResult(main_tex=main_tex, tex_files=len(tex_files), segments=segments)
