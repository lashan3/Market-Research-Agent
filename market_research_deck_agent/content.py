"""Phase 4 — Content: slide-by-slide authoring sub-agent.

The content agent receives the full research context as the first turn of
its conversation, then drafts slides one at a time with user approval. The
orchestrator parses authored slide blocks out of the assistant's responses
and stores them as `Slide` objects on the session state.
"""

from __future__ import annotations

import re
import threading
from typing import Generator, List, Optional

from market_research_deck_agent.config import (
    CONTENT_MAX_HISTORY,
    CONTENT_MAX_RETRIES,
    CONTENT_MAX_TOKENS,
    CONTENT_TEMPERATURE,
    CONTENT_TIMEOUT,
    ResolvedConfig,
)
from market_research_deck_agent.llm import stream_llm_with_tools
from market_research_deck_agent.prompts import CONTENT_PROMPT, build_content_context
from market_research_deck_agent.state import SessionState, Slide


def run_content_turn(
    state: SessionState,
    current_msg: str,
    config: ResolvedConfig,
    *,
    cancel_event: Optional[threading.Event] = None,
) -> Generator[str, None, None]:
    """Run one content-phase turn. Streams text to the user.

    Mutates state.content_history. Parses slide blocks out of the assistant
    response and stores them in state.authored_slides (replacing existing
    entries with the same slide_number on revision). Honours `cancel_event`
    between stream chunks.
    """
    history = list(state.content_history)

    # Inject research context on the very first turn.
    if not history:
        context_msg = build_content_context(state)
        history = [
            {"role": "user", "content": context_msg},
            {
                "role": "assistant",
                "content": (
                    "[Research context received. I have the full outline, all "
                    "findings, and the citation registry. Ready to begin.]"
                ),
            },
        ]

    if len(history) > CONTENT_MAX_HISTORY:
        history = history[:2] + history[-(CONTENT_MAX_HISTORY - 2):]

    messages = [{"role": "system", "content": CONTENT_PROMPT}]
    messages.extend(history)
    messages.append({"role": "user", "content": current_msg})

    full_response = ""
    try:
        for chunk_type, chunk_data in stream_llm_with_tools(
            api_key=config.openai_api_key,
            base_url=config.openai_base_url,
            model=config.content_model,
            messages=messages,
            tools=None,                # Content agent has no tools in v1
            temperature=CONTENT_TEMPERATURE,
            max_tokens=CONTENT_MAX_TOKENS,
            timeout=CONTENT_TIMEOUT,
        ):
            if cancel_event is not None and cancel_event.is_set():
                return
            if chunk_type == "text":
                full_response += chunk_data
                yield chunk_data
    except Exception as e:
        yield f"\n\n⚠️ Content agent call failed: {e}"
        return

    if not full_response.strip():
        yield "⚠️ Content agent returned an empty response."
        return

    # Detect audience selection on the first user turn.
    if not state.audience:
        audience = _detect_audience(current_msg)
        if audience:
            state.audience = audience

    # Parse any slide blocks out of the response and merge into authored_slides.
    new_slides = _parse_slide_blocks(full_response)
    if new_slides:
        existing = {s.slide_number: s for s in state.authored_slides}
        for s in new_slides:
            existing[s.slide_number] = s
        state.authored_slides = sorted(existing.values(), key=lambda s: s.slide_number)
        # Mark deck as done if all outline slides have been authored.
        if state.outline and all(
            any(a.slide_number == o.slide_number for a in state.authored_slides)
            for o in state.outline
        ):
            # Don't auto-mark done; user explicitly closes via "compile" /
            # "approve all" — we just check completeness here.
            pass

    history.append({"role": "user", "content": current_msg})
    history.append({"role": "assistant", "content": full_response})
    state.content_history = history
    state.touch()


# =============================================================================
# Audience detection (run on the user's first content-phase reply)
# =============================================================================

_EXEC_PHRASES = ("executive", "exec", "c-suite", "csuite", "board")
_DETAILED_PHRASES = ("detailed", "detail", "analyst", "dense", "full")


def _detect_audience(msg: str) -> Optional[str]:
    m = msg.lower().strip()
    if any(p in m for p in _EXEC_PHRASES):
        return "executive"
    if any(p in m for p in _DETAILED_PHRASES):
        return "detailed"
    return None


# =============================================================================
# Slide-block parser
# =============================================================================

# Matches "## Slide 1 — Title" or "## Slide 1 - Title" (em-dash or hyphen)
_SLIDE_HEADER_RE = re.compile(
    r"^##\s*Slide\s+(\d+)\s*[—\-–]\s*(.+?)\s*$",
    re.MULTILINE,
)


def _parse_slide_blocks(text: str) -> List[Slide]:
    """Extract `## Slide N — Title` blocks from a content-agent response."""
    matches = list(_SLIDE_HEADER_RE.finditer(text))
    if not matches:
        return []

    slides: List[Slide] = []
    for i, m in enumerate(matches):
        try:
            num = int(m.group(1))
        except ValueError:
            continue
        title = m.group(2).strip()
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[body_start:body_end].strip()

        slides.append(
            Slide(
                slide_number=num,
                title=title,
                key_message=_extract_section(body, "Key Message"),
                layout=_extract_section(body, "Layout"),
                content_md=_extract_section(body, "### Content", header_style="hash"),
                visual_md=_extract_section(body, "### Visuals", header_style="hash"),
                sources=_extract_source_nums(body),
            )
        )
    return slides


def _extract_section(body: str, label: str, header_style: str = "bold") -> str:
    """Extract the text under a labelled section.

    `header_style="bold"` matches `**Label:** value` (single line).
    `header_style="hash"`  matches `### Label` (multi-line block until next ###).
    """
    if header_style == "bold":
        m = re.search(rf"\*\*{re.escape(label)}:\*\*\s*(.+)", body)
        return m.group(1).strip() if m else ""

    # hash style — match block from "### Label" until next "###" or end-of-text.
    pattern = rf"{re.escape(label)}\s*\n([\s\S]*?)(?=\n###\s|\n---\s*\n|\Z)"
    m = re.search(pattern, body)
    return m.group(1).strip() if m else ""


def _extract_source_nums(body: str) -> List[int]:
    """Pull citation numbers from the body — any `[N]` references."""
    nums = sorted({int(n) for n in re.findall(r"\[(\d+)\]", body)})
    return nums
