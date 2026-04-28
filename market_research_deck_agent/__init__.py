"""Market Research Deck Agent — multi-agent slide generation with cited research."""

from market_research_deck_agent.agent import SlideDeckAgent
from market_research_deck_agent.config import Config
from market_research_deck_agent.state import (
    ResearchInputs,
    OutlineSlide,
    Slide,
    Deck,
    SessionState,
)

__all__ = [
    "SlideDeckAgent",
    "Config",
    "ResearchInputs",
    "OutlineSlide",
    "Slide",
    "Deck",
    "SessionState",
]
__version__ = "0.1.0"
