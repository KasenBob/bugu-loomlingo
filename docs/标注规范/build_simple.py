from pathlib import Path
from docx import Document
from docx.shared import Cm, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

BASE = Path(__file__).resolve().parent
MD = BASE / "学生标注与语料简明教程.md"
OUT = BASE / "布谷织译_学生标注与语料简明教程_V2.0.docx"
GREEN = RGBColor(0x0F, 0x6B, 0x5C)
GOLD = RGBColor(0xC8, 0x91, 0x2F)
TEXT = RGBColor(0x1F, 0x2A, 0x2A)
MUTED = RGBColor(0x5B, 0x6B, 0x6B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
CN_BODY = "宋体"
CN_HEAD = "微软雅黑"

def set_font(run, name=CN_BODY, size=10.5, bold=None, color=TEXT):
    run.font.name = name
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), name)
    run.font.size = Pt(size)
    if bold is not None: run.bold = bold
    if color is not None: run.font.color.rgb = color

def shade(cell, color):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd"); shd.set(qn("w:fill"), color); tcPr.append(shd)

def para_border(p, color="D9E2E0"):
    pPr = p._p.get_or_add_pPr()
    pbdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single"); bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "4"); bottom.set(qn("w:color"), color)
    pbdr.append(bottom); pPr.append(pbdr)

def add_table(doc, rows):
    header = [c.strip() for c in rows[0].strip().strip("|").split("|")]
    body = []
    for r in rows[1:]:
        if set(r.replace("|","").replace("-","").replace(":","").strip()) == set(): continue
        body.append([c.strip() for c in r.strip().strip("|").split("|")])
    table = doc.add_table(rows=1, cols=len(header))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, h in enumerate(header):
        hdr[i].text = ""
        p = hdr[i].paragraphs[0]; p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(h); set_font(r, CN_HEAD, 8.6, True, WHITE)
        shade(hdr[i], "0F6B5C")
    for row in body:
        cells = table.add_row().cells
        for i, v in enumerate(row[:len(header)]):
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            p.paragraph_format.space_after = Pt(2)
            r = p.add_run(v); set_font(r, CN_BODY, 8.8)
    # keep rows together to avoid a lone table row on the next page
    for row in table.rows[:-1]:
        for cell in row.cells:
            for para in cell.paragraphs:
                para.paragraph_format.keep_with_next = True
    # alternating shading
    for ri, row in enumerate(table.rows[1:], start=1):
        if ri % 2 == 0:
            for c in row.cells: shade(c, "F4F7F6")
    doc.add_paragraph().paragraph_format.space_after = Pt(2)

def add_code(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.4)
    p.paragraph_format.right_indent = Cm(0.4)
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.line_spacing = 1.15
    pPr = p._p.get_or_add_pPr()
    shd = OxmlElement("w:shd"); shd.set(qn("w:fill"), "F1F5F4"); pPr.append(shd)
    for i, line in enumerate(text.splitlines()):
        if i: p.add_run().add_break()
        r = p.add_run(line); set_font(r, "Consolas", 9)

def add_body(doc, text, indent=True, size=10.4, color=TEXT, bold=False, align=WD_ALIGN_PARAGRAPH.JUSTIFY):
    p = doc.add_paragraph()
    p.alignment = align
    p.paragraph_format.line_spacing = 1.45
    p.paragraph_format.space_after = Pt(4)
    if indent: p.paragraph_format.first_line_indent = Cm(0.74)
    # inline bold segments
    parts = text.split("**")
    for i, part in enumerate(parts):
        if not part: continue
        r = p.add_run(part); set_font(r, CN_BODY, size, bold or (i % 2 == 1), color)
    return p

def add_bullet(doc, text, level=0):
    checkbox = None
    if text.startswith("[ ] "):
        checkbox, text = "☐", text[4:]
    elif text.startswith("[x] ") or text.startswith("[X] "):
        checkbox, text = "☑", text[4:]
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.55 + 0.4*level)
    p.paragraph_format.first_line_indent = Cm(-0.35)
    p.paragraph_format.space_after = Pt(2)
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    parts = text.split("**")
    for i, part in enumerate(parts):
        if not part: continue
        marker = (checkbox + " ") if (checkbox and i == 0) else ("● " if i == 0 and level == 0 else ("○ " if i == 0 else ""))
        r = p.add_run(marker + part)
        set_font(r, CN_BODY, 10.2, (i % 2 == 1))

def add_numbered(doc, num, text):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.75)
    p.paragraph_format.first_line_indent = Cm(-0.4)
    p.paragraph_format.space_after = Pt(2)
    r = p.add_run(f"{num}. "); set_font(r, CN_BODY, 10.2, False)
    parts = text.split("**")
    for i, part in enumerate(parts):
        if not part: continue
        r = p.add_run(part); set_font(r, CN_BODY, 10.2, (i % 2 == 1))

def add_heading(doc, text, level):
    p = doc.add_paragraph()
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before = Pt(10 if level == 1 else 7)
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(text.replace("**",""))
    if level == 1:
        set_font(r, CN_HEAD, 14.5, True, GREEN)
    elif level == 2:
        set_font(r, CN_HEAD, 11.8, True, TEXT)
    else:
        set_font(r, CN_HEAD, 10.8, True, GREEN)

def main():
    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Cm(21); sec.page_height = Cm(29.7)
    sec.top_margin = Cm(2.0); sec.bottom_margin = Cm(2.0)
    sec.left_margin = Cm(2.3); sec.right_margin = Cm(2.3)
    style = doc.styles["Normal"]
    style.font.name = CN_BODY; style.font.size = Pt(10.5)
    style._element.rPr.rFonts.set(qn("w:eastAsia"), CN_BODY)

    lines = MD.read_text().splitlines()
    i = 0
    in_code = False; code = []
    while i < len(lines):
        line = lines[i].rstrip()
        if line.startswith("```"):
            if in_code:
                add_code(doc, "\n".join(code)); code = []; in_code = False
            else:
                in_code = True
            i += 1; continue
        if in_code:
            code.append(line); i += 1; continue
        if not line.strip():
            i += 1; continue
        if line.startswith("# "):
            # Title block
            p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.space_before = Pt(6); p.paragraph_format.space_after = Pt(2)
            r = p.add_run("布谷织译 · 学生手册"); set_font(r, CN_HEAD, 9.5, True, GOLD)
            p2 = doc.add_paragraph(); p2.paragraph_format.space_after = Pt(2)
            r2 = p2.add_run("学生标注与语料简明教程"); set_font(r2, CN_HEAD, 22, True, GREEN)
            p3 = doc.add_paragraph(); p3.paragraph_format.space_after = Pt(8)
            r3 = p3.add_run("V2.0 · 跟着步骤做，一步一张图"); set_font(r3, CN_BODY, 10.5, False, MUTED)
            para_border(p3); i += 1; continue
        if line.startswith("## "):
            add_heading(doc, line[3:].strip(), 1); i += 1; continue
        if line.startswith("### "):
            add_heading(doc, line[4:].strip(), 2); i += 1; continue
        if line.startswith("#### "):
            add_heading(doc, line[5:].strip(), 3); i += 1; continue
        if line.startswith("!["):
            # ![alt](path)
            import re
            m = re.match(r"!\[.*?\]\((.*?)\)(?:\{width=([0-9.]+)cm\})?", line)
            if m:
                img = BASE / m.group(1)
                if img.exists():
                    width_cm = float(m.group(2)) if m.group(2) else 15.5
                    width_cm = min(width_cm, 16.4)
                    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    p.paragraph_format.space_before = Pt(4); p.paragraph_format.space_after = Pt(2)
                    p.add_run().add_picture(str(img), width=Cm(width_cm))
            i += 1; continue
        if line.strip() == "---":
            i += 1; continue
        if line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append(lines[i].strip()); i += 1
            add_table(doc, rows); continue
        if line.strip() == ">":
            i += 1; continue
        if line.startswith("> "):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.5); p.paragraph_format.right_indent = Cm(0.5)
            p.paragraph_format.space_before = Pt(5); p.paragraph_format.space_after = Pt(6)
            pPr = p._p.get_or_add_pPr()
            shd = OxmlElement("w:shd"); shd.set(qn("w:fill"), "FBF3E4"); pPr.append(shd)
            r = p.add_run(line[2:].replace("**","")); set_font(r, CN_BODY, 10.2, False, RGBColor(0x7A,0x4E,0x10))
            i += 1; continue
        if line.startswith("- "):
            add_bullet(doc, line[2:].strip()); i += 1; continue
        import re
        m = re.match(r"^(\d+)\.\s+(.*)$", line)
        if m:
            add_numbered(doc, m.group(1), m.group(2)); i += 1; continue
        add_body(doc, line.strip()); i += 1

    # footer page number
    footer = sec.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = footer.add_run("布谷织译 · 学生标注与语料简明教程 · ")
    set_font(run, CN_BODY, 8.5, False, MUTED)
    fld1 = OxmlElement("w:fldSimple"); fld1.set(qn("w:instr"), "PAGE")
    r = OxmlElement("w:r"); t = OxmlElement("w:t"); t.text = "1"; r.append(t); fld1.append(r)
    footer._p.append(fld1)
    doc.save(OUT)
    print(OUT)

if __name__ == "__main__":
    main()
