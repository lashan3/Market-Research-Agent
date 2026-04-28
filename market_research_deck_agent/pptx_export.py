"""PPTX export — render a Deck object as a 16:9 widescreen .pptx file.

Uses python-pptx with a clean professional default theme:
  - Inter (or system sans-serif fallback) for headings + body
  - Navy primary (#0f172a), accent blue (#3b82f6), soft gray text (#475569)
  - Title slide → content slides → sources slide

No external template required — everything is constructed programmatically.
"""

from __future__ import annotations

import re
from typing import List, Tuple

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.util import Emu, Inches, Pt

from market_research_deck_agent.state import Citation, Deck, Slide


# 16:9 widescreen canvas
SLIDE_WIDTH = Inches(13.333)
SLIDE_HEIGHT = Inches(7.5)

# Theme palette
NAVY = RGBColor(0x0F, 0x17, 0x2A)
ACCENT = RGBColor(0x3B, 0x82, 0xF6)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
TEXT = RGBColor(0x1F, 0x29, 0x37)
MUTED = RGBColor(0x64, 0x74, 0x8B)
SOFT = RGBColor(0xF1, 0xF5, 0xF9)
BORDER = RGBColor(0xE2, 0xE8, 0xF0)

FONT_FAMILY = "Inter"

# Layout regions (left margin / right margin / top / bottom)
LEFT = Inches(0.6)
RIGHT_EDGE = Inches(12.733)
CONTENT_TOP = Inches(1.6)
CONTENT_BOTTOM = Inches(6.7)
FOOTER_Y = Inches(7.05)


def build_pptx(deck: Deck, path: str) -> str:
    """Render `deck` to a .pptx file at `path`. Returns the path."""
    prs = Presentation()
    prs.slide_width = SLIDE_WIDTH
    prs.slide_height = SLIDE_HEIGHT

    blank_layout = prs.slide_layouts[6]  # Blank

    # 1. Title slide
    _add_title_slide(prs, blank_layout, deck)

    # 2. Content slides (in slide_number order)
    sorted_slides = sorted(deck.slides, key=lambda s: s.slide_number)
    for slide_data in sorted_slides:
        _add_content_slide(prs, blank_layout, slide_data, deck)

    # 3. Sources slide
    if deck.citations:
        _add_sources_slide(prs, blank_layout, deck.citations)

    prs.save(path)
    return path


# =============================================================================
# Title slide
# =============================================================================


def _add_title_slide(prs: Presentation, layout, deck: Deck) -> None:
    slide = prs.slides.add_slide(layout)
    _set_background(slide, NAVY)

    # Big accent bar on the left
    bar = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(0.18), SLIDE_HEIGHT
    )
    bar.fill.solid()
    bar.fill.fore_color.rgb = ACCENT
    bar.line.fill.background()

    market = deck.inputs.market or "Untitled Research"
    geography = deck.inputs.geography or ""
    objective = deck.inputs.objective or ""

    title_text = market
    subtitle_parts = []
    if geography:
        subtitle_parts.append(geography)
    if objective:
        subtitle_parts.append(_humanize(objective))
    subtitle_text = " · ".join(subtitle_parts) if subtitle_parts else ""

    # Title
    tb = slide.shapes.add_textbox(Inches(0.9), Inches(2.6), Inches(11.5), Inches(1.4))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.LEFT
    run = p.add_run()
    run.text = title_text
    run.font.name = FONT_FAMILY
    run.font.size = Pt(44)
    run.font.bold = True
    run.font.color.rgb = WHITE

    # Subtitle
    if subtitle_text:
        tb2 = slide.shapes.add_textbox(Inches(0.9), Inches(4.0), Inches(11.5), Inches(0.6))
        tf2 = tb2.text_frame
        p2 = tf2.paragraphs[0]
        p2.alignment = PP_ALIGN.LEFT
        run2 = p2.add_run()
        run2.text = subtitle_text
        run2.font.name = FONT_FAMILY
        run2.font.size = Pt(20)
        run2.font.color.rgb = RGBColor(0x94, 0xA3, 0xB8)

    # Mode tag bottom-right
    if deck.audience:
        tb3 = slide.shapes.add_textbox(
            Inches(10.5), FOOTER_Y, Inches(2.0), Inches(0.4)
        )
        tf3 = tb3.text_frame
        p3 = tf3.paragraphs[0]
        p3.alignment = PP_ALIGN.RIGHT
        run3 = p3.add_run()
        run3.text = f"{deck.audience.upper()} VIEW"
        run3.font.name = FONT_FAMILY
        run3.font.size = Pt(10)
        run3.font.color.rgb = RGBColor(0x94, 0xA3, 0xB8)


# =============================================================================
# Content slide
# =============================================================================


def _add_content_slide(prs: Presentation, layout, slide_data: Slide, deck: Deck) -> None:
    slide = prs.slides.add_slide(layout)
    _set_background(slide, WHITE)

    # Top accent strip
    strip = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), SLIDE_WIDTH, Inches(0.12)
    )
    strip.fill.solid()
    strip.fill.fore_color.rgb = ACCENT
    strip.line.fill.background()

    # Slide number
    tb_num = slide.shapes.add_textbox(LEFT, Inches(0.3), Inches(2.0), Inches(0.4))
    tf_num = tb_num.text_frame
    p_num = tf_num.paragraphs[0]
    run_num = p_num.add_run()
    run_num.text = f"SLIDE {slide_data.slide_number:02d}"
    run_num.font.name = FONT_FAMILY
    run_num.font.size = Pt(11)
    run_num.font.bold = True
    run_num.font.color.rgb = ACCENT

    # Title
    title_top = Inches(0.7)
    tb_title = slide.shapes.add_textbox(
        LEFT, title_top, RIGHT_EDGE - LEFT, Inches(0.7)
    )
    tf_title = tb_title.text_frame
    tf_title.word_wrap = True
    p_title = tf_title.paragraphs[0]
    run_title = p_title.add_run()
    run_title.text = slide_data.title
    run_title.font.name = FONT_FAMILY
    run_title.font.size = Pt(26)
    run_title.font.bold = True
    run_title.font.color.rgb = NAVY

    # Key message
    if slide_data.key_message:
        tb_msg = slide.shapes.add_textbox(
            LEFT, Inches(1.5), RIGHT_EDGE - LEFT, Inches(0.5)
        )
        tf_msg = tb_msg.text_frame
        tf_msg.word_wrap = True
        p_msg = tf_msg.paragraphs[0]
        run_msg = p_msg.add_run()
        run_msg.text = slide_data.key_message
        run_msg.font.name = FONT_FAMILY
        run_msg.font.size = Pt(14)
        run_msg.font.italic = True
        run_msg.font.color.rgb = MUTED

    # Body content as bullets
    body_top = Inches(2.2)
    body_height = CONTENT_BOTTOM - body_top
    tb_body = slide.shapes.add_textbox(
        LEFT, body_top, RIGHT_EDGE - LEFT, body_height
    )
    tf_body = tb_body.text_frame
    tf_body.word_wrap = True
    tf_body.vertical_anchor = MSO_ANCHOR.TOP

    bullets = _content_to_bullets(slide_data.content_md)

    if not bullets:
        bullets = [("(No content — slide draft not finalised.)", 0, [])]

    is_executive = deck.audience == "executive"
    body_size = Pt(18) if is_executive else Pt(14)
    bullet_spacing = Pt(10) if is_executive else Pt(6)

    first = True
    for text, indent, citations in bullets:
        if first:
            p = tf_body.paragraphs[0]
            first = False
        else:
            p = tf_body.add_paragraph()
        p.alignment = PP_ALIGN.LEFT
        p.level = min(indent, 4)
        p.space_after = bullet_spacing

        # Bullet glyph
        run_b = p.add_run()
        run_b.text = "▸  " if indent == 0 else "·  "
        run_b.font.name = FONT_FAMILY
        run_b.font.size = body_size
        run_b.font.color.rgb = ACCENT
        run_b.font.bold = True

        # Bullet text
        run_t = p.add_run()
        run_t.text = text
        run_t.font.name = FONT_FAMILY
        run_t.font.size = body_size
        run_t.font.color.rgb = TEXT

        if citations:
            run_c = p.add_run()
            run_c.text = " " + "".join(f"[{c}]" for c in citations)
            run_c.font.name = FONT_FAMILY
            run_c.font.size = Pt(body_size.pt - 4)
            run_c.font.color.rgb = ACCENT
            run_c.font.bold = True

    # Visual placeholder (right column) — only if visual_md is non-trivial
    if slide_data.visual_md and len(slide_data.visual_md) > 30:
        _add_visual_placeholder(slide, slide_data.visual_md)

    # Footer with sources reference
    if slide_data.sources:
        src_text = "Sources: " + ", ".join(f"[{n}]" for n in slide_data.sources)
        tb_src = slide.shapes.add_textbox(LEFT, FOOTER_Y, Inches(8.0), Inches(0.3))
        tf_src = tb_src.text_frame
        p_src = tf_src.paragraphs[0]
        run_src = p_src.add_run()
        run_src.text = src_text
        run_src.font.name = FONT_FAMILY
        run_src.font.size = Pt(9)
        run_src.font.color.rgb = MUTED

    # Slide number footer right
    tb_pn = slide.shapes.add_textbox(
        Inches(11.8), FOOTER_Y, Inches(1.0), Inches(0.3)
    )
    tf_pn = tb_pn.text_frame
    p_pn = tf_pn.paragraphs[0]
    p_pn.alignment = PP_ALIGN.RIGHT
    run_pn = p_pn.add_run()
    run_pn.text = str(slide_data.slide_number)
    run_pn.font.name = FONT_FAMILY
    run_pn.font.size = Pt(10)
    run_pn.font.color.rgb = MUTED


def _add_visual_placeholder(slide, visual_md: str) -> None:
    """Add a soft-boxed visual placeholder on the right side of the slide."""
    box_left = Inches(8.5)
    box_top = Inches(2.2)
    box_w = Inches(4.2)
    box_h = Inches(4.2)

    box = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, box_left, box_top, box_w, box_h
    )
    box.fill.solid()
    box.fill.fore_color.rgb = SOFT
    box.line.color.rgb = BORDER
    box.line.width = Pt(1)

    tb = slide.shapes.add_textbox(
        box_left + Inches(0.3), box_top + Inches(0.3),
        box_w - Inches(0.6), box_h - Inches(0.6),
    )
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    run = p.add_run()
    run.text = "📊 Visual"
    run.font.name = FONT_FAMILY
    run.font.size = Pt(11)
    run.font.bold = True
    run.font.color.rgb = ACCENT

    p2 = tf.add_paragraph()
    p2.space_before = Pt(8)
    visual_text = _truncate(visual_md.strip(), 600)
    run2 = p2.add_run()
    run2.text = visual_text
    run2.font.name = FONT_FAMILY
    run2.font.size = Pt(10)
    run2.font.color.rgb = TEXT


# =============================================================================
# Sources slide
# =============================================================================


def _add_sources_slide(prs: Presentation, layout, citations: List[Citation]) -> None:
    slide = prs.slides.add_slide(layout)
    _set_background(slide, WHITE)

    # Header band
    band = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), SLIDE_WIDTH, Inches(1.2)
    )
    band.fill.solid()
    band.fill.fore_color.rgb = NAVY
    band.line.fill.background()

    tb_t = slide.shapes.add_textbox(LEFT, Inches(0.4), RIGHT_EDGE - LEFT, Inches(0.6))
    tf_t = tb_t.text_frame
    p_t = tf_t.paragraphs[0]
    run_t = p_t.add_run()
    run_t.text = "Sources & References"
    run_t.font.name = FONT_FAMILY
    run_t.font.size = Pt(28)
    run_t.font.bold = True
    run_t.font.color.rgb = WHITE

    # Citations list
    body_top = Inches(1.6)
    body_height = CONTENT_BOTTOM - body_top
    tb_b = slide.shapes.add_textbox(
        LEFT, body_top, RIGHT_EDGE - LEFT, body_height
    )
    tf_b = tb_b.text_frame
    tf_b.word_wrap = True
    tf_b.vertical_anchor = MSO_ANCHOR.TOP

    first = True
    for c in sorted(citations, key=lambda c: c.num):
        if first:
            p = tf_b.paragraphs[0]
            first = False
        else:
            p = tf_b.add_paragraph()
        p.space_after = Pt(6)

        run_n = p.add_run()
        run_n.text = f"[{c.num}]  "
        run_n.font.name = FONT_FAMILY
        run_n.font.size = Pt(11)
        run_n.font.bold = True
        run_n.font.color.rgb = ACCENT

        run_text = p.add_run()
        title = c.title or c.url
        run_text.text = title
        run_text.font.name = FONT_FAMILY
        run_text.font.size = Pt(11)
        run_text.font.color.rgb = TEXT

        if c.url and c.url != title:
            run_url = p.add_run()
            run_url.text = f"  ·  {c.url}"
            run_url.font.name = FONT_FAMILY
            run_url.font.size = Pt(10)
            run_url.font.color.rgb = MUTED


# =============================================================================
# Helpers
# =============================================================================


def _set_background(slide, color: RGBColor) -> None:
    bg = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), SLIDE_WIDTH, SLIDE_HEIGHT
    )
    bg.fill.solid()
    bg.fill.fore_color.rgb = color
    bg.line.fill.background()
    # Send to back
    spTree = bg._element.getparent()
    spTree.remove(bg._element)
    spTree.insert(2, bg._element)


_BULLET_RE = re.compile(r"^(\s*)[-*•▸·]\s*(.+?)\s*$")
_CITATION_RE = re.compile(r"\[(\d+)\]")


def _content_to_bullets(md: str) -> List[Tuple[str, int, List[int]]]:
    """Parse markdown bullets into (text, indent_level, [citation_nums])."""
    bullets: List[Tuple[str, int, List[int]]] = []
    if not md:
        return bullets
    for line in md.splitlines():
        if not line.strip():
            continue
        m = _BULLET_RE.match(line)
        if m:
            leading_ws = m.group(1)
            text = m.group(2).strip()
            indent = min(len(leading_ws) // 2, 4)
        else:
            # Treat non-bullet lines as top-level paragraphs.
            text = line.strip()
            indent = 0

        # Remove markdown bold/italic markers for cleaner PPTX text.
        text = re.sub(r"\*\*([^\*]+)\*\*", r"\1", text)
        text = re.sub(r"\*([^\*]+)\*", r"\1", text)

        # Pull out citation numbers and strip them from the visible text.
        citations = sorted({int(n) for n in _CITATION_RE.findall(text)})
        clean = _CITATION_RE.sub("", text)
        clean = re.sub(r"\s+", " ", clean).strip()

        if not clean:
            continue
        bullets.append((clean, indent, citations))

    return bullets


def _truncate(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    return text[: n - 1].rstrip() + "…"


def _humanize(s: str) -> str:
    return s.replace("_", " ").replace("&", " & ").title()
