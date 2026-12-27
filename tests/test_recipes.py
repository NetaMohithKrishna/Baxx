"""Tests verifying the 700-recipe library (100/category), syntax integrity, retrieval, and budget."""

from __future__ import annotations

import ast
from collections import Counter
import textwrap

from core.recipes import format_recipes_context, load_recipes, search_recipes


def test_exactly_700_unique_recipes_with_valid_python_syntax():
    recipes = load_recipes()
    assert len(recipes) == 700
    counts = Counter(r.category for r in recipes)
    assert len(counts) == 7
    assert all(v == 100 for v in counts.values()), counts
    ids = [r.id for r in recipes]
    assert len(ids) == len(set(ids))

    # Every non-CLI recipe snippet must parse cleanly as valid Python syntax.
    for rec in recipes:
        assert rec.title and rec.when_to_use and rec.snippet and rec.tags
        if rec.category == "git_cli" and rec.id != "gt-10":
            continue
        snippet = rec.snippet
        if rec.snippet.startswith("return "):
            snippet = "def _f():\n" + textwrap.indent(rec.snippet, "    ")
        elif "return " in rec.snippet and "def " not in rec.snippet:
            snippet = "def _f():\n" + textwrap.indent(rec.snippet, "    ")
        if "await " in snippet and "async def " not in snippet:
            snippet = "async def _af():\n" + textwrap.indent(snippet, "    ")
        ast.parse(snippet, filename=f"{rec.id}.py")


def test_recipe_retrieval_top2_and_compact_budget():
    hits_json = search_recipes("write python atomic json file without corruption", top_k=2)
    assert hits_json
    assert hits_json[0].id == "py-01"

    hits_sql = search_recipes("prevent sql injection parameterized sqlite query", top_k=2)
    assert hits_sql
    assert hits_sql[0].id == "sq-01"

    hits_sec = search_recipes("block ssrf private loopback ip address", top_k=2)
    assert hits_sec
    assert hits_sec[0].id == "sc-06"

    ctx = format_recipes_context(hits_json)
    assert len(ctx) <= 1100
    assert "py-01" in ctx

    # Non-coding chat query returns empty (zero prompt overhead).
    assert search_recipes("tell me a bedtime story about clouds") == []
