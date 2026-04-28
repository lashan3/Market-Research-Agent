"""Command-line entry point.

Two modes:
    market-deck serve                      # run the web UI
    market-deck create --market ... --output deck.pptx
                                          # end-to-end one-shot mode
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from market_research_deck_agent import SlideDeckAgent
from market_research_deck_agent.config import AUDIENCE_MODES, Config
from market_research_deck_agent.state import ResearchInputs


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="market-deck",
        description="Multi-agent slide deck generator with cited research.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # ── serve ───────────────────────────────────────────────────────
    serve_p = sub.add_parser("serve", help="Run the web UI server.")
    serve_p.add_argument("--host", default=os.getenv("HOST", "0.0.0.0"))
    serve_p.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))

    # ── create (end-to-end) ─────────────────────────────────────────
    create_p = sub.add_parser(
        "create", help="Skip the wizard and generate a deck end-to-end."
    )
    create_p.add_argument("--market", required=True, help="Market / industry to research.")
    create_p.add_argument("--geography", required=True, help="Geographic scope.")
    create_p.add_argument(
        "--objective",
        required=True,
        help="One of: growth_strategy, market_entry, m&a, product_strategy, "
        "competitive_intelligence, regulatory_landscape, general.",
    )
    create_p.add_argument("--target-companies", default="", help="Comma-separated.")
    create_p.add_argument("--competitors", default="", help="Comma-separated.")
    create_p.add_argument("--focus-questions", default="", help="Semicolon-separated.")
    create_p.add_argument("--time-horizon", default="")
    create_p.add_argument(
        "--audience",
        choices=AUDIENCE_MODES,
        default="detailed",
        help="Slide density: 'executive' (4-7 short bullets per slide) or "
        "'detailed' (full data + tables).",
    )
    create_p.add_argument(
        "--output", "-o",
        default="deck.pptx",
        help="Output file path (default: deck.pptx).",
    )
    create_p.add_argument(
        "--brain-model", help="Override BRAIN_MODEL for this run.",
    )
    create_p.add_argument(
        "--wizard-model", help="Override WIZARD_MODEL for this run.",
    )

    args = parser.parse_args()

    if args.command == "serve":
        _serve(args.host, args.port)
        return

    if args.command == "create":
        _create(args)
        return


def _serve(host: str, port: int) -> None:
    try:
        import uvicorn

        from market_research_deck_agent.server.app import app
    except ImportError as e:
        sys.stderr.write(f"Server dependencies missing: {e}\n")
        sys.stderr.write("Re-run `pip install -e .` from the repo root.\n")
        sys.exit(1)

    sys.stdout.write(f"Starting Market Research Deck Agent on http://{host}:{port}\n")
    uvicorn.run(app, host=host, port=port, log_level="info")


def _create(args) -> None:
    # Build inputs
    inputs = ResearchInputs(
        market=args.market,
        geography=args.geography,
        objective=args.objective,
        target_companies=_split(args.target_companies, ","),
        competitors=_split(args.competitors, ","),
        focus_questions=_split(args.focus_questions, ";"),
        time_horizon=args.time_horizon or "",
    )

    # Build config (only override what's explicitly passed)
    config = Config(
        brain_model=args.brain_model or None,
        wizard_model=args.wizard_model or None,
    )
    agent = SlideDeckAgent(config=config)

    def _on_progress(phase: str, chunk: str) -> None:
        sys.stdout.write(chunk)
        sys.stdout.flush()

    sys.stdout.write(f"Generating deck for: {inputs.market} ({inputs.geography})\n")
    sys.stdout.write("This will take a few minutes…\n\n")

    try:
        deck = agent.create_deck(
            inputs=inputs, audience=args.audience, on_progress=_on_progress
        )
    except KeyboardInterrupt:
        sys.stdout.write("\n[interrupted]\n")
        sys.exit(130)
    except Exception as e:
        sys.stderr.write(f"\n\nFailed to generate deck: {e}\n")
        sys.exit(1)

    out_path = Path(args.output).expanduser().resolve()
    deck.save_pptx(str(out_path))

    sys.stdout.write(
        f"\n\n✓ {len(deck.slides)} slides authored. "
        f"Saved to {out_path}\n"
    )


def _split(s: str, sep: str) -> list[str]:
    return [p.strip() for p in s.split(sep) if p.strip()] if s else []


if __name__ == "__main__":
    main()
