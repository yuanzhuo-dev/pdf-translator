"""Document model used by the PDF-ingest path."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Figure:
    path: str  # asset filename relative to the output directory
    caption: str = ""


@dataclass
class Block:
    kind: str  # "paragraph" | "heading" | "figure" | "raw"
    text: str = ""
    level: int = 1
    figure: Figure | None = None


@dataclass
class Section:
    title: str = ""
    level: int = 1
    blocks: list[Block] = field(default_factory=list)


@dataclass
class Document:
    title: str = ""
    authors: str = ""
    abstract: str = ""
    sections: list[Section] = field(default_factory=list)
