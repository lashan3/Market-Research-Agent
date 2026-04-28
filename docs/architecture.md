# Architecture

This document is the technical companion to the README. It describes the
internals — how the four phases hand off, what data structures hold session
state, and the design choices that make the agent's output cited, scoped,
and consistent.

---

## High-level data flow

```
┌──────────┐     ┌─────────┐     ┌──────────┐     ┌──────────┐     ┌────────┐
│  user    │ ──► │ Wizard  │ ──► │ Wizard   │ ──► │ Brain    │ ──► │ Content│
│  query   │     │ (Phase 1)│     │ (Phase 2)│     │ (Phase 3)│     │(Phase 4)│
└──────────┘     │ inputs  │     │ outline  │     │ research │     │ slides │
                 └─────────┘     └──────────┘     └────┬─────┘     └────┬───┘
                                                       │                │
                                                       ▼                ▼
                                                 ┌──────────┐    ┌──────────┐
                                                 │ Findings │    │ Deck     │
                                                 │ Citations│    │ + PPTX   │
                                                 │ Coverage │    │ export   │
                                                 └──────────┘    └──────────┘
```

Each phase is implemented in its own module:

- `wizard.py`         — Phase 1 + 2 (Gemini)
- `research.py`       — Phase 3 helpers (Perplexity + Haiku + Sonnet)
- `content.py`        — Phase 4 (Sonnet)
- `agent.py`          — orchestrator, ties them together
- `pptx_export.py`    — final deck rendering

---

## Multi-LLM routing

Different phases use different models — picked for the cost/quality
trade-off appropriate to each task:

| Role | Default model | Why |
|---|---|---|
| **Wizard** (`WIZARD_MODEL`) | Gemini Flash | Conversational input collection + outline drafting. Cheap, fast, follows JSON schemas reliably. |
| **Brain** (`BRAIN_MODEL`) | Claude Sonnet | ReAct orchestrator. Needs strong tool-use + reasoning to plan parallel searches and decide when to stop. |
| **Extractor** (`EXTRACTOR_MODEL`) | Claude Haiku | Extracts on-scope findings from raw Perplexity output. High-volume, narrow task — Haiku is the sweet spot. |
| **Evaluator** (`EVALUATOR_MODEL`) | Claude Sonnet | Decomposes each slide into dimensions and scores per-dimension on a 0-10 rubric. Needs nuance — use the smart model. |
| **Content** (`CONTENT_MODEL`) | Claude Sonnet | Slide authoring with strict density constraints in executive mode. Needs reasoning + writing quality. |

Models are configured per-role, not per-call. To swap one role's model,
change a single env var (or pass a `Config` field) — downstream code is
untouched.

---

## Phase 1 + 2 — Wizard

`market_research_deck_agent/wizard.py`

The wizard is a single Gemini conversation that flows through:

1. **Input collection** — 4 numbered steps + a Step 5 review.
   Mandatory fields: `market`, `geography`, `objective`. Optional: target
   companies, competitors, focus questions, time horizon, source preferences.
   When the user provides multiple fields in one message, the wizard skips
   ahead — pre-fill rule.

2. **Outline generation** — once the scope is confirmed, the wizard drafts a
   2–8 slide outline. Each slide has `title`, `slide_type`, `purpose`,
   `guiding_questions` (3-4), and `data_requirements` (3-4).

3. **Approval** — when the user says "approve" / "looks good" / etc., the
   wizard outputs a single JSON block. The orchestrator detects the
   leading `{` and treats the entire response as a silent approval —
   never streamed to the user. The pipeline parses it, populates state,
   and renders a confirmation overview itself (not the LLM).

### JSON detection

This is the trick that makes the wizard feel seamless: the wizard prompt
says "on approval, output ONLY a JSON object". Streaming code peeks at the
first non-whitespace character. If it's `{`, treat the whole stream as
silent JSON. Otherwise, stream as normal markdown.

### Stream timeout guard

If a chunk hasn't arrived in `WIZARD_STREAM_TIMEOUT` (30s) seconds, the
stream is aborted. Combined with HTTP `connect+read` timeouts, this means
no hung wizard turns.

---

## Phase 3 — Research

`market_research_deck_agent/research.py` + `agent.py :: _run_research_turn`

The brain runs a ReAct loop with three tools: `get_state`, `search_web`,
`show_coverage_dashboard` (plus `set_phase` for the transition). The brain
prompt is opinionated: it tells the model to issue **one search per slide
in a single response**, not to loop.

### Parallelism

When the brain emits 4 `search_web` calls in one turn, the orchestrator
runs them on a `ThreadPoolExecutor` — concurrent, not sequential. Each call:

1. Issues one Perplexity Sonar query (`sonar-reasoning-pro`).
2. Replaces Perplexity's `[1]`, `[2]` markers with `[SRC-1]`, `[SRC-2]` —
   global session-wide IDs registered in `state.citations_master`.
3. Calls Haiku with the **EXTRACTOR_SYSTEM** prompt (hard on-scope gates)
   to pull out atomic findings tagged to specific slides.
4. Saves findings via `save_findings()` with content-hash dedup.

### On-scope gates (extractor)

The Haiku extractor is given four hard gates:

| Gate | Reject if… |
|---|---|
| MARKET | Fact concerns a different industry/segment |
| GEOGRAPHY | Fact's region isn't in scope (no global aggregates without a regional breakdown) |
| OUTLINE RELEVANCE | Fact doesn't address any guiding question or data requirement |
| OBJECTIVE | Fact is trivia — wouldn't influence the deck's conclusion |

The prompt explicitly says: "Returning an empty list is perfectly
acceptable — do NOT pad with off-scope filler to 'have something'." This
prevents the deck from including off-topic facts pulled in by overeager
search results.

### Citation registry + dedup

Every URL Perplexity surfaces gets registered once in `citations_master`
keyed by URL (`register_citation`). The same URL across multiple searches
collapses to one `SRC-X` tag.

Findings are deduped on a hash of citation-stripped, lowercased,
alphanumeric-only text:

```
"USD 8.09 billion [SRC-13]"  →  "usd 8 09 billion"
"USD 8.09 billion [SRC-20]"  →  "usd 8 09 billion"
                              ↳ same hash → merged
```

When a duplicate is detected, the new finding's `slides` list is **merged
into** the existing entry — so a fact tagged for slide 1 in one search and
slide 2 in another ends up on both. Net result: `findings_extracted` and
the citation count never inflate from overlap.

### Dimension-based evaluator

`research.py :: evaluate_slides`

This is the cool part. After every research round, the evaluator (Sonnet)
runs once per slide with a fresh prompt. For each slide it:

1. **Decomposes** the slide into 3-5 specific dimensions based on the
   slide's purpose + guiding questions + data requirements.
2. **Scores each dimension 0-10** based on the cumulative evidence in the
   findings tagged to that slide.
3. **Writes a `what_missing` string** for any dimension scoring below the
   threshold.

The rubric is calibrated for consulting research — exhaustive coverage is
rare, so an 8 is a strong score:

```
10 = fully covered; concrete figures, sufficient specificity to write
 8-9 = well covered; minor sub-aspects missing
 6-7 = mostly covered; one meaningful gap
 4-5 = partially covered; major component missing
 1-3 = barely covered; tangential information
   0 = nothing relevant
```

### One-way coverage ratchet

When the evaluator runs on round 2 with more findings, it sometimes scores
*lower* — because it groups dimensions differently or applies the rubric
more strictly with a fuller picture. That's mathematically valid but bad
UX: the user just added findings, they shouldn't see coverage drop.

The orchestrator enforces a one-way ratchet: if `new_score < prev_score`,
the previous evaluation is preserved verbatim. Coverage only ever stays
flat or improves. In code (`research.py`):

```python
if prev and evaluation.slide_score < prev.slide_score:
    new_evals[snum] = prev
else:
    new_evals[snum] = evaluation
```

### Coverage dashboard

`render_coverage_dashboard()` formats the state into a markdown table:

```
| # | Slide                   | Coverage | Status |
|---|-------------------------|----------|--------|
| 1 | Market size & growth    | 85%      | ✅      |
| 2 | Top players             | 82%      | ✅      |
| 3 | Regulatory landscape    | 64%      | 🟡      |
| 4 | Strategic implications  | 80%      | ✅      |

### Open gaps

**Slide 3: Regulatory landscape**
- *EU Battery Regulation* (5/10): missing 2024 enforcement dates
- *Carbon-content rules* (6/10): values not yet tied to specific timelines
```

The dashboard is rendered server-side and pushed through the special
`__stream_to_user__` channel — the brain gets back a structured JSON
summary (so it knows where the gaps are for the next round) but the
*formatted table* goes straight to the user, bypassing the brain's
context.

---

## Phase 4 — Content authoring

`market_research_deck_agent/content.py`

The content agent receives the full research context as the very first turn
of its conversation (`build_content_context`). The context includes:

- Research scope (market, geography, objective, …)
- Approved outline (every slide's purpose + guiding questions + data reqs)
- Findings grouped by slide (with their `[SRC-X]` markers)
- Citation registry — **remapped to clean 1, 2, 3 sequential numbers**

The remap step matters: as findings dedupe and merge, citation numbers
become non-sequential. Before injecting context, we:

1. Find every `[SRC-N]` referenced in findings.
2. Remap those Ns to `1, 2, 3, …` in order of first appearance.
3. Substitute `[SRC-N]` → `[mapped]` everywhere in the context string.
4. Filter `citations_master` to only include used sources.

Result: the content agent sees clean `[1]`-style citations matching the
final source list. No "[7][12][8]" because nothing was dropped.

### Audience modes

The content agent's prompt has two modes locked in by the user's first reply
("executive" or "detailed"). The mode applies to **every slide** — no
mid-deck switching.

**Executive mode** is enforced as hard rules:
- 4–7 bullets per slide
- Each bullet ≤ 7 words (target 5)
- At most 1 figure per bullet
- No tables — convert to chart or short bullets
- Lead with implications, not raw data

The prompt includes side-by-side examples of "too long" vs. "right" so the
model has concrete patterns to mimic. There's also an explicit self-check:
"Before finalizing every slide in executive mode, verify bullet count,
word count, figure count, no tables, implication-leads. Rewrite if any
fails."

### Slide block parsing

`content.py :: _parse_slide_blocks`

The content agent emits each slide as a markdown block:

```markdown
## Slide 1 — EV battery growth outpaces GDP

**Key Message:** Lithium-ion capacity in EU grows 4× faster than overall manufacturing.
**Layout:** Two-column: bullets left, bar chart right

### Content
- Battery capacity at 1.2 TWh by 2030 [3]
- Investment topped €18B in 2024 [1]
- ...

### Visuals
**Chart:** ...

### Sources
1. **[1]** — ...
2. **[3]** — ...
```

The orchestrator parses these out via regex (`_SLIDE_HEADER_RE`) and
populates `Slide` objects. Revisions overwrite by `slide_number`.

### Authored vs. approved

The content agent is told "user approves with 'approve' / 'next' / etc."
but the orchestrator doesn't track per-slide approval state — it just
collects whatever `## Slide N` blocks the agent emits, in whatever order
they appear. When the user says "approve all", the agent emits every
remaining slide in one response and the orchestrator picks them all up.

---

## State management

`market_research_deck_agent/state.py`

`SessionState` is a single pydantic model holding everything for one
session: wizard history, brain history, content history, inputs, outline,
findings, citations, evaluations, authored slides. The store is an
in-memory dict keyed by session ID.

### What gets persisted across turns

- `wizard_history` — only the user/assistant text turns (no JSON
  approvals).
- `brain_history` — full ReAct trace including tool calls and tool results,
  so the brain remembers what it tried. Truncated at
  `BRAIN_HISTORY_MAX_MESSAGES` (drops complete user-bounded turns).
- `content_history` — full content-agent conversation, including the
  research context as the first turn.

### Brain history truncation

When the history exceeds the cap, the orchestrator drops complete turns
from the front — never splits a `(user, assistant+tool_calls,
tool_results)` triplet, which would leave dangling tool-call IDs and break
the OpenAI API contract. See `_persist_brain_turn()` in `agent.py`.

---

## Streaming protocol

The web UI talks to the server via Server-Sent Events. Each event is a
JSON object:

```json
{"type": "chunk", "content": "..."}     // body chunk for the current message
{"type": "state", "phase": "research", "slides_authored": 3, ...}  // snapshot
{"type": "error", "content": "..."}     // server-side error
{"type": "done"}                         // end of stream
```

The chat UI splits the chunk stream at `<think>...</think>` boundaries and
renders the inside as a collapsible block. The `state` event updates the
phase indicator in the header and the action bar (Download .pptx button).

---

## PPTX export

`market_research_deck_agent/pptx_export.py`

Built from scratch with `python-pptx` — no external template required.
Layout details:

- **Title slide** — navy background, big accent bar on the left, market +
  geography subtitle.
- **Content slides** — top accent strip, slide number badge, message-driven
  title, key-message line in italics, body bullets with accent triangles,
  optional visual placeholder box on the right, sources footer.
- **Sources slide** — navy header band, numbered list with `[N] Title · URL`.

Bullet parsing turns the agent's markdown into structured `(text, indent,
[citations])` tuples, then renders each as a paragraph with a triangle
glyph and inline citation tags. Bold and italic markdown markers are
stripped — PPTX runs handle styling at the run level instead of inline
markup.

In **executive mode**, body font drops to 18pt with extra spacing — fewer,
bigger bullets. In **detailed mode**, 14pt with tight spacing — more
density per slide.

---

## Configuration philosophy

Three layers, in priority order:

1. **CLI / library arguments** — explicit overrides for one run.
2. **Environment variables** — set in `.env` or the deployment environment.
3. **Code defaults** in `config.py`.

`Config.resolved()` merges them. The fully-populated `ResolvedConfig` is
what every module operates on — there's no hidden global state once a run
has started.

---

## Trade-offs and known limitations

- **No document upload (yet).** Online research only. Doc-mode (PDF/DOCX/
  XLSX/PPTX extraction with citation threading) is on the roadmap.
- **In-memory sessions.** Sessions disappear on server restart. The state
  module is isolated, so swapping in disk/DB is a future change with no
  surface impact.
- **Single research engine.** Perplexity Sonar is the only search backend.
  Pluggable backends (Brave / Tavily / DuckDuckGo) on the roadmap.
- **Default PPTX template only.** Custom branded templates aren't
  pluggable yet — to use your own theme, override `pptx_export.build_pptx`.
- **No mid-research outline revisions.** Once research starts, the outline
  is locked. The original system this is built from supports re-engaging
  the wizard from inside research; that path is dropped for v1 simplicity.
