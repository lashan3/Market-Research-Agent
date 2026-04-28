"""Phase 3 — Research: Perplexity search + Haiku extractor + Sonnet evaluator.

Three pieces:
  - search_perplexity()  : run a single Perplexity Sonar query
  - extract_findings()   : Haiku extraction with hard on-scope gates
  - evaluate_slides()    : Sonnet scores each slide on dimensions (one-way ratchet)
"""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import List, Optional, Tuple

import requests

from market_research_deck_agent.config import (
    EVALUATOR_MAX_TOKENS,
    EVALUATOR_TEMPERATURE,
    EXTRACTOR_MAX_TOKENS,
    EXTRACTOR_TEMPERATURE,
    PERPLEXITY_BASE_URL,
    ResolvedConfig,
    SEARCH_MODEL,
    SEARCH_TIMEOUT_SECONDS,
)
from market_research_deck_agent.llm import call_llm_with_retry, strip_code_fences
from market_research_deck_agent.prompts import (
    EVALUATOR_PROMPT_TEMPLATE,
    EXTRACTOR_SYSTEM,
)
from market_research_deck_agent.state import (
    DimensionEval,
    Finding,
    SessionState,
    SlideEvaluation,
    register_citation,
    save_findings,
)


# =============================================================================
# Perplexity search
# =============================================================================


def search_perplexity(
    query: str, perplexity_api_key: str
) -> Tuple[str, List[dict]]:
    """Run a single Sonar query. Returns (content_with_src_markers, citations).

    The content has [SRC-1], [SRC-2]... markers inline. The citations list
    has {url, title, domain, src_tag} for each marker. The caller is
    responsible for registering them in state.citations_master.
    """
    if not perplexity_api_key:
        raise RuntimeError("PERPLEXITY_API_KEY is not set")

    resp = requests.post(
        PERPLEXITY_BASE_URL,
        headers={
            "Authorization": f"Bearer {perplexity_api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": SEARCH_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a research assistant. Answer comprehensively and "
                        "include numeric specifics where available."
                    ),
                },
                {"role": "user", "content": query},
            ],
        },
        timeout=(60, SEARCH_TIMEOUT_SECONDS),
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Perplexity {resp.status_code}: {resp.text[:300]}")

    data = resp.json()
    content = data["choices"][0]["message"]["content"]
    raw_citations = data.get("citations", [])

    # Normalize citations to a list of {url, title, domain}.
    citations: List[dict] = []
    for c in raw_citations:
        if isinstance(c, str):
            citations.append({
                "url": c,
                "title": _domain_from_url(c) or c,
                "domain": _domain_from_url(c),
            })
        elif isinstance(c, dict):
            citations.append({
                "url": c.get("url", ""),
                "title": c.get("title", "") or c.get("url", ""),
                "domain": _domain_from_url(c.get("url", "")),
            })

    return content, citations


def _domain_from_url(url: str) -> str:
    if not url:
        return ""
    try:
        return urllib.parse.urlparse(url).netloc.removeprefix("www.")
    except Exception:
        return ""


def replace_citation_markers(
    state: SessionState, content: str, citations: List[dict]
) -> str:
    """Replace Perplexity's [1], [2] markers with our [SRC-X] tags.

    Registers each unique URL in state.citations_master and substitutes the
    bracketed numeric markers in `content` with the assigned [SRC-X] tag.
    """
    # Map Perplexity's index (1-based) to a SRC-X tag.
    index_to_src: dict = {}
    for i, c in enumerate(citations, start=1):
        src_tag = register_citation(
            state, title=c.get("title", ""), url=c.get("url", ""),
            domain=c.get("domain", ""),
        )
        index_to_src[i] = src_tag

    def _repl(m: re.Match) -> str:
        nums = [int(n) for n in re.findall(r"\d+", m.group(0))]
        tags = [index_to_src.get(n) for n in nums if n in index_to_src]
        tags = [t for t in tags if t]
        if not tags:
            return ""
        return "[" + ", ".join(tags) + "]"

    # Match plain numeric refs like [1], [2,3], [1, 4]
    return re.sub(r"\[(\d+(?:\s*,\s*\d+)*)\]", _repl, content)


# =============================================================================
# Haiku finding extractor
# =============================================================================


def extract_findings(
    state: SessionState,
    config: ResolvedConfig,
    content: str,
    target_slides: List[int],
    target_dimensions: Optional[List[str]] = None,
) -> List[Finding]:
    """Extract structured findings from a Perplexity response.

    The content already has [SRC-X] markers (replace_citation_markers ran).
    The extractor's job is to pick out the on-scope facts and tag them with
    target_slides.
    """
    user_msg = _build_extractor_user_msg(state, content, target_slides, target_dimensions)

    response = call_llm_with_retry(
        api_key=config.openai_api_key,
        base_url=config.openai_base_url,
        model=config.extractor_model,
        messages=[
            {"role": "system", "content": EXTRACTOR_SYSTEM},
            {"role": "user", "content": user_msg},
        ],
        temperature=EXTRACTOR_TEMPERATURE,
        max_tokens=EXTRACTOR_MAX_TOKENS,
        timeout=300,
        max_retries=2,
    )
    raw = strip_code_fences(response["choices"][0]["message"].get("content", "{}"))

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # Try to find a JSON array/object inside the text
        match = re.search(r"(\[[\s\S]*\]|\{[\s\S]*\})", raw)
        if not match:
            return []
        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            return []

    if isinstance(data, dict):
        items = data.get("findings", data.get("data", []))
    elif isinstance(data, list):
        items = data
    else:
        items = []

    findings: List[Finding] = []
    for f in items:
        if not isinstance(f, dict) or not f.get("text"):
            continue
        slides = [int(s) for s in (f.get("slides") or []) if str(s).strip().isdigit()]
        if not slides:
            slides = list(target_slides)
        findings.append(Finding(text=f["text"], slides=slides))

    return findings


def _build_extractor_user_msg(
    state: SessionState,
    content: str,
    target_slides: List[int],
    target_dimensions: Optional[List[str]],
) -> str:
    inputs = state.inputs
    slides = state.outline

    market = inputs.market or "-"
    geography = inputs.geography or "-"

    outline_lines = []
    for s in slides:
        if s.slide_number not in target_slides:
            continue
        outline_lines.append(
            f"Slide {s.slide_number}: {s.title}\n"
            f"  Purpose: {s.purpose}\n"
            f"  Questions: {', '.join(s.guiding_questions)}\n"
            f"  Data hints: {', '.join(s.data_requirements)}"
        )

    parts = [
        f"TARGET MARKET: {market}",
        f"TARGET GEOGRAPHY: {geography}",
        "(Findings that don't match BOTH should be rejected.)",
        "",
        f"OUTLINE TARGET SLIDES:\n{chr(10).join(outline_lines) or 'none'}",
    ]
    if target_dimensions:
        parts += [
            "",
            f"TARGETED DIMENSIONS (prioritise findings closing these): "
            f"{'; '.join(target_dimensions)}",
        ]

    parts += ["", "SOURCE CONTENT:", "", content]
    return "\n".join(parts)


# =============================================================================
# Sonnet per-slide evaluator (dimension scoring with one-way ratchet)
# =============================================================================


def evaluate_slides(
    state: SessionState, config: ResolvedConfig
) -> dict:
    """Score every slide on dimensions. One-way ratchet: never decreases.

    Mutates state.slide_evaluations, state.coverage_per_slide,
    state.gaps_per_slide, state.overall_coverage.
    """
    prev_evals = state.slide_evaluations

    new_evals: dict = {}
    coverage_per_slide: dict = {}
    gaps_per_slide: dict = {}

    for slide in state.outline:
        snum = slide.slide_number
        slide_findings = state.findings_by_slide.get(str(snum), [])

        evaluation = _evaluate_one_slide(state, config, slide, slide_findings)
        prev = prev_evals.get(str(snum))

        if evaluation is None:
            # API failure — preserve prior evaluation if any.
            if prev:
                new_evals[str(snum)] = prev
                continue
            else:
                # No prior, no new — empty placeholder.
                new_evals[str(snum)] = SlideEvaluation()
                continue

        # One-way ratchet: never demote.
        if prev and evaluation.slide_score < prev.slide_score:
            new_evals[str(snum)] = prev
        else:
            new_evals[str(snum)] = evaluation

    # Compute coverage per slide (slide_score → percentage) + gaps list.
    for snum_str, ev in new_evals.items():
        coverage_per_slide[snum_str] = ev.slide_score * 10.0
        gaps = [
            d for d in ev.dimensions
            if d.coverage < config.gap_threshold
        ]
        gaps_per_slide[snum_str] = gaps

    overall = (
        sum(coverage_per_slide.values()) / max(len(coverage_per_slide), 1)
        if coverage_per_slide
        else 0.0
    )

    state.slide_evaluations = new_evals
    state.coverage_per_slide = coverage_per_slide
    state.gaps_per_slide = gaps_per_slide
    state.overall_coverage = overall
    state.touch()

    return {
        "overall_coverage": overall,
        "coverage_per_slide": coverage_per_slide,
        "gaps_per_slide": gaps_per_slide,
    }


def _evaluate_one_slide(
    state: SessionState,
    config: ResolvedConfig,
    slide,
    slide_findings: List[Finding],
) -> Optional[SlideEvaluation]:
    """Single Sonnet call to evaluate one slide. Returns None on failure."""
    if not slide_findings:
        return SlideEvaluation(
            slide_score=0,
            dimensions=[
                DimensionEval(
                    name="Overall coverage",
                    coverage=0,
                    what_missing="No findings extracted for this slide yet.",
                )
            ],
            contributing_findings=[],
        )

    inputs = state.inputs
    scope_block = (
        f"Market: {inputs.market or '-'}\n"
        f"Geography: {inputs.geography or '-'}\n"
        f"Objective: {inputs.objective or '-'}"
    )

    findings_block = "\n".join(
        f"- [{f.id}] {f.text}" for f in slide_findings[:80]
    )

    prompt = EVALUATOR_PROMPT_TEMPLATE.format(
        scope_block=scope_block,
        slide_number=slide.slide_number,
        slide_title=slide.title,
        slide_type=slide.slide_type or "-",
        slide_purpose=slide.purpose,
        guiding_questions="\n".join(f"  - {q}" for q in slide.guiding_questions) or "  -",
        data_requirements="\n".join(f"  - {d}" for d in slide.data_requirements) or "  -",
        finding_count=len(slide_findings),
        findings_block=findings_block,
    )

    try:
        response = call_llm_with_retry(
            api_key=config.openai_api_key,
            base_url=config.openai_base_url,
            model=config.evaluator_model,
            messages=[
                {"role": "system", "content": prompt},
                {
                    "role": "user",
                    "content": "Evaluate the slide above using the rubric. Return JSON only.",
                },
            ],
            temperature=EVALUATOR_TEMPERATURE,
            max_tokens=EVALUATOR_MAX_TOKENS,
            timeout=240,
            max_retries=2,
        )
    except Exception:
        return None

    raw = strip_code_fences(response["choices"][0]["message"].get("content", "{}"))
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None

    return SlideEvaluation(
        slide_score=int(data.get("slide_score", 0)),
        dimensions=[
            DimensionEval(
                name=d.get("name", ""),
                coverage=int(d.get("coverage", 0)),
                what_missing=d.get("what_missing", ""),
            )
            for d in data.get("dimensions", [])
        ],
        contributing_findings=data.get("contributing_findings", []),
    )


# =============================================================================
# Coverage dashboard rendering (pipeline-side, not LLM)
# =============================================================================


def render_coverage_dashboard(state: SessionState, threshold: int) -> str:
    """Render the coverage dashboard as markdown."""
    overall = state.overall_coverage
    threshold_pct = threshold * 10.0

    total = len(state.outline)
    below = sum(
        1 for snum_str in state.coverage_per_slide
        if state.coverage_per_slide[snum_str] < threshold_pct
    )

    lines = [
        "## 📊 Coverage Dashboard\n",
        f"**Overall:** {overall:.0f}%   ·   **Below threshold ({threshold_pct:.0f}%):** {below}/{total}\n",
        "| # | Slide | Coverage | Status |",
        "|---|-------|----------|--------|",
    ]

    for slide in state.outline:
        snum_str = str(slide.slide_number)
        cov = state.coverage_per_slide.get(snum_str, 0.0)
        if cov >= threshold_pct:
            icon = "✅"
        elif cov >= 40:
            icon = "🟡"
        else:
            icon = "🔴"
        lines.append(
            f"| {slide.slide_number} | {slide.title[:50]} | {cov:.0f}% | {icon} |"
        )

    # Per-slide gap details
    any_gaps = False
    for slide in state.outline:
        snum_str = str(slide.slide_number)
        gaps = state.gaps_per_slide.get(snum_str, [])
        if not gaps:
            continue
        if not any_gaps:
            lines.append("\n### Open gaps")
            any_gaps = True
        lines.append(f"\n**Slide {slide.slide_number}: {slide.title}**")
        for g in gaps:
            lines.append(f"- *{g.name}* ({g.coverage}/10): {g.what_missing or '—'}")

    return "\n".join(lines) + "\n"
