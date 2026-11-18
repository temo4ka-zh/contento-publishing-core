"""Render a local Markdown specification to a readable PDF; no network calls."""

from __future__ import annotations

import argparse
import hashlib
import re
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    CondPageBreak,
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


def normalize(value: str) -> str:
    return value.translate(str.maketrans({"—": "-", "–": "-", "‑": "-", "−": "-", "\u00a0": " "}))


def inline(value: str) -> str:
    text = escape(normalize(value))
    text = re.sub(r"`([^`]+)`", r'<font name="PlanMono" size="8.2">\1</font>', text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    return re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        r'<link href="\2" color="#156575">\1</link>',
        text,
    )


def render(source: Path, output: Path, fonts: Path) -> None:
    content = source.read_bytes()
    raw = content.decode("utf-8")
    version = re.search(r"^Версия:\s*(\S+)", raw, re.M)
    dated = re.search(r"^Дата:\s*(\S+)", raw, re.M)
    if not version or not dated:
        raise ValueError("Specification must declare version and date")
    version_label, date_label = version.group(1), dated.group(1)
    digest = hashlib.sha256(content).hexdigest()
    for name, filename in [
        ("PlanBody", "DejaVuSans.ttf"),
        ("PlanBold", "DejaVuSans-Bold.ttf"),
        ("PlanMono", "DejaVuSansMono.ttf"),
    ]:
        pdfmetrics.registerFont(TTFont(name, str(fonts / filename)))
    pdfmetrics.registerFontFamily(
        "PlanBody", normal="PlanBody", bold="PlanBold", italic="PlanBody", boldItalic="PlanBold"
    )
    ink = colors.HexColor("#253547")
    styles = {
        "body": ParagraphStyle(
            "body",
            fontName="PlanBody",
            fontSize=9.5,
            leading=13.8,
            textColor=ink,
            spaceAfter=6,
            splitLongWords=True,
        ),
        "bullet": ParagraphStyle(
            "bullet",
            fontName="PlanBody",
            fontSize=9.5,
            leading=13.8,
            textColor=ink,
            spaceAfter=5,
            leftIndent=13,
            firstLineIndent=0,
            bulletIndent=1,
            bulletFontName="PlanBody",
            bulletFontSize=8.7,
            splitLongWords=True,
        ),
        "title": ParagraphStyle(
            "title",
            fontName="PlanBold",
            fontSize=20,
            leading=26,
            textColor=colors.HexColor("#123747"),
            spaceAfter=15,
            keepWithNext=True,
        ),
        "h2": ParagraphStyle(
            "h2",
            fontName="PlanBold",
            fontSize=14,
            leading=19,
            textColor=colors.HexColor("#156575"),
            spaceBefore=13,
            spaceAfter=8,
            keepWithNext=True,
        ),
        "h3": ParagraphStyle(
            "h3",
            fontName="PlanBold",
            fontSize=11.2,
            leading=16,
            textColor=colors.HexColor("#174957"),
            spaceBefore=9,
            spaceAfter=6,
            keepWithNext=True,
        ),
        "label": ParagraphStyle(
            "label",
            fontName="PlanBold",
            fontSize=9.7,
            leading=14,
            spaceBefore=5,
            spaceAfter=4,
            keepWithNext=True,
            textColor=ink,
        ),
        "cell": ParagraphStyle(
            "cell",
            fontName="PlanBody",
            fontSize=8.8,
            leading=12.3,
            textColor=ink,
            splitLongWords=True,
        ),
        "thead": ParagraphStyle(
            "thead",
            fontName="PlanBold",
            fontSize=8.8,
            leading=12.3,
            textColor=colors.white,
            splitLongWords=True,
        ),
    }
    width = A4[0] - 84
    story = []
    lines = raw.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if not line:
            index += 1
            continue
        if line == "---":
            story.extend(
                [
                    Spacer(1, 3),
                    HRFlowable(
                        width="100%", thickness=0.35, color=colors.HexColor("#DDE5E9"), spaceAfter=4
                    ),
                ]
            )
            index += 1
            continue
        if line.startswith("|"):
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                cells = [part.strip() for part in lines[index].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", part) for part in cells):
                    rows.append(cells)
                index += 1
            count = len(rows[0])
            if any(len(row) != count for row in rows):
                raise ValueError(f"Malformed Markdown table near line {index}")
            ratios = {2: [0.25, 0.75], 3: [0.24, 0.40, 0.36], 4: [0.20, 0.20, 0.45, 0.15]}.get(
                count, [1 / count] * count
            )
            data = [
                [Paragraph(inline(cell), styles["thead" if n == 0 else "cell"]) for cell in row]
                for n, row in enumerate(rows)
            ]
            table = Table(
                data, colWidths=[width * ratio for ratio in ratios], repeatRows=1, hAlign="LEFT"
            )
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#174957")),
                        (
                            "ROWBACKGROUNDS",
                            (0, 1),
                            (-1, -1),
                            [colors.HexColor("#F1F5F7"), colors.white],
                        ),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 7),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                        ("TOPPADDING", (0, 0), (-1, -1), 6),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                        ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#174957")),
                        ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#DDE5E9")),
                    ]
                )
            )
            story.extend([Spacer(1, 3), table, Spacer(1, 8)])
            continue
        heading = re.match(r"^(#{1,3}) (.+)", line)
        if heading:
            level = len(heading.group(1))
            if level == 2:
                story.append(CondPageBreak(100))
            para = Paragraph(
                inline(heading.group(2)), styles["title" if level == 1 else f"h{level}"]
            )
            if level <= 2:
                para.bookmark_label = normalize(heading.group(2))
            story.append(para)
            index += 1
            continue
        bullet = re.match(r"^(-|\d+\.) (.+)", line)
        if bullet:
            story.append(
                Paragraph(
                    inline(bullet.group(2)),
                    styles["bullet"],
                    bulletText="•" if bullet.group(1) == "-" else bullet.group(1),
                )
            )
            index += 1
            continue
        block = [line]
        while (
            index + 1 < len(lines)
            and lines[index + 1].strip()
            and not re.match(r"^(#|\||- |\d+\. |---)", lines[index + 1].strip())
        ):
            index += 1
            block.append(lines[index].strip())
        text = " ".join(block)
        label = text.startswith(("Полоса ", "Все полосы ")) or text in {
            "Правила полос:",
            "Легенда параллельности:",
        }
        story.append(Paragraph(inline(text), styles["label" if label else "body"]))
        index += 1

    def decorate(canvas, doc):
        canvas.saveState()
        canvas.setFont("PlanBody", 7.5)
        canvas.setFillColor(colors.HexColor("#637584"))
        canvas.drawString(42, A4[1] - 27, "CONTENTO / PUBLISHING CORE / 100+")
        canvas.drawRightString(A4[0] - 42, A4[1] - 27, f"ТЗ v{version_label} | {date_label}")
        canvas.setStrokeColor(colors.HexColor("#DDE5E9"))
        canvas.line(42, 35, A4[0] - 42, 35)
        canvas.drawString(42, 22, f"Локальная копия | Исходник SHA-256: {digest[:12]}")
        canvas.drawRightString(A4[0] - 42, 22, str(doc.page))
        canvas.restoreState()

    class PlanDocument(SimpleDocTemplate):
        def afterFlowable(self, flowable):
            if hasattr(flowable, "bookmark_label"):
                key = "section_" + str(self.seq.nextf("outline"))
                self.canv.bookmarkPage(key)
                self.canv.addOutlineEntry(flowable.bookmark_label, key, 0, False)

    output.parent.mkdir(parents=True, exist_ok=True)
    document = PlanDocument(
        str(output),
        pagesize=A4,
        leftMargin=42,
        rightMargin=42,
        topMargin=48,
        bottomMargin=48,
        title=f"Contento Publishing Core - ТЗ v{version_label}",
        author="Contento Publishing Core",
        subject=f"Полная локальная копия; дата {date_label}; source SHA-256 {digest}",
    )
    document.build(story, onFirstPage=decorate, onLaterPages=decorate)
    print(output)
    print(f"Source SHA-256: {digest}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--fonts",
        type=Path,
        default=Path(
            "/Users/artemgosha/.cache/codex-runtimes/codex-primary-runtime/dependencies/native/libreoffice-headless/libreoffice/LibreOfficeDev.app/Contents/Resources/fonts/truetype"
        ),
    )
    args = parser.parse_args()
    render(args.source, args.output, args.fonts)


if __name__ == "__main__":
    main()
