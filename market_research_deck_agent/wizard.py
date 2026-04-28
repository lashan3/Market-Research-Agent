"""Phase 1+2 — Wizard: input collection + outline generation.

Drives a streamed conversation with the user via Gemini. When the model
emits a JSON approval block, this module parses it, populates state.inputs +
state.outline, and signals the orchestrator to transition to research phase.
"""

from __future__ import annotations

import json
import re
import threading
import time as _time
from typing import Generator, List, Optional

import requests

from market_research_deck_agent.config import (
    ResolvedConfig,
    WIZARD_MAX_HISTORY,
    WIZARD_MAX_RETRIES,
    WIZARD_MAX_TOKENS,
    WIZARD_STREAM_TIMEOUT,
    WIZARD_TEMPERATURE,
    WIZARD_TIMEOUT,
)
from market_research_deck_agent.prompts import WIZARD_PROMPT
from market_research_deck_agent.state import OutlineSlide, ResearchInputs, SessionState


def run_wizard_turn(
    state: SessionState,
    current_msg: str,
    config: ResolvedConfig,
    *,
    cancel_event: Optional[threading.Event] = None,
) -> Generator[str, None, None]:
    """Run one wizard turn — stream Gemini's response, intercept JSON approval.

    Mutates `state` in-place: appends to wizard_history, sets inputs/outline
    on approval, transitions phase when both are confirmed. Honours
    `cancel_event` between stream chunks.
    """
    history = state.wizard_history

    # Cap history (keep first 2 + last N)
    if len(history) > WIZARD_MAX_HISTORY:
        history = history[:2] + history[-(WIZARD_MAX_HISTORY - 2):]

    messages = [{"role": "system", "content": WIZARD_PROMPT}]
    messages.extend(history)
    messages.append({"role": "user", "content": current_msg})

    payload = {
        "model": config.wizard_model,
        "messages": messages,
        "max_tokens": WIZARD_MAX_TOKENS,
        "temperature": WIZARD_TEMPERATURE,
        "stream": True,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {config.openai_api_key}",
    }

    resp = None
    for attempt in range(WIZARD_MAX_RETRIES + 1):
        try:
            resp = requests.post(
                f"{config.openai_base_url}/chat/completions",
                headers=headers,
                json=payload,
                stream=True,
                timeout=WIZARD_TIMEOUT,
            )
            if resp.status_code < 500:
                break
            if attempt < WIZARD_MAX_RETRIES:
                _time.sleep(2)
        except requests.exceptions.Timeout:
            if attempt < WIZARD_MAX_RETRIES:
                _time.sleep(2)
            else:
                yield "⚠️ Wizard timed out. Please try again."
                return
        except Exception as e:
            yield f"⚠️ Wizard connection failed: {e}"
            return

    if resp is None or resp.status_code != 200:
        status = resp.status_code if resp else "N/A"
        text = resp.text[:200] if resp else "No response"
        yield f"⚠️ Wizard LLM error {status}: {text}"
        return

    # Stream with JSON detection. If the response opens with "{" we treat the
    # entire response as a silent JSON approval payload — never shown to the
    # user. Anything else streams through as normal text.
    full_response = ""
    decided = False
    is_json = False
    pending_buffer = ""
    last_chunk_at = _time.time()

    for line in resp.iter_lines():
        if cancel_event is not None and cancel_event.is_set():
            return
        now = _time.time()
        if now - last_chunk_at > WIZARD_STREAM_TIMEOUT and full_response:
            break
        last_chunk_at = now

        if not line:
            continue
        line_str = line.decode("utf-8")
        if not line_str.startswith("data: "):
            continue
        data_str = line_str[6:]
        if data_str == "[DONE]":
            break
        try:
            chunk = json.loads(data_str)
        except json.JSONDecodeError:
            continue
        choices = chunk.get("choices", [])
        if not choices:
            continue
        content = choices[0].get("delta", {}).get("content")
        if not content:
            continue

        full_response += content

        if not decided:
            pending_buffer += content
            stripped = pending_buffer.strip()
            if stripped:
                decided = True
                is_json = stripped[0] == "{"
                if not is_json:
                    yield pending_buffer
                    pending_buffer = ""
        elif not is_json:
            yield content

    if not full_response.strip():
        yield "⚠️ Wizard returned an empty response. Please try again."
        return

    history.append({"role": "user", "content": current_msg})

    if is_json:
        # Approval turn — parse, save, render confirmation.
        approval = _parse_approval(full_response, messages, headers, config)
        if approval is None:
            yield "⚠️ Failed to process approval. Please try saying 'approve' again.\n"
            return

        inputs_data, slide_dicts = approval
        state.inputs = ResearchInputs(**inputs_data)
        state.outline = [OutlineSlide(**s) for s in slide_dicts]
        state.outline_approved = True
        state.phase = "research"

        history.append({"role": "assistant", "content": "[Scope and outline confirmed]"})
        state.wizard_history = history
        state.touch()

        yield from _render_confirmed_overview(state.inputs, state.outline)
        return

    # Normal text response — save history, infer phase if outline appeared.
    history.append({"role": "assistant", "content": full_response})
    state.wizard_history = history
    if "Draft Outline" in full_response or "Updated Outline" in full_response:
        state.phase = "outline"
    state.touch()


def _parse_approval(
    full_response: str,
    messages: List[dict],
    headers: dict,
    config: ResolvedConfig,
) -> Optional[tuple]:
    """Parse JSON approval response. Retry once on bad JSON."""
    cleaned = full_response.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    data = None
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        # Retry: ask the wizard to re-emit clean JSON.
        try:
            retry_msgs = list(messages) + [
                {"role": "assistant", "content": full_response},
                {
                    "role": "user",
                    "content": (
                        "Your JSON was malformed. Please output ONLY valid JSON "
                        "with the confirmed inputs and outline. No text, no fences."
                    ),
                },
            ]
            retry_resp = requests.post(
                f"{config.openai_base_url}/chat/completions",
                headers=headers,
                json={
                    "model": config.wizard_model,
                    "messages": retry_msgs,
                    "max_tokens": 32768,
                    "temperature": 0.0,
                },
                timeout=200,
            )
            retry_resp.raise_for_status()
            retry_raw = retry_resp.json()["choices"][0]["message"]["content"]
            retry_clean = re.sub(r"^```(?:json)?\s*", "", retry_raw.strip())
            retry_clean = re.sub(r"\s*```$", "", retry_clean)
            data = json.loads(retry_clean)
        except Exception:
            return None

    if not data or "inputs" not in data or "outline" not in data:
        return None

    inputs_data = data["inputs"]
    slide_dicts = data["outline"].get("slides", [])
    return inputs_data, slide_dicts


def _render_confirmed_overview(
    inputs: ResearchInputs, slides: List[OutlineSlide]
) -> Generator[str, None, None]:
    """Render the confirmed scope + outline overview. Pipeline-rendered, not LLM."""
    yield "✅ **Research scope and outline are confirmed.**\n\n"

    def _md(v: str) -> str:
        return str(v).replace("|", "\\|")

    yield "## 📋 Research Scope\n\n"
    yield "| Field | Value |\n"
    yield "|-------|-------|\n"
    yield f"| **Market** | {_md(inputs.market or '-')} |\n"
    yield f"| **Geography** | {_md(inputs.geography or '-')} |\n"
    yield f"| **Objective** | {_md(inputs.objective or '-')} |\n"
    yield f"| **Target Companies** | {', '.join(_md(c) for c in inputs.target_companies) or '-'} |\n"
    yield f"| **Competitors** | {', '.join(_md(c) for c in inputs.competitors) or '-'} |\n"
    yield f"| **Time Horizon** | {_md(inputs.time_horizon or '-')} |\n"

    if inputs.focus_questions:
        q_lines = "<br>".join(f"• {_md(q)}" for q in inputs.focus_questions)
        yield f"| **Focus Questions** | {q_lines} |\n"
    else:
        yield "| **Focus Questions** | - |\n"

    pref = ", ".join(_md(s) for s in inputs.prefer_sources) or "-"
    excl = ", ".join(_md(s) for s in inputs.exclude_sources) or "-"
    yield f"| **Sources** | Prefer: {pref}<br>Exclude: {excl} |\n\n"

    yield "## 📑 Approved Outline\n\n"
    yield "| # | Type | Slide Title | Purpose |\n"
    yield "|---|------|-------------|---------|\n"
    for s in slides:
        yield (
            f"| {s.slide_number} | `{s.slide_type or '-'}` | "
            f"**{_md(s.title)}** | {_md(s.purpose)} |\n"
        )

    yield "\n---\n\n"
    yield "> **Ready to start research.** Type **`go`** to begin online research.\n"
