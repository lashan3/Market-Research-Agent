"""OpenAI-format tool schemas for the brain (research phase).

The brain has three tools: get_state, search_web, show_coverage_dashboard,
plus set_phase. Notebook updates and finding ingestion are orchestrator code.
"""


TOOLS = [
    # ────────────────────────────────────────────────────────────────
    # State
    # ────────────────────────────────────────────────────────────────
    {
        "type": "function",
        "function": {
            "name": "get_state",
            "description": (
                "Read the current session state. Returns phase, confirmed inputs, "
                "approved outline, research progress (coverage, gaps, web searches). "
                "ALWAYS call this at the start of every turn — you have no reliable "
                "memory across turns."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },

    # ────────────────────────────────────────────────────────────────
    # Research
    # ────────────────────────────────────────────────────────────────
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": (
                "Web search via Perplexity + Haiku finding extraction. Brain "
                "constructs the query from outline + gaps. On gap-filling runs "
                "pass target_dimensions so the extractor focuses on the specific "
                "dimensions still below the coverage threshold."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query — specific, multi-part, scoped to market + geography.",
                    },
                    "target_slides": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "Slide numbers this search targets (1-based).",
                    },
                    "target_dimensions": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Optional. Dimension labels this search should close "
                            "(e.g. ['DACH market size 2024', 'key players']). Paired "
                            "with target_slides for maximal precision."
                        ),
                    },
                },
                "required": ["query", "target_slides"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "show_coverage_dashboard",
            "description": (
                "Render coverage dashboard (streams directly to user). Returns "
                "dashboard_streamed_to_user=true plus a per_slide_summary string. "
                "Do NOT re-render the table yourself — just add brief commentary."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },

    # ────────────────────────────────────────────────────────────────
    # Phase transition
    # ────────────────────────────────────────────────────────────────
    {
        "type": "function",
        "function": {
            "name": "set_phase",
            "description": (
                "Transition to next phase (gated). research → content requires "
                "outline.approved."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "phase": {
                        "type": "string",
                        "enum": ["input", "outline", "research", "content"],
                        "description": "Target phase.",
                    },
                },
                "required": ["phase"],
            },
        },
    },
]
