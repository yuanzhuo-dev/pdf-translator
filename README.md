# pdf-translator

Translate an English CS (programming-languages) research paper to Chinese,
keeping LaTeX structure, math, citations, figures, and code intact.

Two input modes:

- **LaTeX source (preferred, highest fidelity):** prose in `.tex` files is
  translated in place; the whole source tree is copied to the output
  directory, CJK support (`xeCJK`) is injected, and the paper is recompiled.
- **PDF (fallback):** text is extracted with PyMuPDF, translated, and
  rendered through a LaTeX template. Equations/figures are approximate
  (figures are carried over as images; math cannot be recovered as LaTeX).

## Requirements

- Python 3.10+ and `pip install -r requirements.txt` (PyMuPDF)
- A LaTeX engine: [Tectonic](https://tectonic-typesetting.github.io/en-US/)
  (single binary) or TeX Live with XeLaTeX
- A CJK font visible to fontconfig — Microsoft YaHei （微软雅黑） is preferred;
  falls back to Noto Serif/Sans CJK SC etc. when YaHei is not installed
- An LLM API key for real translation (see below)

## Usage

Run all commands from the repository root, in the Python environment where
the dependencies are installed.

### 1. Configure the translation API

Any OpenAI-compatible chat API works, configured by environment variables
(never commit a real key to git):

```bash
export LLM_API_KEY=...                              # or OPENAI_API_KEY
export LLM_BASE_URL=https://api.deepseek.com/v1     # optional
export LLM_MODEL=deepseek-flash                     # optional, default gpt-4o-mini
```

The `--model` / `--base-url` flags override the environment if you prefer
not to export them.

### 2. Translate and generate the PDF

```bash
# A. From arXiv (downloads the LaTeX source automatically) — preferred
python -m pdf_translator --arxiv-id 2610.08808 --output-dir out-verus

# B. From a local LaTeX source directory or .tar.gz tarball
python -m pdf_translator --tex-source src-folder/arXiv-2303.05491v2.tar.gz --output-dir out-verus

# C. From a PDF only (fallback; approximate equations/layout)
python -m pdf_translator paper.pdf --output-dir out-pdf --template my-template.tex
```

### 3. Outputs

- `<output-dir>/paper.pdf` — the compiled Chinese PDF (named after the
  main `.tex` file, e.g. `paper.pdf` for the Verus paper). Open it with
  e.g. `xdg-open out-verus/paper.pdf`.
- The translated `.tex` sources and assets (figures, `.bib`, …) are in the
  same directory. In source mode the whole source tree is copied there and
  the original main file is recompiled.
- `<output-dir>/.translation-cache.json` — translations are cached per
  segment (keyed by model + prompt/glossary + text), so rerunning the same
  command resumes and only retranslates changed segments. Delete the
  output directory for a completely fresh translation.

A full paper takes a few minutes: one API call per paragraph (177 segments
for the Verus paper), and the first Tectonic compile downloads the TeX
bundle (subsequent compiles reuse the cache).

### Options

- `--translator echo` — identity translator: no API key or cost, reproduces
  the English input; useful for testing the pipeline end to end.
- `--no-compile` — only emit the translated `.tex`, skip PDF compilation.
- `--require-pdf` — exit nonzero if compilation is unavailable or fails
  (by default a failed compile still leaves the `.tex` and a warning).
- `--max-pages N` — PDF mode only: ingest just the first N pages (cheap
  way to test translation quality).
- `--glossary FILE` — EN→ZH terminology file (`.json`, or `term = translation`
  lines / a two-column markdown table). Defaults to `./glossary_pl.md` when
  run from the repo root, layered on top of the built-in PL glossary.
- `--template FILE` — PDF-mode LaTeX template (see markers below).

### Troubleshooting

- `no LaTeX engine found` — install Tectonic or TeX Live and make sure it
  is on `PATH` (e.g. `export PATH="$HOME/.local/bin:$PATH"` if you put the
  tectonic binary there), or use `--no-compile`.
- Compilation fails — the error tail is printed; rerun the engine manually
  in the output directory (e.g. `tectonic paper.tex`) for full logs.
- Missing CJK glyphs — check `fc-list :lang=zh`; a CJK font such as
  Microsoft YaHei or Noto Serif/Sans CJK SC must be visible to fontconfig.
  The tool picks fonts automatically from a preferred list (Microsoft YaHei
  first), renders CJK glyphs at 92% scale (they look larger than Latin text
  at the same point size), and uses a 1.15 line spread for readability.
- `no API key` — set `LLM_API_KEY` (see above) or pass `--translator echo`.

Templates use `%%TITLE%%`, `%%AUTHORS%%`, `%%ABSTRACT%%`, `%%BODY%%`,
`%%CJK_MAIN_FONT%%`, `%%CJK_SANS_FONT%%` markers; see `templates/default.tex`.

Limitations (v1): in source mode, captions inside `figure`/`table`
environments stay in English (the environment is protected verbatim);
in PDF mode, two-column reading order and equation extraction are
approximate.
