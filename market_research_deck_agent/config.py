"""Configuration — env-driven defaults plus a Config dataclass for explicit overrides."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


# =============================================================================
# Module-level defaults
# =============================================================================

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")

PERPLEXITY_API_KEY = os.getenv("PERPLEXITY_API_KEY", "")
PERPLEXITY_BASE_URL = "https://api.perplexity.ai/chat/completions"
SEARCH_MODEL = "sonar-reasoning-pro"            # Direct Perplexity model name
SEARCH_TIMEOUT_SECONDS = 220
RESEARCH_SLEEP_SECONDS = 2                       # Pause between sequential calls

# ── Wizard (Phase 1+2: input + outline) ────────────────────────────
WIZARD_MODEL = os.getenv("WIZARD_MODEL", "google/gemini-2.5-flash")
WIZARD_TEMPERATURE = 0.4
WIZARD_MAX_TOKENS = 32768
WIZARD_TIMEOUT = 220
WIZARD_STREAM_TIMEOUT = 30
WIZARD_MAX_RETRIES = 1
WIZARD_MAX_HISTORY = 60

# ── Brain (Phase 3: research orchestrator) ─────────────────────────
BRAIN_MODEL = os.getenv("BRAIN_MODEL", "anthropic/claude-sonnet-4-5")
BRAIN_TEMPERATURE = 0.4
BRAIN_MAX_TOKENS = 26384
BRAIN_TIMEOUT = 240

REACT_MAX_ITERATIONS = int(os.getenv("REACT_MAX_ITERATIONS", "60"))
BRAIN_HISTORY_MAX_MESSAGES = 120
BRAIN_TOOL_RESULT_MAX_CHARS = 2000

# ── Extractor (cheap finding extraction from search results) ───────
EXTRACTOR_MODEL = os.getenv("EXTRACTOR_MODEL", "anthropic/claude-haiku-4-5")
EXTRACTOR_MAX_TOKENS = 32768
EXTRACTOR_TEMPERATURE = 0.1

# ── Evaluator (per-slide dimension scorer) ─────────────────────────
EVALUATOR_MODEL = os.getenv("EVALUATOR_MODEL", "anthropic/claude-sonnet-4-5")
EVALUATOR_MAX_TOKENS = 32000
EVALUATOR_TEMPERATURE = 0.0
GAP_THRESHOLD = int(os.getenv("GAP_THRESHOLD", "7"))   # 0-10 scale

# ── Content (Phase 4: slide authoring) ─────────────────────────────
CONTENT_MODEL = os.getenv("CONTENT_MODEL", "anthropic/claude-sonnet-4-5")
CONTENT_TEMPERATURE = 0.3
CONTENT_MAX_TOKENS = 32000
CONTENT_TIMEOUT = 360
CONTENT_MAX_RETRIES = 1
CONTENT_MAX_HISTORY = 80
CONTENT_MAX_ITERATIONS = 5

# ── Outline limits ─────────────────────────────────────────────────
MIN_SLIDES = int(os.getenv("MIN_SLIDES", "2"))
MAX_SLIDES = int(os.getenv("MAX_SLIDES", "8"))


# =============================================================================
# Domain enums (used in the wizard prompt and validation)
# =============================================================================

OBJECTIVES = {
    "growth_strategy":          "Identify market opportunities and growth paths",
    "market_entry":             "Assess barriers, competition, and entry strategies",
    "m&a":                      "Evaluate acquisition targets and market consolidation",
    "product_strategy":         "Understand customer needs and product positioning",
    "competitive_intelligence": "Deep-dive on competitor landscape",
    "regulatory_landscape":     "Analyze regulations, compliance, and legal barriers",
    "general":                  "Broad market overview without specific focus",
}

GEOGRAPHIES = [
    "Global", "Europe", "DACH", "North America", "Asia-Pacific", "EMEA", "LATAM",
]

SLIDE_TYPES = [
    "market_snapshot",
    "key_trends",
    "competitive_view",
    "regulatory_impact",
    "strategic_implications",
    "outlook",
]

AUDIENCE_MODES = ("executive", "detailed")


# =============================================================================
# Programmatic config
# =============================================================================


@dataclass
class Config:
    """Explicit configuration. Any field left as None falls back to the env var."""

    openai_api_key: Optional[str] = None
    openai_base_url: Optional[str] = None
    perplexity_api_key: Optional[str] = None

    wizard_model: Optional[str] = None
    brain_model: Optional[str] = None
    extractor_model: Optional[str] = None
    evaluator_model: Optional[str] = None
    content_model: Optional[str] = None

    min_slides: Optional[int] = None
    max_slides: Optional[int] = None
    gap_threshold: Optional[int] = None
    react_max_iterations: Optional[int] = None

    def resolved(self) -> "ResolvedConfig":
        return ResolvedConfig(
            openai_api_key=self.openai_api_key or OPENAI_API_KEY,
            openai_base_url=self.openai_base_url or OPENAI_BASE_URL,
            perplexity_api_key=self.perplexity_api_key or PERPLEXITY_API_KEY,
            wizard_model=self.wizard_model or WIZARD_MODEL,
            brain_model=self.brain_model or BRAIN_MODEL,
            extractor_model=self.extractor_model or EXTRACTOR_MODEL,
            evaluator_model=self.evaluator_model or EVALUATOR_MODEL,
            content_model=self.content_model or CONTENT_MODEL,
            min_slides=self.min_slides if self.min_slides is not None else MIN_SLIDES,
            max_slides=self.max_slides if self.max_slides is not None else MAX_SLIDES,
            gap_threshold=(
                self.gap_threshold if self.gap_threshold is not None else GAP_THRESHOLD
            ),
            react_max_iterations=(
                self.react_max_iterations
                if self.react_max_iterations is not None
                else REACT_MAX_ITERATIONS
            ),
        )


@dataclass
class ResolvedConfig:
    """A Config with every field populated. Internal — use Config to construct."""

    openai_api_key: str
    openai_base_url: str
    perplexity_api_key: str

    wizard_model: str
    brain_model: str
    extractor_model: str
    evaluator_model: str
    content_model: str

    min_slides: int
    max_slides: int
    gap_threshold: int
    react_max_iterations: int
