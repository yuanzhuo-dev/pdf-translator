import tempfile
import unittest
from pathlib import Path

from pdf_translator.glossary import load_glossary
from pdf_translator.protect import escape_latex, unmask
from pdf_translator.render import render_document
from pdf_translator.tex_source import inject_cjk, translate_tex_document
from pdf_translator.translate import EchoTranslator, TranslationError, translate_plain_text


class ReplaceTranslator:
    identity = "replace-test"
    segments_done = 0

    def __init__(self, mapping):
        self.mapping = mapping

    def translate_segment(self, masked_text, system_prompt):
        out = masked_text
        for en, zh in self.mapping.items():
            out = out.replace(en, zh)
        return out


class TestProtect(unittest.TestCase):
    def test_unmask_missing_placeholder_raises(self):
        with self.assertRaises(ValueError):
            unmask("nothing here", [r"$x^2$"])

    def test_escape_latex(self):
        self.assertEqual(escape_latex("50% & x_y"), r"50\% \& x\_y")


class TestTexSource(unittest.TestCase):
    SAMPLE = (
        "\\documentclass{article}\n"
        "\\title{Verification of type systems}\n"
        "\\begin{document}\n"
        "\\section{Introduction}\n"
        "Verus uses formal verification and a borrow checker. "
        "The cost is $O(n^2)$~\\cite{verus2023}, see \\texttt{fn main()}.\n"
        "\n"
        "\\begin{equation} x = \\sum_{i} a_i \\end{equation}\n"
        "\n"
        "\\begin{figure} \\includegraphics{fig.pdf} \\caption{A type system} \\end{figure}\n"
        "\\end{document}\n"
    )

    def test_echo_preserves_everything(self):
        out = translate_tex_document(self.SAMPLE, EchoTranslator(), "sys")
        self.assertEqual(out, self.SAMPLE)

    def test_translation_preserves_math_cite_code(self):
        tr = ReplaceTranslator(
            {"Verification": "验证", "type systems": "类型系统",
             "formal verification": "形式化验证", "borrow checker": "借用检查器",
             "Introduction": "引言"}
        )
        out = translate_tex_document(self.SAMPLE, tr, "sys")
        self.assertIn("验证", out)
        self.assertIn("类型系统", out)
        self.assertIn("$O(n^2)$", out)
        self.assertIn("\\cite{verus2023}", out)
        self.assertIn("\\texttt{fn main()}", out)
        self.assertIn("\\begin{equation} x = \\sum_{i} a_i \\end{equation}", out)
        self.assertIn("\\includegraphics{fig.pdf}", out)

    def test_verb_delimiter_form_is_protected(self):
        sample = (
            "\\documentclass{article}\n\\begin{document}\n"
            "Use \\verb|a_b%#| and \\verb`x_y` here.\n"
            "\\end{document}\n"
        )
        tr = ReplaceTranslator({"Use": "使用", "a_b": "不应翻译", "x_y": "不应翻译"})
        out = translate_tex_document(sample, tr, "sys")
        self.assertIn("\\verb|a_b%#|", out)
        self.assertIn("\\verb`x_y`", out)

    def test_bare_macro_before_cjk_gets_barrier(self):
        # XeTeX treats CJK chars as letters: \rust<Chinese> would be read as
        # one undefined control sequence, so a {} barrier must be inserted.
        sample = (
            "\\documentclass{article}\n\\begin{document}\n"
            "The language~\\rust has brought linear types.\n"
            "\\end{document}\n"
        )
        tr = ReplaceTranslator({" has brought linear types": "将线性类型带入主流"})
        out = translate_tex_document(sample, tr, "sys")
        self.assertIn("\\rust{}将线性类型带入主流", out)

    def test_dropped_placeholder_is_error(self):
        class Dropper:
            identity = "dropper"
            segments_done = 0

            def translate_segment(self, masked_text, system_prompt):
                return "translated, no placeholders"

        with self.assertRaises(TranslationError):
            translate_tex_document(self.SAMPLE, Dropper(), "sys")


class TestCjkFonts(unittest.TestCase):
    def test_yahei_preferred_and_scaled(self):
        from pdf_translator.render import _PREFERRED_SANS, _PREFERRED_SERIF

        self.assertEqual(_PREFERRED_SERIF[0], "Microsoft YaHei")
        self.assertEqual(_PREFERRED_SANS[0], "Microsoft YaHei")
        out = inject_cjk(
            "\\begin{document}\n", "Microsoft YaHei", "Microsoft YaHei"
        )
        self.assertIn(r"\setCJKmainfont[Scale=0.92]{Microsoft YaHei}", out)
        self.assertIn(r"\setCJKsansfont[Scale=0.92]{Microsoft YaHei}", out)
        self.assertIn(r"\linespread{1.15}", out)
        # acmart compatibility: its saved \baselinestretch copy is synced
        self.assertIn(r"\ACM@origbaselinestretch\baselinestretch", out)


class TestGlossary(unittest.TestCase):
    def test_markdown_glossary_merges_over_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "g.md"
            p.write_text("invariant = 不变式X\ncustom term = 自定义术语\n", encoding="utf-8")
            g = load_glossary(p)
            self.assertEqual(g["invariant"], "不变式X")
            self.assertEqual(g["custom term"], "自定义术语")
            self.assertIn("type system", g)  # built-in default kept


class TestPdfPath(unittest.TestCase):
    def test_synthetic_pdf_round_trip(self):
        fitz = unittest.importorskip("pymupdf") if hasattr(unittest, "importorskip") else None
        try:
            import pymupdf as fitz
        except ImportError:
            self.skipTest("PyMuPDF not installed")
        with tempfile.TemporaryDirectory() as d:
            pdf = Path(d) / "sample.pdf"
            doc = fitz.open()
            page = doc.new_page()
            doc.set_metadata({"title": "A Test Paper", "author": "Jane Doe"})
            page.insert_text((72, 72), "A Test Paper", fontsize=18)
            page.insert_text(
                (72, 120),
                "The type system gives 50% safety in Rust programs.",
                fontsize=11,
            )
            doc.save(pdf)
            doc.close()

            from pdf_translator.ingest_pdf import ingest_pdf

            parsed = ingest_pdf(pdf)
            self.assertEqual(parsed.title, "A Test Paper")
            all_text = " ".join(
                b.text for s in parsed.sections for b in s.blocks
            )
            self.assertIn("type system", all_text)

            tr = ReplaceTranslator({"type system": "类型系统"})
            for s in parsed.sections:
                for b in s.blocks:
                    if b.text.strip():
                        b.text = translate_plain_text(b.text, tr, "sys")
            tex = render_document(parsed, "T:%%TITLE%%\n%%BODY%%", "Serif", "Sans")
            self.assertIn("类型系统", tex)
            self.assertIn(r"50\%", tex)


if __name__ == "__main__":
    unittest.main()
