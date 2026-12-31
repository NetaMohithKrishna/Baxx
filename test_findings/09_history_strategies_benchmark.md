# 09 — 10+ Turn History Compression & Follow-Up Benchmark

Triggered by a real chat bug (`chat_1798720912785_4f77`, `trace_20261231T124333_25ef54`): after Baxx ended Turn 3 with *"Would you like practice with another integral or any other math concept?"*, replying `"Yes"` caused `should_include_history()` to return `False`, so the LLM saw only `"Yes"` and answered *"Hello, Mohith! How can I assist you today?"*.

## 5-Strategy Head-to-Head Benchmark (`scripts/bench_history_strategies.py`)

Evaluated across **10 multi-turn scenarios** (exact `"Yes"` offer, casual `"sure, go ahead"`, numeric choice `"1"`, `"nope"`, pronoun-free mid-length follow-up, **12-turn-deep recall** of `bwrap sandbox port 18432`, 12-turn offer `"yes please"`, typo `"yess"`, numeric answer recall, and non-English `"ha"`):

| Strategy | Origin / Idea | PASS | Avg Tokens | Avg ms | Failed |
|---|---|---:|---:|---:|---|
| `A0_current_regex` | Previous baseline (regex + overlap) | `5/10` | `39.8` | `0.017` | `T02_casual_ok`, `T05_mid_followup_no_pronoun`, `T06_12turn_deep_recall`, `T08_typo_short_reply`, `T10_non_english_yes` |
| `A1_last1_plus_cards` | Always last 1 + compact turn cards | `9/10` | `123.1` | `0.045` | `T06_12turn_deep_recall` |
| `A2_git_diff_delta` | **Git/VCS:** `+added` / `~updated` / `-closed` / `HEAD` | `9/10` | `137.4` | `0.058` | `T06_12turn_deep_recall` |
| **`A3_bm25_recency_graph`** | **Search engines:** pinned last turn + BM25 + recency decay + open-Q boost | **`10/10`** | **`84.6`** | **`0.062`** | **None** |
| `A4_video_ip_frames` | **H.264 video:** I-frame keyframes on topic shift + P-frame deltas | `9/10` | `124.4` | `0.060` | `T06_12turn_deep_recall` |

## Winner & What Shipped to `master` (`9e745da`)

1. **Short-reply bypass (`len(q.split()) <= 5`)** in `core/history_window.py` — catches `"Yes"`, `"yess"`, `"ha"`, `"sure, go ahead"`, `"1"`, `"nope"` with zero regex maintenance while keeping cross-topic bleed guards intact on longer standalone prompts.
2. **BM25 + exponential recency decay + open-question boost** in `build_three_tier_history()` Tier 3 — replaces simple overlap scoring so 10–12+ turn deep recalls stay accurate at **`84.6` avg tokens** (`31–38%` smaller than card/delta/I-frame baselines, **`0.062 ms`**, 0 LLM calls).
3. **`PendingOffer:` extraction** (`extract_pending_offer()` in `core/history_window.py`, surfaced in `core/prompt_builder.py`) — preserves the assistant's closing question even when a long reply gets clipped.

## Reusable Ideas Saved for Other Subsystems
- **Git/VCS state delta (`A2`):** Great fit for the **coding agent** to track `+added`, `~edited`, `-deleted/fixed` files and failing tests across multi-turn repair loops.
- **H.264 I-frame / P-frame grouping (`A4`):** Great fit for **chat sidebar auto-titling & topic-jump navigation** inside long chats.
