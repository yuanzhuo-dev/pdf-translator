"""English -> Chinese terminology for PL / systems-verification papers."""

from __future__ import annotations

import json
import re
from pathlib import Path

# Terms whose established Chinese rendering we want enforced.
DEFAULT_GLOSSARY: dict[str, str] = {
    "type system": "类型系统",
    "type safety": "类型安全",
    "linear types": "线性类型",
    "linear ghost types": "线性幽灵类型",
    "ghost state": "幽灵状态",
    "borrow checker": "借用检查器",
    "borrow checking": "借用检查",
    "ownership": "所有权",
    "lifetime": "生命周期",
    "memory safety": "内存安全",
    "formal verification": "形式化验证",
    "program verification": "程序验证",
    "verification": "验证",
    "soundness": "健全性",
    "completeness": "完备性",
    "specification": "规约",
    "invariant": "不变量",
    "permission": "权限",
    "pointer": "指针",
    "concurrency": "并发",
    "concurrent": "并发的",
    "SMT solver": "SMT 求解器",
    "theorem prover": "定理证明器",
    "static analysis": "静态分析",
    "dynamic analysis": "动态分析",
    "deadlock": "死锁",
    "race condition": "竞态条件",
    "data race": "数据竞态",
    "garbage collection": "垃圾回收",
    "compiler": "编译器",
    "interpreter": "解释器",
    "semantics": "语义",
    "operational semantics": "操作语义",
    "denotational semantics": "指称语义",
    "type inference": "类型推断",
    "polymorphism": "多态",
    "subtyping": "子类型",
    "true concurrency": "真并发",
}

# Names/code identifiers that must never be translated.
KEEP_UNTRANSLATED = ("Verus", "Rust", "Coq", "Lean", "F*", "Dafny")


def load_glossary(path: str | Path | None) -> dict[str, str]:
    """Load a user glossary (.json object, or `term = translation` lines /
    a two-column markdown table). Missing file -> built-in defaults only."""
    glossary = dict(DEFAULT_GLOSSARY)
    if path is None:
        return glossary
    p = Path(path)
    if not p.exists():
        return glossary
    text = p.read_text(encoding="utf-8")
    if p.suffix == ".json":
        glossary.update({str(k): str(v) for k, v in json.loads(text).items()})
        return glossary
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("|") and line.strip("| -"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 2 and cells[0] and not set(cells[0]) <= {"-"}:
                glossary[cells[0]] = cells[1]
            continue
        m = re.match(r"^[-*]?\s*(.+?)\s*(?:=|=>|:)\s*(.+)$", line)
        if m:
            glossary[m.group(1).strip()] = m.group(2).strip()
    return glossary


def glossary_prompt(glossary: dict[str, str]) -> str:
    lines = "\n".join(f"- {en} => {zh}" for en, zh in sorted(glossary.items()))
    keep = ", ".join(KEEP_UNTRANSLATED)
    return (
        "Glossary (use these renderings consistently):\n"
        f"{lines}\n"
        f"Keep these names/identifiers unchanged: {keep}."
    )
