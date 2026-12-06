"""Render the reviewed owner handoffs as compact, linked WhatsApp-ready PDFs.

Run with the bundled PDF runtime, or install reportlab separately. PDF export
does not import the Witness runtime, private labels, logs or funded credentials.
"""

import argparse
import html
import re
from pathlib import Path
from urllib.parse import quote

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, PageBreak


REPO = "https://github.com/krupahimte/Witness"


def ascii_text(value: str) -> str:
    for old, new in (("\u2014", " - "), ("\u2013", "-"), ("\u2019", "'"),
                     ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2192", " -> ")):
        value = value.replace(old, new)
    return value.encode("ascii", errors="strict").decode("ascii")


def markup(text: str, source: Path, root: Path) -> str:
    links = []
    def link(match):
        label, target = match.groups()
        if not target.startswith("https://"):
            resolved = (source.parent/target).resolve()
            relative = resolved.relative_to(root).as_posix()
            target = REPO+"/blob/person-c/"+quote(relative, safe="/")
        token = f"LINKTOKEN{len(links)}END"
        links.append(f'<link href="{html.escape(target, quote=True)}" color="#126776"><u>{html.escape(label)}</u></link>')
        return token
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link, ascii_text(text))
    text = html.escape(text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`([^`]+)`", r'<font name="Courier" size="8.6">\1</font>', text)
    for index, value in enumerate(links):
        text = text.replace(f"LINKTOKEN{index}END", value)
    return text


def export(root: Path, output: Path, owner: str) -> Path:
    source = root/f"docs/person-c/TO_PERSON_{owner}.md"
    if owner == "A" and (root/"docs/person-c/TO_PERSON_A_FOLLOWUP.md").exists():
        source = root/"docs/person-c/TO_PERSON_A_FOLLOWUP.md"
    target = output/f"Witness-Person-{owner}-Handoff.pdf"
    accent = colors.HexColor("#176474" if owner == "A" else "#59407C")
    body = ParagraphStyle("Body", fontName="Helvetica", fontSize=10, leading=14,
                          textColor=colors.HexColor("#24313C"), spaceAfter=7, splitLongWords=True)
    h1 = ParagraphStyle("Title", parent=body, fontName="Helvetica-Bold", fontSize=21,
                        leading=25, textColor=accent, spaceAfter=13)
    h2 = ParagraphStyle("Section", parent=body, fontName="Helvetica-Bold", fontSize=12,
                        leading=16, textColor=accent, spaceBefore=10, spaceAfter=6,
                        keepWithNext=True)
    code = ParagraphStyle("Command", parent=body, fontName="Courier", fontSize=8,
                          leading=11, backColor=colors.HexColor("#F0F4F6"), borderPadding=7,
                          spaceBefore=3, spaceAfter=10)
    pagebreak_heading = ("Windows child-process cleanup" if owner == "A"
                         else "SIE is implemented as a backend, but CLI does not select it")
    story, paragraph, in_code, commands = [], [], False, []
    def flush():
        if paragraph:
            story.append(Paragraph(markup(" ".join(paragraph), source, root), body))
            paragraph.clear()
    for line in source.read_text(encoding="utf-8").splitlines():
        if line.startswith("```"):
            flush()
            in_code = not in_code
            if not in_code:
                story.append(Paragraph("<br/>".join(html.escape(ascii_text(c)) for c in commands), code))
                commands.clear()
            continue
        if in_code:
            commands.append(line)
            continue
        if not line.strip():
            flush()
        elif line.startswith("# "):
            flush()
            story.append(Paragraph(markup(line[2:], source, root), h1))
        elif line.startswith("## "):
            flush()
            if line[3:] == pagebreak_heading:
                story.append(PageBreak())
            story.append(Paragraph(markup(line[3:], source, root), h2))
        elif line.startswith("- "):
            flush()
            story.append(Paragraph(markup(line[2:], source, root), body, bulletText="-"))
        else:
            paragraph.append(line)
    flush()
    output.mkdir(parents=True, exist_ok=True)
    def page(canvas, doc):
        width, height = A4
        canvas.saveState()
        canvas.setFillColor(accent)
        canvas.rect(0, height-8, width, 8, fill=1, stroke=0)
        canvas.setFont("Helvetica-Bold", 8)
        canvas.drawString(43, height-31, f"WITNESS / PERSON {owner} / TEAM HANDOFF")
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(width-43, height-31, "06 DECEMBER 2026")
        canvas.setStrokeColor(colors.HexColor("#D9E1E6"))
        canvas.line(43, 39, width-43, 39)
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#526370"))
        canvas.drawString(43, 26, "Person C review | Development evidence; limitations stated inside")
        canvas.drawRightString(width-43, 26, f"{doc.page}")
        canvas.restoreState()
    doc = SimpleDocTemplate(str(target), pagesize=A4, rightMargin=43, leftMargin=43,
                            topMargin=52, bottomMargin=53, title=f"Witness - Person {owner} handoff",
                            author="Witness / Person C", pageCompression=1)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, default=Path("output/pdf"))
    args = parser.parse_args()
    for owner in ("A", "B"):
        print(export(args.root.resolve(), args.output.resolve(), owner))
