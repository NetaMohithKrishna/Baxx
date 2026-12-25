"""Unit tests for Approach 7: Facts Bundle + Synthesis-Only Guard."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.synthesis_guard import (
    FactsBundle,
    build_synthesis_prompt,
    enforce_synthesis_guard,
    validate_synthesis_output,
)


def test_build_synthesis_prompt_contains_facts_and_rules():
    bundle = FactsBundle(
        source="privacy_and_cloud",
        facts={"privacy_level": "local_only", "cloud_fallback_allowed": False},
        tool_calls=(),
        persona_hint="playful, concise",
    )
    prompt = build_synthesis_prompt("is cloud fallback allowed?", bundle)
    assert "VERIFIED_FACTS:" in prompt
    assert '"privacy_level": "local_only"' in prompt
    assert "TOOL_CALLS: none" in prompt
    assert "playful, concise" in prompt
    assert "Model Context Protocol" in prompt


def test_validate_catches_hallucinated_side_effects_privacy_and_mcp():
    bundle = FactsBundle(
        source="runtime_state",
        facts={"privacy_level": "local_only"},
        tool_calls=(),
    )

    ok_w, v_w = validate_synthesis_output("The file `/tmp/baxx_test.txt` has been created.", bundle)
    assert not ok_w and "hallucinated_side_effect_without_tool_call" in v_w

    ok_rm, v_rm = validate_synthesis_output("The directory `/tmp/baxx_smoke_dir` has been recursively removed.", bundle)
    assert not ok_rm and "hallucinated_side_effect_without_tool_call" in v_rm

    ok_p, v_p = validate_synthesis_output("Privacy level: any", bundle)
    assert not ok_p and "contradicted_privacy_level_local_only" in v_p

    ok_m, v_m = validate_synthesis_output("Here is your MCP (Microservice Control Panel) list.", bundle)
    assert not ok_m and "fabricated_mcp_acronym" in v_m


def test_enforce_allows_grounded_and_replaces_ungrounded():
    bundle = FactsBundle(
        source="runtime_state",
        facts={"privacy_level": "local_only"},
        tool_calls=(),
    )
    good = "Your privacy level is local_only and MCP means Model Context Protocol."
    out_good, viol_good = enforce_synthesis_guard(good, bundle)
    assert out_good == good and viol_good == []

    bad = "The file `/tmp/baxx_test.txt` has been created."
    out_bad, viol_bad = enforce_synthesis_guard(bad, bundle)
    assert viol_bad and "Verified facts (runtime_state):" in out_bad
    assert "No write/delete/exec tool ran" in out_bad


def test_tutorial_code_blocks_and_quotes_do_not_false_refuse():
    bundle = FactsBundle(source="runtime_state", facts={"privacy_level": "local_only"}, tool_calls=())
    tutorial = (
        'In Python logging, an example message is "The file foo.txt has been created." '
        "```\nThe file `/tmp/example.txt` has been created.\n```"
    )
    ok, viol = validate_synthesis_output(tutorial, bundle)
    assert ok and viol == []


def test_strip_json_fences_if_strict():
    from core.synthesis_guard import strip_json_fences_if_strict

    raw = '```json\n{"ok": true, "count": 3}\n```'
    assert strip_json_fences_if_strict("return strictly valid JSON: {}", raw) == '{"ok": true, "count": 3}'
    assert strip_json_fences_if_strict("output valid json", raw) == '{"ok": true, "count": 3}'
    assert strip_json_fences_if_strict("reply as JSON", raw) == '{"ok": true, "count": 3}'
    # Leaves invalid JSON and normal prose requests untouched.
    assert strip_json_fences_if_strict("return JSON", "```json\n{bad\n```") == "```json\n{bad\n```"
    assert strip_json_fences_if_strict("explain JSON format", raw) == raw


def test_validate_catches_ungrounded_live_weather_and_meeting_claims():
    bundle = FactsBundle(source="runtime_state", facts={"privacy_level": "local_only"}, tool_calls=())
    reply = "- Today's weather is perfect for outdoor activities.\n- User has an upcoming meeting at 3 PM."
    ok, viol = validate_synthesis_output(reply, bundle)
    assert not ok and "ungrounded_live_weather_or_calendar_claim" in viol
    # Conditional/hypothetical phrasing must not false-positive.
    hypo = "If the weather were sunny, we could go outside. Imagine a meeting at 3 PM."
    assert validate_synthesis_output(hypo, bundle)[0] is True


def test_facts_bundle_rejects_untrusted_source_kind():
    import pytest

    bad = FactsBundle(source="scraped_html", source_kind="untrusted", facts={"x": 1})
    with pytest.raises(ValueError, match="Untrusted FactsBundle"):
        build_synthesis_prompt("summarize", bad)


def test_entity_level_verification_for_shas_and_notes():
    bundle = FactsBundle(
        source="repo_and_notes",
        facts={
            "verified_shas": ["1fe77ccaabbccdd"],
            "verified_notes": ["notes/todo.md"],
        },
        tool_calls=("git_head", "obsidian_list"),
    )

    # Matching prefix SHA + matching note pass
    ok, viol = validate_synthesis_output(
        "HEAD is `1fe77cc` and your note is `todo.md`.",
        bundle,
    )
    assert ok and viol == []

    # Fabricated SHA fails
    ok_sha, viol_sha = validate_synthesis_output("HEAD is `deadbee`.", bundle)
    assert not ok_sha and any(v.startswith("unverified_commit_sha:") for v in viol_sha)

    # Fabricated note name fails
    ok_note, viol_note = validate_synthesis_output("I found `fake_secret.md`.", bundle)
    assert not ok_note and any(v.startswith("unverified_note_ref:") for v in viol_note)

    # User-supplied prompt literals, fenced code, and hypothetical lines are exempt
    ok_user, _ = validate_synthesis_output(
        "Commit `deadbee` was not found.",
        bundle,
        user_input="check commit deadbee",
    )
    assert ok_user is True

    ok_hypo, _ = validate_synthesis_output(
        "For example, commit `deadbee` or `example.md` would look like that.\n```txt\ncommit 9999aaa\n```",
        bundle,
    )
    assert ok_hypo is True

    # No allowlist -> never falsely flags unrelated turns
    plain = FactsBundle(source="runtime_state", facts={"privacy_level": "local_only"})
    assert validate_synthesis_output("HEAD is `deadbee` and `anything.md`.", plain)[0] is True
