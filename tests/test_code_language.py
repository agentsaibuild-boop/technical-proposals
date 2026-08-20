"""Enforce English-only comments and docstrings in Python code."""

from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PYTHON_PATHS = (
    list((ROOT / "src").glob("*.py"))
    + [ROOT / "app.py"]
    + list((ROOT / "tests").glob("*.py"))
    + list((ROOT / "benchmark").glob("*.py"))
)
CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
DOCSTRING_NODES = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def test_python_comments_and_docstrings_are_english_only():
    violations: list[str] = []
    for path in PYTHON_PATHS:
        source = path.read_text(encoding="utf-8")
        relative = path.relative_to(ROOT)
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT and CYRILLIC_RE.search(token.string):
                violations.append(f"{relative}:{token.start[0]} comment")
        tree = ast.parse(source, filename=str(relative))
        for node in ast.walk(tree):
            if not isinstance(node, DOCSTRING_NODES):
                continue
            docstring = ast.get_docstring(node, clean=False)
            if docstring and CYRILLIC_RE.search(docstring):
                line = node.body[0].lineno if node.body else 1
                violations.append(f"{relative}:{line} docstring")
    assert violations == []
