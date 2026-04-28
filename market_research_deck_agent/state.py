"""Session state — pydantic models + an in-memory session store.

Each session captures: user inputs, the approved outline, accumulated research
findings, evaluator scores, content history, and the final compiled deck.

For v1 the store is a process-local dict — sessions evaporate on server
restart. The model boundaries are clean enough that swapping in disk/DB
storage is a future change with no surface impact.
"""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field


# =============================================================================
# User-facing models (the public API surface)
# =============================================================================


class ResearchInputs(BaseModel):
    """The scope of a single deck."""

    market: str = ""
    geography: str = ""
    objective: str = ""
    target_companies: List[str] = Field(default_factory=list)
    competitors: List[str] = Field(default_factory=list)
    focus_questions: List[str] = Field(default_factory=list)
    time_horizon: str = ""
    prefer_sources: List[str] = Field(default_factory=list)
    exclude_sources: List[str] = Field(default_factory=list)


class OutlineSlide(BaseModel):
    """A slide in the approved outline (before content is authored)."""

    slide_number: int
    title: str
    slide_type: str = ""
    purpose: str = ""
    guiding_questions: List[str] = Field(default_factory=list)
    data_requirements: List[str] = Field(default_factory=list)


class Slide(BaseModel):
    """An authored slide ready for export."""

    slide_number: int
    title: str
    key_message: str = ""
    layout: str = ""
    content_md: str = ""           # Body content as markdown
    visual_md: str = ""            # Chart / table description as markdown
    sources: List[int] = Field(default_factory=list)   # 1-based indices into Deck.citations
    approved: bool = False


class Citation(BaseModel):
    """One entry in a deck's citation registry."""

    num: int
    title: str
    url: str
    domain: str = ""


class Deck(BaseModel):
    """The final output — a deck plus its global citation registry."""

    inputs: ResearchInputs
    audience: Literal["executive", "detailed"] = "detailed"
    slides: List[Slide] = Field(default_factory=list)
    citations: List[Citation] = Field(default_factory=list)

    def save_pptx(self, path: str) -> str:
        """Render to a .pptx file. Returns the file path."""
        from market_research_deck_agent.pptx_export import build_pptx

        return build_pptx(self, path)


# =============================================================================
# Internal session models — what the orchestrator carries between turns
# =============================================================================


class Finding(BaseModel):
    """One factual finding extracted from a Perplexity result."""

    id: str = Field(default_factory=lambda: f"f_{uuid.uuid4().hex[:8]}")
    text: str
    slides: List[int] = Field(default_factory=list)


class CitationEntry(BaseModel):
    """An item in citations_master — global to the session, used to resolve [SRC-X]."""

    id: str          # SRC-1, SRC-2, ...
    title: str = ""
    url: str = ""
    domain: str = ""


class WebSearchRecord(BaseModel):
    query: str
    target_slides: List[int] = Field(default_factory=list)
    findings_count: int = 0


class DimensionEval(BaseModel):
    name: str
    coverage: int = 0         # 0–10
    what_missing: str = ""


class SlideEvaluation(BaseModel):
    slide_score: int = 0      # 0–10
    dimensions: List[DimensionEval] = Field(default_factory=list)
    contributing_findings: List[str] = Field(default_factory=list)


class SessionState(BaseModel):
    """Everything the agent carries between turns of a single session."""

    session_id: str
    created_at: str = Field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    last_updated: str = Field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    # Phase: input → outline → research → content → done
    phase: Literal["input", "outline", "research", "content", "done"] = "input"

    # Wizard conversation history (input + outline phases).
    wizard_history: List[dict] = Field(default_factory=list)

    # Brain conversation history (research phase).
    brain_history: List[dict] = Field(default_factory=list)

    inputs: ResearchInputs = Field(default_factory=ResearchInputs)
    outline: List[OutlineSlide] = Field(default_factory=list)
    outline_approved: bool = False

    # Research data
    citations_master: List[CitationEntry] = Field(default_factory=list)
    next_src_id: int = 1
    findings_by_slide: Dict[str, List[Finding]] = Field(default_factory=dict)
    all_findings: Dict[str, Finding] = Field(default_factory=dict)
    finding_text_hashes: Dict[str, str] = Field(default_factory=dict)
    web_searches: List[WebSearchRecord] = Field(default_factory=list)
    coverage_per_slide: Dict[str, float] = Field(default_factory=dict)
    gaps_per_slide: Dict[str, List[DimensionEval]] = Field(default_factory=dict)
    overall_coverage: float = 0.0
    slide_evaluations: Dict[str, SlideEvaluation] = Field(default_factory=dict)

    # Content authoring
    audience: Literal["executive", "detailed", ""] = ""
    content_history: List[dict] = Field(default_factory=list)
    authored_slides: List[Slide] = Field(default_factory=list)

    def touch(self) -> None:
        self.last_updated = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# =============================================================================
# Finding dedup (citation-stripped, lowercased, alphanumeric hash)
# =============================================================================

_CITATION_RE = re.compile(r"\[(?:src[- ]?\d+[^\]]*|\d+(?:,\s*\d+)*)\]", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]")
_WHITESPACE_RE = re.compile(r"\s+")


def normalize_finding_text(text: str) -> str:
    """Canonical form of a finding's text for dedup hashing."""
    if not isinstance(text, str):
        return ""
    t = text.lower()
    t = _CITATION_RE.sub(" ", t)
    t = _NON_ALNUM_RE.sub(" ", t)
    t = _WHITESPACE_RE.sub(" ", t).strip()
    return t


def finding_hash(text: str) -> str:
    """12-char md5 of the normalized finding text."""
    normalized = normalize_finding_text(text)
    return hashlib.md5(normalized.encode()).hexdigest()[:12] if normalized else ""


# =============================================================================
# Mutation helpers
# =============================================================================


def register_citation(state: SessionState, *, title: str, url: str, domain: str = "") -> str:
    """Register or look up a citation. Returns the SRC-X tag."""
    if url:
        url_lower = url.strip().lower().rstrip("/")
        for existing in state.citations_master:
            if (existing.url or "").strip().lower().rstrip("/") == url_lower:
                return existing.id

    src_tag = f"SRC-{state.next_src_id}"
    state.next_src_id += 1
    state.citations_master.append(
        CitationEntry(id=src_tag, title=title, url=url, domain=domain)
    )
    return src_tag


def save_findings(state: SessionState, findings: List[Finding]) -> tuple[int, int, int]:
    """Append findings to state with text-hash dedup.

    Returns (added, merged, skipped). When a duplicate is detected its slide
    tags are merged into the canonical entry.
    """
    added = merged = skipped = 0
    for f in findings:
        text = f.text or ""
        h = finding_hash(text)
        if not h or len(normalize_finding_text(text)) < 15:
            skipped += 1
            continue

        existing_id = state.finding_text_hashes.get(h)
        if existing_id and existing_id in state.all_findings:
            existing = state.all_findings[existing_id]
            existing_slides = set(existing.slides or [])
            new_slides = set(f.slides or [])
            extra_slides = new_slides - existing_slides
            if extra_slides:
                existing.slides = sorted(existing_slides | new_slides)
                for snum in extra_slides:
                    state.findings_by_slide.setdefault(str(snum), []).append(existing)
            merged += 1
            continue

        state.finding_text_hashes[h] = f.id
        state.all_findings[f.id] = f
        for snum in f.slides or []:
            state.findings_by_slide.setdefault(str(snum), []).append(f)
        added += 1

    return added, merged, skipped


# =============================================================================
# In-memory session store
# =============================================================================


class SessionStore:
    """Process-local session storage. Swap for a disk-backed implementation if needed."""

    def __init__(self) -> None:
        self._sessions: Dict[str, SessionState] = {}

    def create(self) -> SessionState:
        sid = f"s_{uuid.uuid4().hex[:12]}"
        state = SessionState(session_id=sid)
        self._sessions[sid] = state
        return state

    def get(self, session_id: str) -> Optional[SessionState]:
        return self._sessions.get(session_id)

    def get_or_create(self, session_id: Optional[str] = None) -> SessionState:
        if session_id and session_id in self._sessions:
            return self._sessions[session_id]
        return self.create()

    def delete(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def list(self) -> List[str]:
        return list(self._sessions.keys())
