"""The documents use the evaluator terms: the words the project replaced don't
come back. The glossary may name them on its `_Avoid_` lines."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = [
    ROOT / "README.md",
    ROOT / "CONTEXT.md",
    ROOT / "DEVELOPMENT.md",
    ROOT / "infra" / "README.md",
    ROOT / "packages" / "groundline-client" / "README.md",
    *sorted((ROOT / "docs").rglob("*.md")),
]
REPLACED = re.compile(
    r"\bfull checks?\b|\bevaluator types?\b|\bpipeline specs?\b|\bPipelineSpec\b"
    r"|\bpresets?\b|\b(?:omission|commission) checks?\b",
    re.IGNORECASE,
)


@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda p: str(p.relative_to(ROOT)))
def test_a_document_does_not_use_a_replaced_term(document: Path):
    found = [
        f"line {number}: {match.group()}"
        for number, line in enumerate(document.read_text().splitlines(), 1)
        if not line.startswith("_Avoid_")
        for match in REPLACED.finditer(line)
    ]

    assert not found, f"{document.name} uses replaced terms: {found}"
