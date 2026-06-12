import os
import tempfile
from datetime import datetime

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm, mm
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    Image,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

PAGE_W, PAGE_H = landscape(A4)
MARGIN = 1.0 * cm

BRAND_PRIMARY = colors.HexColor("#1a237e")
BRAND_ACCENT = colors.HexColor("#0d47a1")
BRAND_LIGHT = colors.HexColor("#e8eaf6")
BRAND_DARK = colors.HexColor("#283593")
WHITE = colors.white
GREY_LIGHT = colors.HexColor("#f5f5f5")
GREY_MID = colors.HexColor("#9e9e9e")
TEXT_DARK = colors.HexColor("#212121")

PIE_COLORS = [
    "#0077BB",  # blue
    "#EE7733",  # orange
    "#009988",  # teal
    "#CC3311",  # red
    "#33BBEE",  # cyan
    "#EE3377",  # magenta
    "#BBBBBB",  # grey
    "#AA3377",  # purple
    "#DDCC77",  # sand/yellow
    "#332288",  # indigo
    "#44AA99",  # mint
    "#882255",  # wine
    "#661100",  # brown
    "#999933",  # olive
    "#117733",  # green
]


def generate_report(
    df: pd.DataFrame,
    stats: dict,
    output_path: str,
    logo_path: str | None = None,
) -> str:
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "ReportTitle", parent=styles["Title"],
        fontSize=28, textColor=BRAND_PRIMARY, alignment=TA_CENTER,
        spaceAfter=6 * mm, fontName="Helvetica-Bold",
    )
    subtitle_style = ParagraphStyle(
        "ReportSubtitle", parent=styles["Normal"],
        fontSize=13, textColor=GREY_MID,
        alignment=TA_CENTER, spaceAfter=4 * mm,
    )
    section_style = ParagraphStyle(
        "SectionHead", parent=styles["Heading2"],
        fontSize=16, textColor=BRAND_PRIMARY,
        spaceBefore=8 * mm, spaceAfter=4 * mm,
        fontName="Helvetica-Bold",
    )
    metric_label = ParagraphStyle(
        "MetricLabel", parent=styles["Normal"],
        fontSize=9, textColor=GREY_MID, alignment=TA_CENTER,
    )
    metric_value = ParagraphStyle(
        "MetricValue", parent=styles["Normal"],
        fontSize=18, textColor=BRAND_PRIMARY,
        alignment=TA_CENTER, fontName="Helvetica-Bold",
    )
    body_style = ParagraphStyle(
        "BodyText2", parent=styles["Normal"],
        fontSize=9, textColor=TEXT_DARK, leading=12,
    )

    chart_files = _generate_charts(stats)

    doc = BaseDocTemplate(
        output_path,
        pagesize=landscape(A4),
        leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=MARGIN, bottomMargin=MARGIN,
    )

    frame_cover = Frame(
        MARGIN, MARGIN, PAGE_W - 2 * MARGIN, PAGE_H - 2 * MARGIN,
        id="cover",
    )
    frame_content = Frame(
        MARGIN, MARGIN + 10 * mm,
        PAGE_W - 2 * MARGIN, PAGE_H - 2 * MARGIN - 20 * mm,
        id="content",
    )

    def _cover_bg(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(WHITE)
        canvas.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
        canvas.setFillColor(BRAND_PRIMARY)
        canvas.rect(0, 0, PAGE_W, 4 * mm, fill=1, stroke=0)
        canvas.rect(0, PAGE_H - 4 * mm, PAGE_W, 4 * mm, fill=1, stroke=0)
        canvas.restoreState()

    def _content_header_footer(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(BRAND_PRIMARY)
        canvas.rect(0, PAGE_H - 12 * mm, PAGE_W, 12 * mm, fill=1, stroke=0)

        if logo_path and os.path.isfile(logo_path):
            try:
                canvas.drawImage(
                    logo_path, 8 * mm, PAGE_H - 11 * mm,
                    width=20 * mm, height=9 * mm,
                    preserveAspectRatio=True, mask="auto",
                )
            except Exception:
                pass

        canvas.setFillColor(WHITE)
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(32 * mm, PAGE_H - 9 * mm, "Ticket Report")

        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(
            PAGE_W - 8 * mm, PAGE_H - 9 * mm,
            datetime.now().strftime("%Y-%m-%d %H:%M"),
        )

        canvas.setFillColor(BRAND_ACCENT)
        canvas.rect(0, 0, PAGE_W, 8 * mm, fill=1, stroke=0)
        canvas.setFillColor(WHITE)
        canvas.setFont("Helvetica", 7)
        canvas.drawCentredString(
            PAGE_W / 2, 2.5 * mm,
            f"Page {doc.page}",
        )
        canvas.restoreState()

    cover_template = PageTemplate(
        id="cover", frames=[frame_cover], onPage=_cover_bg,
    )
    content_template = PageTemplate(
        id="content", frames=[frame_content], onPage=_content_header_footer,
    )
    doc.addPageTemplates([cover_template, content_template])

    story = []

    # --- COVER PAGE ---
    story.append(Spacer(1, PAGE_H * 0.2))

    if logo_path and os.path.isfile(logo_path):
        try:
            from reportlab.lib.utils import ImageReader
            img_reader = ImageReader(logo_path)
            iw, ih = img_reader.getSize()
            max_w = 80 * mm
            max_h = 40 * mm
            scale = min(max_w / iw, max_h / ih)
            logo_img = Image(logo_path, width=iw * scale, height=ih * scale)
            story.append(logo_img)
            story.append(Spacer(1, 10 * mm))
        except Exception:
            pass

    story.append(Paragraph("Ticket Analysis Report", title_style))
    story.append(Spacer(1, 4 * mm))

    date_range = _get_date_range(df)
    story.append(Paragraph(date_range, subtitle_style))

    gen_style = ParagraphStyle(
        "Generated", parent=subtitle_style, fontSize=9,
        textColor=GREY_MID,
    )
    story.append(Spacer(1, 15 * mm))
    story.append(Paragraph(
        f"Generated on {datetime.now().strftime('%d %B %Y at %H:%M')}",
        gen_style,
    ))

    story.append(NextPageTemplate("content"))
    story.append(PageBreak())

    # --- SUMMARY PAGE ---
    story.append(Paragraph("Summary Overview", section_style))

    metrics_data = [
        [
            Paragraph("TOTAL TICKETS", metric_label),
            Paragraph("AVG RESPONSE TIME", metric_label),
            Paragraph("AVG RESOLUTION TIME", metric_label),
        ],
        [
            Paragraph(f"{stats['total_tickets']:,}", metric_value),
            Paragraph(str(stats["avg_response_time"]), metric_value),
            Paragraph(str(stats["avg_resolution_time"]), metric_value),
        ],
    ]
    col_w = (PAGE_W - 2 * MARGIN) / 3
    metrics_table = Table(metrics_data, colWidths=[col_w] * 3)
    metrics_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), BRAND_LIGHT),
        ("ROUNDEDCORNERS", [4, 4, 4, 4]),
        ("TOPPADDING", (0, 0), (-1, -1), 5 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5 * mm),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BOX", (0, 0), (-1, -1), 0.5, BRAND_LIGHT),
    ]))
    story.append(metrics_table)
    story.append(Spacer(1, 6 * mm))

    chart_row_1 = []
    chart_row_2 = []
    chart_w = (PAGE_W - 2 * MARGIN - 10 * mm) / 3
    chart_h = (PAGE_H - 2 * MARGIN - 70 * mm) / 2

    chart_order = [
        "status", "priority", "group", "type", "top_tags", "agent",
    ]
    for i, key in enumerate(chart_order):
        if key in chart_files and os.path.isfile(chart_files[key]):
            img = Image(chart_files[key], width=chart_w, height=chart_h)
            if i < 3:
                chart_row_1.append(img)
            else:
                chart_row_2.append(img)

    if chart_row_1:
        t1 = Table([chart_row_1], colWidths=[chart_w] * len(chart_row_1))
        t1.setStyle(TableStyle([
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story.append(t1)

    if chart_row_2:
        story.append(Spacer(1, 3 * mm))
        t2 = Table([chart_row_2], colWidths=[chart_w] * len(chart_row_2))
        t2.setStyle(TableStyle([
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story.append(t2)

    # --- INCIDENT TAG COUNTS TABLE ---
    incident_tag_counts = stats.get("incident_tag_counts", {})
    if incident_tag_counts and any(v["count"] > 0 for v in incident_tag_counts.values()):
        story.append(Spacer(1, 8 * mm))
        story.append(Paragraph("Incident Tickets by Tag", section_style))

        itc_header = [
            Paragraph("<b>Tag</b>", ParagraphStyle("ITCH", fontSize=9, textColor=WHITE, alignment=TA_CENTER, fontName="Helvetica-Bold")),
            Paragraph("<b>Count</b>", ParagraphStyle("ITCH2", fontSize=9, textColor=WHITE, alignment=TA_CENTER, fontName="Helvetica-Bold")),
            Paragraph("<b>Avg Resolution Time</b>", ParagraphStyle("ITCH3", fontSize=9, textColor=WHITE, alignment=TA_CENTER, fontName="Helvetica-Bold")),
        ]
        itc_cell = ParagraphStyle("ITCCell", fontSize=9, leading=11, textColor=TEXT_DARK, alignment=TA_CENTER)
        itc_data = [itc_header]
        for tag_name, tag_info in incident_tag_counts.items():
            itc_data.append([
                Paragraph(tag_name, itc_cell),
                Paragraph(str(tag_info["count"]), itc_cell),
                Paragraph(tag_info["avg_resolution"], itc_cell),
            ])

        itc_col_w = (PAGE_W - 2 * MARGIN) / 3
        itc_tbl = Table(itc_data, colWidths=[itc_col_w] * 3)
        itc_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), BRAND_PRIMARY),
            ("TEXTCOLOR", (0, 0), (-1, 0), WHITE),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 2.5 * mm),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5 * mm),
            ("GRID", (0, 0), (-1, -1), 0.4, GREY_MID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, GREY_LIGHT]),
        ]))
        story.append(itc_tbl)

    story.append(PageBreak())

    # --- TICKET DETAIL TABLES ---
    story.append(Paragraph("Ticket Details", section_style))

    table_cols = [
        "Ticket ID", "Subject", "Priority", "Resolution time (in hrs)",
    ]
    col_labels = [
        "Ticket Number", "Subject", "Priority", "Ticket Duration",
    ]
    col_ratios = [3, 12, 3, 3]

    existing_cols = [c for c in table_cols if c in df.columns]
    existing_labels = [col_labels[table_cols.index(c)] for c in existing_cols]
    existing_ratios = [col_ratios[table_cols.index(c)] for c in existing_cols]

    usable_w = PAGE_W - 2 * MARGIN
    ratio_total = sum(existing_ratios)
    existing_widths = [(r / ratio_total) * usable_w for r in existing_ratios]

    header_row = [
        Paragraph(f"<b>{lbl}</b>", ParagraphStyle(
            "TH", fontSize=9, textColor=WHITE, alignment=TA_CENTER,
            fontName="Helvetica-Bold",
        ))
        for lbl in existing_labels
    ]

    cell_center = ParagraphStyle(
        "CellCenter", fontSize=7, leading=9, textColor=TEXT_DARK,
        alignment=TA_CENTER,
    )
    cell_left = ParagraphStyle(
        "CellLeft", fontSize=7, leading=9, textColor=TEXT_DARK,
        alignment=TA_LEFT, wordWrap="CJK",
    )

    rows_per_page = 35
    total_rows = len(df)

    for start in range(0, total_rows, rows_per_page):
        chunk = df.iloc[start : start + rows_per_page]
        data = [header_row]

        for _, row in chunk.iterrows():
            cells = []
            for col in existing_cols:
                val = row.get(col, "")
                if pd.isna(val):
                    val = ""
                else:
                    val = str(val)
                if col == "Subject":
                    val = val[:60]
                    cells.append(Paragraph(val, cell_left))
                else:
                    cells.append(Paragraph(val, cell_center))
            data.append(cells)

        tbl = Table(data, colWidths=existing_widths, repeatRows=1)
        style_cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), BRAND_PRIMARY),
            ("TEXTCOLOR", (0, 0), (-1, 0), WHITE),
            ("ALIGN", (0, 0), (-1, 0), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 2 * mm),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2 * mm),
            ("GRID", (0, 0), (-1, -1), 0.3, GREY_MID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, GREY_LIGHT]),
        ]
        tbl.setStyle(TableStyle(style_cmds))
        story.append(tbl)

        if start + rows_per_page < total_rows:
            story.append(PageBreak())

    doc.build(story)

    for f in chart_files.values():
        try:
            os.unlink(f)
        except OSError:
            pass

    return output_path


def _generate_charts(stats: dict) -> dict:
    chart_files = {}
    chart_configs = [
        ("status", stats.get("status_counts", {}), "Status Distribution"),
        ("priority", stats.get("priority_counts", {}), "Priority Distribution"),
        ("group", stats.get("group_counts", {}), "Group Distribution"),
        ("type", stats.get("type_counts", {}), "Type Distribution"),
        ("top_tags", stats.get("top_tags", {}), "Top 10 Tags"),
        ("agent", dict(list(stats.get("agent_counts", {}).items())[:10]), "Top Agents"),
    ]

    for key, data, title in chart_configs:
        if not data:
            continue
        chart_files[key] = _make_pie_chart(data, title)

    return chart_files


def _make_pie_chart(data: dict, title: str) -> str:
    fig, ax = plt.subplots(figsize=(4, 3.2))
    fig.patch.set_alpha(0)

    labels = list(data.keys())
    values = list(data.values())

    if len(labels) > 8:
        top_n = 7
        other_val = sum(values[top_n:])
        labels = labels[:top_n] + ["Other"]
        values = values[:top_n] + [other_val]

    clrs = PIE_COLORS[: len(labels)]

    wedges, texts, autotexts = ax.pie(
        values, labels=None, autopct="%1.0f%%",
        colors=clrs, startangle=140,
        pctdistance=0.8,
        wedgeprops={"linewidth": 1.5, "edgecolor": "white"},
    )

    for i, t in enumerate(autotexts):
        t.set_fontsize(7)
        t.set_fontweight("bold")
        bg = clrs[i] if i < len(clrs) else "#000000"
        t.set_color(_text_color_for_bg(bg))

    ax.legend(
        labels, loc="center left", bbox_to_anchor=(1, 0.5),
        fontsize=6, frameon=False,
    )
    ax.set_title(title, fontsize=10, fontweight="bold", color="#1a237e", pad=8)

    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    fig.savefig(tmp.name, dpi=150, bbox_inches="tight", transparent=True)
    plt.close(fig)
    return tmp.name


def _text_color_for_bg(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    luminance = 0.299 * r + 0.587 * g + 0.114 * b
    return "white" if luminance < 150 else "#222222"


def _get_date_range(df: pd.DataFrame) -> str:
    if "Created time" not in df.columns:
        return ""
    valid = df["Created time"].dropna()
    if valid.empty:
        return ""
    start = valid.min().strftime("%d %B %Y")
    end = valid.max().strftime("%d %B %Y")
    return f"{start}  &mdash;  {end}"
