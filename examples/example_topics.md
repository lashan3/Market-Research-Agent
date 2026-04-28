# Example topics

Each row below is a complete starting prompt — you can paste any of them as
your first message in the wizard, or use them directly with `market-deck create`.

---

## Market entry

| Market | Geography | Target |
|---|---|---|
| EV battery manufacturing | Europe | Tier-1 OEMs evaluating local capacity |
| No-code website builders | DACH | New entrant from North America |
| Sustainable aviation fuel | EMEA | Industrial gas company diversifying |
| Recycled textile fibers | Europe | Specialty chemicals producer |

```bash
market-deck create \
  --market "EV battery manufacturing" \
  --geography "Europe" \
  --objective "market_entry" \
  --time-horizon "2025-2030" \
  --output ev_batteries_eu.pptx
```

---

## Competitive intelligence

| Market | Competitors |
|---|---|
| Generative AI in healthcare | Hippocratic AI, Abridge, Suki, Nuance |
| Enterprise data governance platforms | Collibra, Alation, Atlan, Informatica |
| Workflow automation for SMBs | Zapier, Make, n8n, Workato |

```bash
market-deck create \
  --market "Generative AI in healthcare" \
  --geography "North America" \
  --objective "competitive_intelligence" \
  --competitors "Hippocratic AI, Abridge, Suki" \
  --audience "executive" \
  --output gen_ai_healthcare.pptx
```

---

## Growth strategy

| Market | Geography | Time horizon |
|---|---|---|
| Specialty chemicals | EMEA | 2024–2029 |
| Industrial robotics for manufacturing | DACH | next 12-24 months |
| Cybersecurity for SMBs | UK and Ireland | current state + 3 years |

```bash
market-deck create \
  --market "Specialty chemicals" \
  --geography "EMEA" \
  --objective "growth_strategy" \
  --focus-questions "What are the highest-CAGR sub-segments? Which regulatory drivers reshape demand?" \
  --time-horizon "2024-2029" \
  --output specialty_chemicals_emea.pptx
```

---

## Regulatory landscape

| Market | Geography |
|---|---|
| AI / large language models | EU vs. US vs. UK |
| Digital banking | Southeast Asia |
| Sustainability reporting | Global (CSRD, SEC, TCFD) |

```bash
market-deck create \
  --market "AI medical devices regulation" \
  --geography "European Union" \
  --objective "regulatory_landscape" \
  --output ai_medical_eu.pptx
```

---

## M&A target landscape

| Market | Buyer profile |
|---|---|
| Digital health European medtech | PE buyers, growth stage |
| Vertical SaaS for insurance | Strategic acquirer, mid-market |
| Renewable energy infrastructure | Infra fund, brownfield |

```bash
market-deck create \
  --market "Digital health medtech" \
  --geography "Europe" \
  --objective "m&a" \
  --focus-questions "Which growth-stage targets exist? What integration risks?" \
  --output digital_health_ma.pptx
```

---

## Tips for sharper output

**Be specific about scope.** Vague topics produce vague decks.
- ❌ "Renewable energy"
- ✅ "Offshore wind in the North Sea, projects commissioned 2023–2025"

**Name the entities you want covered.** If you have specific competitors or
target companies in mind, list them — the agent will dedicate at least one
slide to direct comparison.

**Use the wizard to refine the outline.** After it drafts the outline, you
can add slides ("add a slide on customer segments"), reorder, combine, or
change the framing — the agent re-renders the full outline after each edit.

**Pick the audience mode that fits the room.**
- `executive` for C-suite / board readouts. 4–7 short bullets per slide.
- `detailed` for working sessions / analyst readouts. Dense slides with full data.

**Don't gate yourself on coverage.** The dashboard always offers "move to
content" as an option, regardless of coverage level. If 70% is enough for
your purpose, move on — the agent will mark sparse-research slides clearly.
