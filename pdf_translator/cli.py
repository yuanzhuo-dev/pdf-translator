"""CLI: translate a CS paper (PDF and/or arXiv LaTeX source) to Chinese PDF."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .glossary import glossary_prompt, load_glossary
from .ingest_pdf import ingest_pdf
from .render import DEFAULT_TEMPLATE, compile_tex, find_cjk_fonts, render_document
from .tex_source import download_arxiv_source, translate_tex_source
from .translate import (
    CachingTranslator,
    EchoTranslator,
    OpenAICompatibleTranslator,
    TranslationError,
    build_system_prompt,
    translate_plain_text,
)


def _default_template_path() -> Path:
    return Path(__file__).resolve().parent.parent / "templates" / "default.tex"


def _translate_document(document, translator, system_prompt) -> int:
    count = 0
    if document.title.strip():
        document.title = translate_plain_text(document.title, translator, system_prompt)
        count += 1
    if document.abstract.strip():
        document.abstract = translate_plain_text(
            document.abstract, translator, system_prompt
        )
        count += 1
    for section in document.sections:
        if section.title.strip():
            section.title = translate_plain_text(
                section.title, translator, system_prompt
            )
            count += 1
        for block in section.blocks:
            if block.kind == "figure" and block.figure and block.figure.caption.strip():
                block.figure.caption = translate_plain_text(
                    block.figure.caption, translator, system_prompt
                )
            elif block.text.strip():
                block.text = translate_plain_text(
                    block.text, translator, system_prompt
                )
                count += 1
    return count


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pdf-translator",
        description="Translate an English CS paper (PDF or LaTeX source) to a Chinese PDF.",
    )
    p.add_argument("input", nargs="?", help="input PDF path (synthesis mode)")
    p.add_argument("--arxiv-id", help="arXiv id, e.g. 2303.05491 (preferred when available)")
    p.add_argument("--tex-source", help="directory or .tar.gz of LaTeX source")
    p.add_argument("--output-dir", default="output", help="output directory (default: output)")
    p.add_argument("--template", help="LaTeX template file with %%TITLE%%/%%BODY%% markers")
    p.add_argument("--glossary", help="glossary file (.json/.md); default: ./glossary_pl.md if present")
    p.add_argument("--translator", choices=("openai", "echo"), default="openai",
                   help="openai: LLM API (env LLM_API_KEY/LLM_MODEL/LLM_BASE_URL); echo: identity, for testing")
    p.add_argument("--model", help="LLM model name (overrides LLM_MODEL)")
    p.add_argument("--base-url", help="OpenAI-compatible API base URL")
    p.add_argument("--max-pages", type=int, help="PDF mode: only ingest this many pages")
    p.add_argument("--no-compile", action="store_true", help="only produce .tex, do not compile")
    p.add_argument("--require-pdf", action="store_true", help="fail if PDF compilation is unavailable/fails")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    serif_font, sans_font = find_cjk_fonts()

    glossary_path = args.glossary
    if glossary_path is None and Path("glossary_pl.md").exists():
        glossary_path = "glossary_pl.md"
    system_prompt = build_system_prompt(glossary_prompt(load_glossary(glossary_path)))

    try:
        if args.translator == "echo":
            translator_inner = EchoTranslator()
        else:
            translator_inner = OpenAICompatibleTranslator.from_env(
                model=args.model, base_url=args.base_url
            )
    except TranslationError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    translator = CachingTranslator(translator_inner, out_dir / ".translation-cache.json")

    main_tex: Path
    try:
        if args.arxiv_id or args.tex_source:
            if args.tex_source:
                source = Path(args.tex_source)
            else:
                source = download_arxiv_source(
                    args.arxiv_id, out_dir / f"arxiv-{args.arxiv_id}.tar.gz"
                )
            result = translate_tex_source(
                source, out_dir, translator, system_prompt, serif_font, sans_font
            )
            main_tex = result.main_tex
            print(f"source mode: {result.tex_files} .tex file(s), "
                  f"{result.segments} segment(s) translated")
        elif args.input:
            document = ingest_pdf(
                args.input, assets_dir=out_dir / "assets", max_pages=args.max_pages
            )
            segments = _translate_document(document, translator, system_prompt)
            if args.template:
                template_text = Path(args.template).read_text(encoding="utf-8")
            elif _default_template_path().exists():
                template_text = _default_template_path().read_text(encoding="utf-8")
            else:
                template_text = DEFAULT_TEMPLATE
            main_tex = out_dir / "paper.tex"
            main_tex.write_text(
                render_document(document, template_text, serif_font, sans_font),
                encoding="utf-8",
            )
            print(f"PDF mode: {segments} segment(s) translated")
        else:
            print("error: give a PDF input, --tex-source, or --arxiv-id", file=sys.stderr)
            return 2
    except (TranslationError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    print(f"LaTeX written to {main_tex}")
    if not args.no_compile:
        ok, log = compile_tex(main_tex)
        if ok:
            print(f"PDF compiled: {main_tex.with_suffix('.pdf')}")
        elif ok is None:
            print(f"warning: skipped PDF compilation ({log})")
            if args.require_pdf:
                return 2
        else:
            print("error: LaTeX compilation failed:\n" + log[-2000:], file=sys.stderr)
            if args.require_pdf:
                return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
