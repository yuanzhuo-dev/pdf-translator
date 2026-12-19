"""Render a Document to LaTeX via a marker template, and compile it."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .models import Document
from .protect import escape_latex

# Microsoft YaHei is preferred for both main and sans CJK text; fall back to
# Noto/Source Han automatically when YaHei is not installed (e.g. on Linux).
_PREFERRED_SERIF = [
    "Microsoft YaHei", "Noto Serif CJK SC", "Source Han Serif SC", "Songti SC", "SimSun", "STSong",
]
_PREFERRED_SANS = [
    "Microsoft YaHei", "Noto Sans CJK SC", "Source Han Sans SC", "PingFang SC", "SimHei",
]

# CJK glyphs look larger than Latin at the same point size; scale them down.
CJK_SCALE = 0.92
# Slightly increased line spacing (scaled CJK glyphs otherwise sit too tight).
LINE_SPREAD = 1.15

DEFAULT_TEMPLATE = r"""\documentclass[10pt]{article}
\usepackage[a4paper,margin=2.2cm]{geometry}
\usepackage{graphicx}
\usepackage{xeCJK}
\setCJKmainfont[Scale=0.92]{%%CJK_MAIN_FONT%%}
\setCJKsansfont[Scale=0.92]{%%CJK_SANS_FONT%%}
\setCJKmonofont[Scale=0.92]{%%CJK_SANS_FONT%%}
\linespread{1.15}
\begin{document}
\title{%%TITLE%%}
\author{%%AUTHORS%%}
\maketitle
\begin{abstract}
%%ABSTRACT%%
\end{abstract}
%%BODY%%
\end{document}
"""


def find_cjk_fonts() -> tuple[str, str]:
    """Return (serif, sans) CJK font family names available via fontconfig."""
    serif = _PREFERRED_SERIF[0]
    sans = _PREFERRED_SANS[0]
    fc_list = shutil.which("fc-list")
    if fc_list:
        try:
            out = subprocess.run(
                [fc_list, ":lang=zh", "family"],
                capture_output=True, text=True, timeout=30,
            ).stdout
        except Exception:
            out = ""
        families = {f.strip() for line in out.splitlines() for f in line.split(",")}
        for cand in _PREFERRED_SERIF:
            if cand in families:
                serif = cand
                break
        for cand in _PREFERRED_SANS:
            if cand in families:
                sans = cand
                break
    return serif, sans


def _render_body(document: Document) -> str:
    parts: list[str] = []
    for section in document.sections:
        if section.title.strip():
            level = min(max(section.level, 1), 3)
            cmd = {1: "section", 2: "subsection", 3: "subsubsection"}[level]
            parts.append(f"\\{cmd}{{{escape_latex(section.title.strip())}}}\n")
        for block in section.blocks:
            if block.kind == "figure" and block.figure:
                fig = block.figure
                cap = (
                    f"\n\\caption{{{escape_latex(fig.caption)}}}"
                    if fig.caption.strip()
                    else ""
                )
                parts.append(
                    "\\begin{figure}[htbp]\n\\centering\n"
                    f"\\includegraphics[width=\\linewidth]{{{fig.path}}}{cap}\n"
                    "\\end{figure}\n"
                )
            elif block.kind == "raw":
                parts.append(block.text.rstrip() + "\n\n")
            elif block.text.strip():
                parts.append(escape_latex(block.text.strip()) + "\n\n")
    return "".join(parts)


def render_document(
    document: Document,
    template_text: str,
    serif_font: str,
    sans_font: str,
) -> str:
    tex = template_text
    tex = tex.replace("%%CJK_MAIN_FONT%%", serif_font)
    tex = tex.replace("%%CJK_SANS_FONT%%", sans_font)
    tex = tex.replace("%%TITLE%%", escape_latex(document.title))
    tex = tex.replace("%%AUTHORS%%", escape_latex(document.authors))
    tex = tex.replace("%%ABSTRACT%%", escape_latex(document.abstract))
    tex = tex.replace("%%BODY%%", _render_body(document))
    return tex


def compile_tex(tex_path: str | Path, timeout: int = 540) -> tuple[bool | None, str]:
    """Compile with tectonic/xelatex/lualatex if available.

    Returns (True/False, log tail), or (None, reason) when no engine exists.
    """
    tex_path = Path(tex_path)
    workdir = tex_path.parent
    name = tex_path.name
    if shutil.which("tectonic"):
        cmd = ["tectonic", name]
    elif shutil.which("xelatex"):
        cmd = ["xelatex", "-interaction=nonstopmode", "-halt-on-error", name]
    elif shutil.which("lualatex"):
        cmd = ["lualatex", "-interaction=nonstopmode", "-halt-on-error", name]
    else:
        return None, "no LaTeX engine found (install tectonic or TeX Live)"
    try:
        proc = subprocess.run(
            cmd, cwd=workdir, capture_output=True, text=True, timeout=timeout
        )
        if cmd[0] in ("xelatex", "lualatex"):
            # second pass so references/cross-references settle
            subprocess.run(cmd, cwd=workdir, capture_output=True, text=True,
                           timeout=timeout)
        log = (proc.stdout or "") + (proc.stderr or "")
        pdf = workdir / (tex_path.stem + ".pdf")
        return pdf.exists() and proc.returncode == 0, log[-4000:]
    except subprocess.TimeoutExpired:
        return False, f"compilation timed out after {timeout}s"
    except OSError as e:
        return False, f"failed to run {cmd[0]}: {e}"
