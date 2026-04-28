"""SlideDeckAgent — top-level orchestrator.

Manages the four-phase flow:
  - input / outline → wizard.run_wizard_turn (Gemini)
  - research        → brain ReAct loop (Sonnet) dispatching to research.py
  - content         → content.run_content_turn (Sonnet)

Public API surface:
  - start_session()                                → SessionState
  - handle_message(session_id, message)            → Generator[str, None, None]
  - get_session(session_id)                        → SessionState | None
  - compile_deck(session_id)                       → Deck
  - create_deck(inputs, audience)                  → Deck   (all-in-one mode)
"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Generator, List, Optional, Union

from market_research_deck_agent.config import (
    BRAIN_MAX_TOKENS,
    BRAIN_TEMPERATURE,
    BRAIN_TIMEOUT,
    Config,
    ResolvedConfig,
)
from market_research_deck_agent import content as content_phase
from market_research_deck_agent import research as research_phase
from market_research_deck_agent import wizard as wizard_phase
from market_research_deck_agent.llm import stream_llm_with_tools
from market_research_deck_agent.prompts import build_brain_system_prompt
from market_research_deck_agent.state import (
    Citation,
    Deck,
    Finding,
    ResearchInputs,
    SessionState,
    SessionStore,
    Slide,
    WebSearchRecord,
    save_findings,
)
from market_research_deck_agent.tool_schemas import TOOLS as BRAIN_TOOLS


def _is_cancelled(cancel_event: Optional[threading.Event]) -> bool:
    return cancel_event is not None and cancel_event.is_set()


class SlideDeckAgent:
    """Multi-agent slide deck generator."""

    def __init__(
        self,
        config: Optional[Union[Config, ResolvedConfig]] = None,
        store: Optional[SessionStore] = None,
    ) -> None:
        if config is None:
            config = Config()
        if isinstance(config, Config):
            config = config.resolved()
        self.config: ResolvedConfig = config
        self.store = store or SessionStore()

    # ────────────────────────────────────────────────────────────────
    # Public API
    # ────────────────────────────────────────────────────────────────

    def start_session(self) -> SessionState:
        """Create a fresh session in the input phase."""
        return self.store.create()

    def get_session(self, session_id: str) -> Optional[SessionState]:
        return self.store.get(session_id)

    def handle_message(
        self,
        session_id: str,
        message: str,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> Generator[str, None, None]:
        """Route a user message to the right phase. Yields markdown chunks.

        `cancel_event` is checked at phase / ReAct iteration boundaries so the
        agent (and its in-flight LLM calls) wind down cleanly when the client
        clicks Stop.
        """
        state = self.store.get(session_id)
        if state is None:
            yield "⚠️ Session not found. Please start a new session.\n"
            return

        msg = (message or "").strip()
        if not msg:
            return

        try:
            if state.phase in ("input", "outline"):
                yield from wizard_phase.run_wizard_turn(
                    state, msg, self.config, cancel_event=cancel_event
                )
            elif state.phase == "research":
                yield from self._run_research_turn(state, msg, cancel_event=cancel_event)
                # If the brain just transitioned to content, kick off the content
                # phase immediately — no extra user message needed.
                if state.phase == "content" and not _is_cancelled(cancel_event):
                    yield "\n\n---\n\n"
                    yield from content_phase.run_content_turn(
                        state, "Begin.", self.config, cancel_event=cancel_event
                    )
            elif state.phase == "content":
                yield from content_phase.run_content_turn(
                    state, msg, self.config, cancel_event=cancel_event
                )
            elif state.phase == "done":
                yield "_The deck is finalised. Start a new session for a new deck._\n"
            else:
                yield f"⚠️ Unknown phase: {state.phase}\n"
        except Exception as e:
            yield f"\n\n⚠️ Pipeline error: {e}\n"

    def compile_deck(self, session_id: str) -> Deck:
        """Compose a Deck object from the session's authored slides."""
        state = self.store.get(session_id)
        if state is None:
            raise ValueError(f"Session not found: {session_id}")

        # Re-number citations to a clean 1..N sequence based on what's used.
        used_src_nums = sorted({n for s in state.authored_slides for n in s.sources})
        remap = {old: new for new, old in enumerate(used_src_nums, start=1)}

        # Re-sort the citations_master into the new order.
        # `state.citations_master` uses SRC-1, SRC-2... but the slides have
        # already-remapped numeric refs (from build_content_context).
        citations: List[Citation] = []
        for c in state.citations_master:
            try:
                old_num = int(c.id.split("-")[1])
            except (IndexError, ValueError):
                continue
            new_num = remap.get(old_num)
            if new_num is None:
                continue
            citations.append(
                Citation(num=new_num, title=c.title, url=c.url, domain=c.domain)
            )
        citations.sort(key=lambda c: c.num)

        # Slide.sources currently contains the LATEST mapped numbers (the ones
        # the content agent saw). They should already be in the 1..N range.
        slides = sorted(
            (Slide(**s.model_dump()) for s in state.authored_slides),
            key=lambda s: s.slide_number,
        )

        audience = state.audience or "detailed"
        return Deck(
            inputs=state.inputs,
            audience=audience,
            slides=slides,
            citations=citations,
        )

    def create_deck(
        self,
        inputs: ResearchInputs,
        audience: str = "detailed",
        on_progress: Optional[callable] = None,
    ) -> Deck:
        """End-to-end mode: skip the wizard, run research + content programmatically.

        Suitable for the CLI's `create` command. Builds a synthetic outline
        from the inputs by issuing a single brain call to draft it, then runs
        one research round and authors all slides in one pass.
        """
        state = self.store.create()
        state.inputs = inputs
        state.phase = "outline"

        # Generate outline via the wizard prompt with synthetic conversation.
        # We construct a "user has confirmed scope" turn and let the wizard
        # produce the JSON approval.
        scope_msg = (
            f"Market: {inputs.market}\n"
            f"Geography: {inputs.geography}\n"
            f"Objective: {inputs.objective}\n"
        )
        if inputs.target_companies:
            scope_msg += f"Target companies: {', '.join(inputs.target_companies)}\n"
        if inputs.competitors:
            scope_msg += f"Competitors: {', '.join(inputs.competitors)}\n"
        if inputs.focus_questions:
            scope_msg += f"Focus questions: {'; '.join(inputs.focus_questions)}\n"
        if inputs.time_horizon:
            scope_msg += f"Time horizon: {inputs.time_horizon}\n"
        scope_msg += "\nGo ahead and approve — generate the JSON now."

        state.wizard_history = [
            {"role": "user", "content": "All scope confirmed in next message."},
            {"role": "assistant", "content": "Understood, awaiting scope details."},
        ]

        # Drive the wizard until JSON approval is parsed.
        chunks: List[str] = []
        for chunk in wizard_phase.run_wizard_turn(state, scope_msg, self.config):
            chunks.append(chunk)
            if on_progress:
                on_progress("wizard", chunk)

        if not state.outline_approved:
            raise RuntimeError("Outline could not be auto-approved. " + "".join(chunks)[:500])

        # Run one research round.
        if on_progress:
            on_progress("research", "Running web research…")
        self._do_research_round(state)
        research_phase.evaluate_slides(state, self.config)

        # Lock audience and run content authoring all-in-one.
        state.phase = "content"
        state.audience = audience if audience in ("executive", "detailed") else "detailed"

        prime_msg = state.audience + ". approve all"
        for chunk in content_phase.run_content_turn(state, prime_msg, self.config):
            if on_progress:
                on_progress("content", chunk)

        state.phase = "done"
        return self.compile_deck(state.session_id)

    # ────────────────────────────────────────────────────────────────
    # Research phase — brain ReAct loop
    # ────────────────────────────────────────────────────────────────

    def _run_research_turn(
        self,
        state: SessionState,
        user_msg: str,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> Generator[str, None, None]:
        """One user turn within the research phase. Drives the brain ReAct loop.

        The brain calls get_state / search_web / show_coverage_dashboard /
        set_phase. After every batch of tool calls, deterministic state
        updates run.

        `cancel_event` is checked at the top of each ReAct iteration so the
        loop exits cleanly between brain turns when the client clicks Stop.
        """
        c = self.config

        # Build/extend brain history.
        brain_messages = list(state.brain_history) + [
            {"role": "user", "content": user_msg}
        ]
        turn_start_idx = max(0, len(brain_messages) - 1)
        system_prompt = build_brain_system_prompt()

        think_open = False

        try:
            for iteration in range(c.react_max_iterations):
                if _is_cancelled(cancel_event):
                    if think_open:
                        yield "</think>\n\n"
                    yield "\n_[Cancelled]_\n"
                    return
                stream = stream_llm_with_tools(
                    api_key=c.openai_api_key,
                    base_url=c.openai_base_url,
                    model=c.brain_model,
                    messages=[{"role": "system", "content": system_prompt}] + brain_messages,
                    tools=BRAIN_TOOLS,
                    temperature=BRAIN_TEMPERATURE,
                    max_tokens=BRAIN_MAX_TOKENS,
                    timeout=BRAIN_TIMEOUT,
                )

                current_text = ""
                tool_calls: dict = {}

                for chunk_type, chunk_data in stream:
                    if chunk_type == "text":
                        if think_open and not current_text:
                            yield "</think>\n\n"
                            think_open = False
                        current_text += chunk_data
                        yield chunk_data
                    elif chunk_type == "tool_call":
                        idx = chunk_data.get("index", 0)
                        tc = tool_calls.setdefault(
                            idx,
                            {"id": chunk_data.get("id", ""), "name": "", "arguments": ""},
                        )
                        if chunk_data.get("id"):
                            tc["id"] = chunk_data["id"]
                        fn = chunk_data.get("function", {})
                        if fn.get("name"):
                            tc["name"] = fn["name"]
                        if "arguments" in fn:
                            tc["arguments"] += fn["arguments"]

                if not tool_calls:
                    if think_open:
                        yield "</think>\n\n"
                    if current_text:
                        brain_messages.append({"role": "assistant", "content": current_text})
                    return

                # Record assistant + tool_calls in history.
                assistant_entry = {
                    "role": "assistant",
                    "content": current_text or None,
                    "tool_calls": [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {"name": tc["name"], "arguments": tc["arguments"]},
                        }
                        for tc in tool_calls.values()
                    ],
                }
                brain_messages.append(assistant_entry)

                if not think_open:
                    yield "\n<think>\n"
                    think_open = True

                # Parse args.
                parsed_calls = []
                for tc in tool_calls.values():
                    try:
                        args = json.loads(tc["arguments"]) if tc["arguments"] else {}
                    except json.JSONDecodeError:
                        args = {}
                    parsed_calls.append((tc, args))

                # Yield "about to call" headers for every tool.
                for tc, args in parsed_calls:
                    yield self._format_think_call(tc["name"], args) + "\n\n"

                # Dispatch tools — search_web calls run in parallel; others serial.
                results_map: dict = {}
                search_calls = [(tc, args) for tc, args in parsed_calls if tc["name"] == "search_web"]
                other_calls = [(tc, args) for tc, args in parsed_calls if tc["name"] != "search_web"]

                if len(search_calls) > 1:
                    with ThreadPoolExecutor(max_workers=len(search_calls)) as pool:
                        futures = {
                            tc["id"]: pool.submit(self._dispatch_search, state, args)
                            for tc, args in search_calls
                        }
                    for tc, _ in search_calls:
                        try:
                            results_map[tc["id"]] = futures[tc["id"]].result()
                        except Exception as e:
                            results_map[tc["id"]] = {"error": str(e)}
                else:
                    for tc, args in search_calls:
                        try:
                            results_map[tc["id"]] = self._dispatch_search(state, args)
                        except Exception as e:
                            results_map[tc["id"]] = {"error": str(e)}

                for tc, args in other_calls:
                    try:
                        results_map[tc["id"]] = self._dispatch_other(state, tc["name"], args)
                    except Exception as e:
                        results_map[tc["id"]] = {"error": str(e)}

                # Yield the tool results into the think block + append to brain history.
                for tc, args in parsed_calls:
                    result = results_map[tc["id"]]

                    # If the result contains __stream_to_user__, pop and emit it to the user
                    # outside the think block.
                    user_visible = None
                    if isinstance(result, dict) and "__stream_to_user__" in result:
                        user_visible = result.pop("__stream_to_user__")

                    yield self._format_think_result(tc["name"], args, result) + "\n\n---\n\n"

                    if user_visible:
                        yield "</think>\n\n"
                        yield user_visible
                        yield "\n\n<think>\n"

                    brain_messages.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(result, default=str),
                    })

            # Loop exhausted iterations.
            if think_open:
                yield "</think>\n\n"
            yield "\n\n⚠️ Reached maximum reasoning depth. Try sending a more specific request.\n"
        finally:
            # Persist the turn's brain_messages with truncated tool results.
            self._persist_brain_turn(state, brain_messages, turn_start_idx)

    # ────────────────────────────────────────────────────────────────
    # Tool dispatchers
    # ────────────────────────────────────────────────────────────────

    def _dispatch_search(self, state: SessionState, args: dict) -> dict:
        """Run one search_web call: Perplexity → SRC-X mapping → Haiku extraction → save."""
        query = args.get("query", "")
        target_slides = args.get("target_slides", []) or []
        target_dimensions = args.get("target_dimensions", None)

        if not query or not target_slides:
            return {"error": "Missing query or target_slides"}

        try:
            content, raw_citations = research_phase.search_perplexity(
                query, self.config.perplexity_api_key
            )
        except Exception as e:
            return {"error": f"Perplexity search failed: {e}"}

        # Replace [1], [2] in content with [SRC-X] and register citations.
        content_with_src = research_phase.replace_citation_markers(
            state, content, raw_citations
        )

        # Haiku extraction.
        try:
            findings = research_phase.extract_findings(
                state=state,
                config=self.config,
                content=content_with_src,
                target_slides=[int(n) for n in target_slides],
                target_dimensions=target_dimensions,
            )
        except Exception as e:
            return {"error": f"Extraction failed: {e}"}

        added, merged, skipped = save_findings(state, findings)
        state.web_searches.append(
            WebSearchRecord(
                query=query,
                target_slides=[int(n) for n in target_slides],
                findings_count=added,
            )
        )
        state.touch()

        # Group counts by slide for the brain to see.
        by_slide: dict = {}
        for f in findings:
            for s in f.slides:
                by_slide[str(s)] = by_slide.get(str(s), 0) + 1

        return {
            "success": True,
            "findings_extracted": added,
            "findings_merged": merged,
            "perplexity_citations": len(raw_citations),
            "by_slide": by_slide,
        }

    def _dispatch_other(self, state: SessionState, name: str, args: dict) -> dict:
        if name == "get_state":
            return self._tool_get_state(state)
        if name == "show_coverage_dashboard":
            return self._tool_show_dashboard(state)
        if name == "set_phase":
            return self._tool_set_phase(state, args.get("phase", ""))
        return {"error": f"Unknown tool: {name}"}

    def _tool_get_state(self, state: SessionState) -> dict:
        return {
            "phase": state.phase,
            "inputs": state.inputs.model_dump(),
            "outline": [s.model_dump() for s in state.outline],
            "outline_approved": state.outline_approved,
            "research": {
                "web_searches": [w.model_dump() for w in state.web_searches],
                "coverage_per_slide": state.coverage_per_slide,
                "gaps_per_slide": {
                    k: [d.model_dump() for d in v]
                    for k, v in state.gaps_per_slide.items()
                },
                "overall_coverage": state.overall_coverage,
            },
        }

    def _tool_show_dashboard(self, state: SessionState) -> dict:
        # Run the evaluator first to make sure scores reflect current findings.
        research_phase.evaluate_slides(state, self.config)

        dashboard_md = research_phase.render_coverage_dashboard(
            state, self.config.gap_threshold
        )

        per_slide_summary = []
        for slide in state.outline:
            snum = str(slide.slide_number)
            cov = state.coverage_per_slide.get(snum, 0.0)
            ev = state.slide_evaluations.get(snum)
            dims = []
            if ev:
                dims = [d.model_dump() for d in ev.dimensions]
            per_slide_summary.append({
                "slide_number": slide.slide_number,
                "title": slide.title,
                "coverage": cov,
                "dimensions": dims,
            })

        return {
            "dashboard_streamed_to_user": True,
            "overall_coverage": state.overall_coverage,
            "slides_below_threshold": sum(
                1
                for v in state.coverage_per_slide.values()
                if v < self.config.gap_threshold * 10.0
            ),
            "total_slides": len(state.outline),
            "gap_threshold_pct": self.config.gap_threshold * 10.0,
            "per_slide_summary": per_slide_summary,
            "__stream_to_user__": dashboard_md,
        }

    def _tool_set_phase(self, state: SessionState, phase: str) -> dict:
        valid = {
            "input": ["outline"],
            "outline": ["research"],
            "research": ["content"],
            "content": [],
        }
        current = state.phase
        if phase not in valid.get(current, []):
            return {
                "success": False,
                "reason": (
                    f"Cannot go from '{current}' to '{phase}'. "
                    f"Allowed: {valid.get(current, [])}"
                ),
            }

        if phase == "research" and not state.outline_approved:
            return {"success": False, "reason": "Outline not approved"}

        state.phase = phase  # type: ignore
        state.touch()
        return {"success": True, "phase": phase}

    # ────────────────────────────────────────────────────────────────
    # All-in-one helper for create_deck()
    # ────────────────────────────────────────────────────────────────

    def _do_research_round(self, state: SessionState) -> None:
        """Run ONE search_web call per slide, in parallel."""
        with ThreadPoolExecutor(max_workers=min(len(state.outline), 5) or 1) as pool:
            futures = []
            for slide in state.outline:
                # Build a query from the slide's outline data.
                question_part = "; ".join(slide.guiding_questions)
                req_part = "; ".join(slide.data_requirements)
                query = (
                    f"{state.inputs.market} in {state.inputs.geography}. "
                    f"{slide.purpose} "
                    f"Specifically: {question_part}. Data needed: {req_part}."
                )
                target_dims = list(slide.guiding_questions) + list(slide.data_requirements)
                futures.append(
                    pool.submit(
                        self._dispatch_search,
                        state,
                        {
                            "query": query,
                            "target_slides": [slide.slide_number],
                            "target_dimensions": target_dims,
                        },
                    )
                )
            for fut in futures:
                try:
                    fut.result()
                except Exception:
                    pass

    # ────────────────────────────────────────────────────────────────
    # Think-block formatters
    # ────────────────────────────────────────────────────────────────

    @staticmethod
    def _format_think_call(tool_name: str, args: dict) -> str:
        if tool_name == "get_state":
            return "🔍 **Reading session state**"
        if tool_name == "search_web":
            slides = args.get("target_slides", [])
            slide_str = ", ".join(f"#{s}" for s in slides)
            query = args.get("query", "")
            return f"🌐 **Web search** → slide{'s' if len(slides) != 1 else ''} {slide_str}\n> {query[:240]}{'…' if len(query) > 240 else ''}"
        if tool_name == "show_coverage_dashboard":
            return "📊 **Evaluating coverage** (scoring slides by dimension)"
        if tool_name == "set_phase":
            return f"🔄 **Transition to {args.get('phase', '?')} phase**"
        return f"⚙ **{tool_name}**"

    @staticmethod
    def _format_think_result(tool_name: str, args: dict, result: dict) -> str:
        if isinstance(result, dict) and result.get("error"):
            return f"❌ **Error:** {result['error']}"

        if tool_name == "get_state":
            phase = result.get("phase", "?")
            return f"✓ Phase: **{phase}**"

        if tool_name == "search_web":
            count = result.get("findings_extracted", 0)
            merged = result.get("findings_merged", 0)
            citations = result.get("perplexity_citations", 0)
            return (
                f"✓ {count} new finding{'s' if count != 1 else ''} from "
                f"{citations} citation{'s' if citations != 1 else ''} "
                f"({merged} dedup-merged)"
            )

        if tool_name == "show_coverage_dashboard":
            return (
                f"✓ Overall: **{result.get('overall_coverage', 0):.0f}%** | "
                f"{result.get('slides_below_threshold', 0)}/"
                f"{result.get('total_slides', 0)} below threshold"
            )

        if tool_name == "set_phase":
            if result.get("success"):
                return f"✓ Now in **{result.get('phase', '?')}** phase"
            return f"❌ {result.get('reason', 'Transition failed')}"

        raw = json.dumps(result, default=str)
        return f"← {raw[:300]}"

    @staticmethod
    def _persist_brain_turn(
        state: SessionState, brain_messages: List[dict], turn_start_idx: int
    ) -> None:
        """Append the turn's messages to state.brain_history with tool-result truncation."""
        from market_research_deck_agent.config import (
            BRAIN_HISTORY_MAX_MESSAGES,
            BRAIN_TOOL_RESULT_MAX_CHARS,
        )

        compact = []
        for m in brain_messages[turn_start_idx:]:
            mm = dict(m)
            if mm.get("role") == "tool":
                content = mm.get("content", "")
                if isinstance(content, str) and len(content) > BRAIN_TOOL_RESULT_MAX_CHARS:
                    mm["content"] = content[:BRAIN_TOOL_RESULT_MAX_CHARS] + "\n…[truncated]"
            compact.append(mm)

        history = state.brain_history + compact

        # Trim to cap at user-message boundaries.
        if len(history) > BRAIN_HISTORY_MAX_MESSAGES:
            target_drop = len(history) - BRAIN_HISTORY_MAX_MESSAGES
            cut_at = None
            for i in range(target_drop, len(history)):
                if history[i].get("role") == "user":
                    cut_at = i
                    break
            history = history[cut_at:] if cut_at is not None else history[-BRAIN_HISTORY_MAX_MESSAGES:]

        state.brain_history = history
        state.touch()
