# Market Research Deck Agent

> A multi-agent system that takes a research scope and produces a fully-cited slide deck — wizard, ReAct research, dimension-scored coverage, slide-by-slide authoring, and a downloadable PowerPoint at the end.

[![Python](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)

---

## What it does

You point the agent at a topic ("EV battery market in Europe, growth-strategy lens") and it walks you through to a finished deck:

1. **Wizard (Gemini Flash)** — collects market, geography, objective, plus any optional context. Sanity-checks each input. Drafts a slide outline you can edit.
2. **Brain (Claude Sonnet, ReAct)** — issues parallel Perplexity searches per slide, extracts findings (Haiku), and runs a dimension-scoped evaluator (Sonnet) that scores every slide on a 0–10 scale per sub-dimension. Surfaces gaps with specific descriptions.
3. **Coverage dashboard** — you see exactly which dimensions are thin and decide whether to do another targeted round, or move on.
4. **Content (Claude Sonnet)** — authors slides one at a time with full citation threading. Two audience modes (executive: 4–7 short bullets; detailed: dense slides). You approve or revise each slide.
5. **Export** — downloads as a real `.pptx` (16:9, professional default theme), with the source list as the final slide.

It's deliberately *guided* rather than fully autonomous — the user owns scope, outline, and per-slide approvals. The model owns the heavy lifting in between.

---

## What it looks like

The UI is chat-style — the wizard walks through scoping, the coverage dashboard appears inline after each research round, and approved slides export as a downloadable `.pptx`. Sketch of the flow:

```
┌──────────────────────────────────────────────────────────────┐
│  Market Research Deck Agent                                     ⚙ 🌙  │
├──────────────────────────────────────────────────────────────┤
│  Phase: research   Slide 3/4 ████████░░░  70% covered        │
├──────────────────────────────────────────────────────────────┤
│  💬 Wizard                                                   │
│     Step 1/4: Market Definition                              │
│     What market do you want to research?                     │
│  > EV batteries in Europe                                    │
│                                                              │
│  💬 Wizard                                                   │
│     Step 2/4: Geography                                      │
│     ✓ EV batteries | - | -                                   │
│     Region? (Global, Europe, North America, DACH, APAC)      │
│  > Europe                                                    │
│                                                              │
│  ───────────────────────────────────────────────────────     │
│                                                              │
│  📊 Coverage Dashboard                                       │
│     Overall: 78%   1/4 slides below threshold                │
│     ✅ Slide 1: Market size & growth — 85%                   │
│     ✅ Slide 2: Top players                — 82%             │
│     🟡 Slide 3: Regulatory landscape       — 64%             │
│         ↳ EU Battery Regulation: missing 2024 deadlines      │
│     ✅ Slide 4: Strategic implications     — 80%             │
│                                                              │
│  Next: search more · upload more · move to content           │
└──────────────────────────────────────────────────────────────┘
```

---

## Highlights

- **Multi-LLM routing per phase.** Different models for different jobs — Gemini Flash for the wizard and finding extraction (cheap, fast), Claude Sonnet for reasoning, research orchestration, and content authoring (smart). Routing is configured per-role, not per-call, so you can swap a single model without touching downstream code.
- **Dimension-based coverage scoring.** Slides aren't scored as one bucket. Each slide is decomposed into 3–5 dimensions (e.g. "EU 2024 market size in EUR", "top 3 competitor revenue", "key regulation impact"), each scored 0–10 by a Sonnet evaluator. Gaps are surfaced with specific `what_missing` descriptions you can act on.
- **One-way coverage ratchet.** Coverage scores never drop between rounds. If a re-evaluation produces a lower score (because the LLM grouped dimensions differently with more findings), the previous score is preserved. Coverage only ever stays flat or improves.
- **Citation registry with content-hash dedup.** Findings hash on a citation-stripped, lowercased, alphanumeric form of their text. Two Perplexity runs that surface the same fact via different sources collapse to one entry — no inflated finding counts, no double-citation in output.
- **Parallel ReAct dispatch.** When the brain issues multiple `search_web` calls in one response, they run on a thread pool — not sequentially.
- **Audience modes that actually constrain output.** "Executive" mode enforces hard rules: 4–7 bullets per slide, max 7 words per bullet, max 1 figure per bullet, no tables. "Detailed" mode lets the model breathe. The mode is locked at slide 1 and applies across the whole deck.
- **Real PPTX export.** Final deck is generated via `python-pptx` — a real `.pptx` file with title slide, content slides, sources slide, and 16:9 widescreen layout. Open it in PowerPoint, Keynote, or Google Slides.
- **Chat-style web UI.** Conversational flow shows the wizard's questions, the coverage dashboard inline, per-slide cards with approve / revise actions, and a final "Download .pptx" button.
- **Provider-agnostic.** Any OpenAI-compatible chat-completions endpoint works. Set `OPENAI_BASE_URL` to OpenAI / OpenRouter / Together / your own gateway.

---

## How it works

```
┌─────────────────────────────────────────────────────────────────┐
│             Phase 1: Wizard (input collection)                  │
│  Gemini Flash, conversational. Validates each input. Skips     │
│  ahead if the user provides multiple fields at once.            │
└──────────────────────────┬──────────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│             Phase 2: Wizard (outline generation)                │
│  Gemini Flash. Drafts 2–8 slides; user can edit before approve. │
│  Each slide has title, slide_type, purpose, guiding_questions,  │
│  data_requirements.                                             │
└──────────────────────────┬──────────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│             Phase 3: Research (ReAct + evaluation)              │
│                                                                 │
│   ┌──────────────┐    ┌──────────────┐    ┌──────────────┐    │
│   │ Brain (Sonnet)│   │ Perplexity   │    │ Extractor    │    │
│   │ orchestrator  │ → │ sonar-       │ ─► │ (Haiku)      │    │
│   └──────────────┘    │ reasoning-pro│    └──────────────┘    │
│         ▼              └──────────────┘            │             │
│   Citation registry ◄──────────────────────────────┘             │
│         │                                                        │
│         ▼                                                        │
│   ┌─────────────────────────────────────┐                       │
│   │ Evaluator (Sonnet, per slide)        │                       │
│   │ Decompose into dimensions + score    │                       │
│   │ One-way ratchet — never decreases    │                       │
│   └─────────────────────────────────────┘                       │
│         │                                                        │
│         ▼                                                        │
│   Coverage dashboard streamed to user                            │
└──────────────────────────┬──────────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│             Phase 4: Content authoring                          │
│  Claude Sonnet. Step 0: pick audience (executive/detailed).     │
│  Step 1: render compact outline, draft Slide 1.                 │
│  Step 2: per-slide review loop with approve/revise. Audience    │
│          rules enforced via self-check (executive mode only).   │
└──────────────────────────┬──────────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│             Export                                              │
│  python-pptx — title slide, content slides, sources slide,      │
│  16:9 widescreen, professional default theme.                   │
└─────────────────────────────────────────────────────────────────┘
```

Long-form architecture write-up: [`docs/architecture.md`](docs/architecture.md).

---

## Quick start

### Docker (one command)

```bash
git clone https://github.com/lashan3/Market-Research-Agent.git
cd market-research-deck-agent
cp .env.example .env
# edit .env — set OPENAI_API_KEY and PERPLEXITY_API_KEY
docker compose up --build
```

Open <http://localhost:8000>.

### Manual install

```bash
git clone https://github.com/lashan3/Market-Research-Agent.git
cd market-research-deck-agent

python -m venv .venv
source .venv/bin/activate   # on Windows: .venv\Scripts\activate
pip install -e .

cp .env.example .env
# edit .env — at minimum set OPENAI_API_KEY and PERPLEXITY_API_KEY

# Web UI:
market-deck serve
# Single-shot CLI mode:
market-deck create \
  --market "EV batteries" \
  --geography "Europe" \
  --objective "market_entry" \
  --audience "executive" \
  --output deck.pptx
```

---

## Configuration

| Variable | Required | Default | What it controls |
|---|---|---|---|
| `OPENAI_API_KEY` | yes | — | Key for the OpenAI-compatible LLM gateway. |
| `OPENAI_BASE_URL` | no | `https://api.openai.com/v1` | Any OpenAI-compatible endpoint (OpenAI / OpenRouter / Requesty / your own). |
| `PERPLEXITY_API_KEY` | yes | — | Powers `search_web`. [Get a key](https://www.perplexity.ai/settings/api). |
| `WIZARD_MODEL` | no | `google/gemini-2.5-flash` | Used for the input + outline phases. Cheap & fast. |
| `BRAIN_MODEL` | no | `anthropic/claude-sonnet-4-5` | ReAct research orchestrator. Must support tool calling. |
| `EXTRACTOR_MODEL` | no | `anthropic/claude-haiku-4-5` | High-volume finding extraction from Perplexity output. |
| `EVALUATOR_MODEL` | no | `anthropic/claude-sonnet-4-5` | Per-slide dimension scorer. |
| `CONTENT_MODEL` | no | `anthropic/claude-sonnet-4-5` | Slide authoring sub-agent. |
| `MIN_SLIDES` / `MAX_SLIDES` | no | `2` / `8` | Outline length range. |
| `GAP_THRESHOLD` | no | `7` | Dimension score below this (0–10) is flagged as a gap. |
| `HOST` / `PORT` | no | `0.0.0.0` / `8000` | Web server bind. |

> Model IDs are written in `provider/model` form so they work on most gateways. If you're hitting OpenAI directly, set `BRAIN_MODEL=gpt-4o`, `WIZARD_MODEL=gpt-4o-mini`, etc.

---

## Usage

### Web UI

```bash
market-deck serve
# → open http://localhost:8000
```

The UI is chat-style. The wizard walks through each step (one question at a time), the coverage dashboard appears inline after every research round, and slides render as cards you can approve or send back for revision. The "Download .pptx" button appears once all slides are approved.

### CLI

```bash
# Run end-to-end with all inputs as flags. Skips the wizard.
market-deck create \
  --market "Generative AI in healthcare" \
  --geography "North America" \
  --objective "competitive_intelligence" \
  --competitors "Hippocratic AI, Abridge, Suki" \
  --audience "executive" \
  --output healthcare_ai_deck.pptx

# Conversational mode — just runs the web server.
market-deck serve
```

### Library

```python
from market_research_deck_agent import SlideDeckAgent, ResearchInputs

agent = SlideDeckAgent()  # picks up env vars from .env

deck = agent.create_deck(
    inputs=ResearchInputs(
        market="EV batteries",
        geography="Europe",
        objective="market_entry",
    ),
    audience="executive",
)

# deck.slides → list of Slide(title, key_message, content_md, sources, ...)
deck.save_pptx("my_deck.pptx")
```

---

## Research objectives the wizard understands

| Objective | What it means |
|---|---|
| `growth_strategy` | Identify market opportunities and growth paths |
| `market_entry` | Assess barriers, competition, and entry strategies |
| `m&a` | Evaluate acquisition targets and market consolidation |
| `product_strategy` | Customer needs and product positioning |
| `competitive_intelligence` | Deep-dive on competitor landscape |
| `regulatory_landscape` | Regulations, compliance, legal barriers |
| `general` | Broad market overview without specific focus |

---

## Audience modes

| Mode | What changes |
|---|---|
| `executive` | 4–7 bullets per slide. Each bullet ≤ 7 words. At most 1 figure per bullet. No tables. Lead with implications, not raw data. Default chart-per-slide (chart carries the data load). |
| `detailed` | No bullet caps. Tables allowed. Dense slides with full citations and sub-bullets. Best for working sessions and analyst readouts. |

The mode is set at the start of the content phase and applies to every slide for the rest of the session.

---

## What's *not* in scope (yet)

- **Document uploads.** The agent researches the live web only. Doc-source mode (PDF/DOCX/XLSX/PPTX extraction with citation threading) was in the original codebase this is built from but is dropped for v1 to keep the repo lean. On the roadmap.
- **Multi-session persistence.** Sessions live in server memory and disappear on restart. Disk-backed sessions are easy to add (the state module is already isolated) — also on the roadmap.
- **Branded PPTX templates.** The export uses a clean professional default theme (16:9 widescreen, Inter font, navy + accent). To use your own template, override the export module.

---

## Roadmap

- [ ] Document upload + Docling extraction (PDF/DOCX/XLSX/PPTX)
- [ ] Disk-persisted sessions (resume after server restart)
- [ ] Custom PPTX template support (drop-in `.pptx` template file)
- [ ] Optional inline charts in slides (Mermaid → image rasterisation)
- [ ] Mid-research outline revisions (re-engage the wizard from the brain)
- [ ] Research brief generation (separate narrative document alongside the deck)

PRs welcome.

---

## License

MIT — see [LICENSE](LICENSE).

## Author

**Muhammad Lashan Ali Zahid**
GitHub: [@lashan3](https://github.com/lashan3)
