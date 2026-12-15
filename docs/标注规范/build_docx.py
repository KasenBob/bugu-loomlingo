from pathlib import Path
import re
from docx import Document
from docx.shared import Cm, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.enum.text import WD_BREAK

BASE = Path(__file__).resolve().parent
MD = BASE / "标注与复核操作教程.md"
OUT = BASE / "布谷织译_标注与复核操作教程_V1.0.docx"

GREEN = RGBColor(0x0F, 0x6B, 0x5C)
GOLD = RGBColor(0xC8, 0x91, 0x2F)
TEXT = RGBColor(0x1F, 0x2A, 0x2A)
MUTED = RGBColor(0x5B, 0x6B, 0x6B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
CN_BODY = "宋体"
CN_HEAD = "微软雅黑"
MONO = "Consolas"

def set_run_font(run, name=CN_BODY, size=10.5, bold=None, color=TEXT, italic=None):
    run.font.name = name
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), name)
    run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    if color is not None:
        run.font.color.rgb = color

def shade(cell, hexcolor):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hexcolor)
    tcPr.append(shd)

def set_cell_margins(cell, top=80, bottom=80, left=90, right=90):
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = tcPr.first_child_found_in("w:tcMar")
    if tcMar is None:
        tcMar = OxmlElement("w:tcMar")
        tcPr.append(tcMar)
    for k, v in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        el = tcMar.find(qn("w:" + k))
        if el is None:
            el = OxmlElement("w:" + k)
            tcMar.append(el)
        el.set(qn("w:w"), str(v))
        el.set(qn("w:type"), "dxa")

def set_table_borders(table, color="D9E2E0", sz=4):
    tbl = table._tbl
    tblPr = tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = OxmlElement("w:" + edge)
        e.set(qn("w:val"), "single")
        e.set(qn("w:sz"), str(sz))
        e.set(qn("w:space"), "0")
        e.set(qn("w:color"), color)
        borders.append(e)
    tblPr.append(borders)

def repeat_header(row):
    trPr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:tblHeader")
    el.set(qn("w:val"), "true")
    trPr.append(el)

def cant_split(row):
    trPr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:cantSplit")
    el.set(qn("w:val"), "true")
    trPr.append(el)

def add_field(paragraph, instr):
    run = paragraph.add_run()
    fldChar1 = OxmlElement("w:fldChar"); fldChar1.set(qn("w:fldCharType"), "begin")
    instrText = OxmlElement("w:instrText"); instrText.set(qn("xml:space"), "preserve"); instrText.text = instr
    fldChar2 = OxmlElement("w:fldChar"); fldChar2.set(qn("w:fldCharType"), "separate")
    t = OxmlElement("w:t"); t.text = "1"
    fldChar3 = OxmlElement("w:fldChar"); fldChar3.set(qn("w:fldCharType"), "end")
    run._r.append(fldChar1); run._r.append(instrText); run._r.append(fldChar2); run._r.append(t); run._r.append(fldChar3)

def add_runs(paragraph, text, size=10.5, color=TEXT, bold=False):
    # parse **bold**, `code`, [text](link) -> text
    pattern = re.compile(r"(\*\*.*?\*\*|`[^`]*`|\[[^\]]+\]\([^)]+\))")
    pos = 0
    for m in pattern.finditer(text):
        if m.start() > pos:
            r = paragraph.add_run(text[pos:m.start()]); set_run_font(r, CN_BODY, size, bold, color)
        token = m.group(0)
        if token.startswith("**"):
            r = paragraph.add_run(token[2:-2]); set_run_font(r, CN_BODY, size, True, color)
        elif token.startswith("`"):
            r = paragraph.add_run(token[1:-1]); set_run_font(r, MONO, size-0.5, False, color)
        else:
            label = re.match(r"\[([^\]]+)\]", token).group(1)
            r = paragraph.add_run(label); set_run_font(r, CN_BODY, size, bold, color)
        pos = m.end()
    if pos < len(text):
        r = paragraph.add_run(text[pos:]); set_run_font(r, CN_BODY, size, bold, color)

def add_para(doc, text, indent=True, size=10.5, space_after=6, align=WD_ALIGN_PARAGRAPH.JUSTIFY, color=TEXT):
    p = doc.add_paragraph()
    p.alignment = align
    pf = p.paragraph_format
    pf.space_before = Pt(0)
    pf.space_after = Pt(space_after)
    pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
    if indent:
        pf.first_line_indent = Cm(0.74)
    add_runs(p, text, size=size, color=color)
    return p

def add_heading(doc, text, level):
    p = doc.add_heading("", level=level)
    p.paragraph_format.keep_with_next = True
    r = p.add_run(text)
    if level == 1:
        set_run_font(r, CN_HEAD, 17, True, GREEN)
        p.paragraph_format.space_before = Pt(14)
        p.paragraph_format.space_after = Pt(8)
    elif level == 2:
        set_run_font(r, CN_HEAD, 12.5, True, GREEN)
        p.paragraph_format.space_before = Pt(10)
        p.paragraph_format.space_after = Pt(4)
    else:
        set_run_font(r, CN_HEAD, 11.5, True, TEXT)
        p.paragraph_format.space_before = Pt(8)
        p.paragraph_format.space_after = Pt(3)
    return p

def add_bullet(doc, text, level=0, ordered=False, check=False):
    style = "List Number" if ordered else "List Bullet"
    p = doc.add_paragraph(style=style)
    p.paragraph_format.left_indent = Cm(0.55 + level * 0.5)
    p.paragraph_format.first_line_indent = Cm(-0.2)
    p.paragraph_format.space_after = Pt(2)
    if check:
        p.style = doc.styles["Normal"]
        p.paragraph_format.first_line_indent = Cm(-0.55)
        text = "☐ " + text
    add_runs(p, text, size=10.2)
    return p

def add_numbered(doc, num, text):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.8)
    p.paragraph_format.first_line_indent = Cm(-0.45)
    p.paragraph_format.space_after = Pt(2)
    add_runs(p, f"{num}. {text}", size=10.2)
    return p

def add_code(doc, code):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.4)
    p.paragraph_format.right_indent = Cm(0.4)
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.line_spacing = 1.15
    pPr = p._p.get_or_add_pPr()
    shd = OxmlElement("w:shd"); shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), "F4F6F6")
    pPr.append(shd)
    lines = code.rstrip("\n").split("\n")
    for i, line in enumerate(lines):
        r = p.add_run(line)
        set_run_font(r, MONO, 8.8, False, TEXT)
        if i < len(lines) - 1:
            r.add_break()

def add_callout(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.4)
    p.paragraph_format.right_indent = Cm(0.4)
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(6)
    pPr = p._p.get_or_add_pPr()
    shd = OxmlElement("w:shd"); shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), "FBF3E4")
    pPr.append(shd)
    add_runs(p, text, size=10.2, color=TEXT)

def add_table(doc, rows):
    if not rows: return
    ncols = max(len(r) for r in rows)
    table = doc.add_table(rows=0, cols=ncols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True
    set_table_borders(table)
    # widths
    total = 16.2
    if ncols == 2: widths = [4.2, 12.0]
    elif ncols == 3: widths = [3.2, 5.0, 8.0]
    elif ncols == 4: widths = [2.5, 4.2, 4.7, 4.8]
    else: widths = [total / ncols] * ncols
    for idx, row in enumerate(rows):
        cells = table.add_row().cells
        tr = table.rows[-1]
        if idx == 0:
            repeat_header(tr)
        cant_split(tr)
        for c, text in enumerate(row):
            cell = cells[c]
            cell.width = Cm(widths[c] if c < len(widths) else widths[-1])
            set_cell_margins(cell)
            if idx == 0:
                shade(cell, "0F6B5C")
            elif idx % 2 == 0:
                shade(cell, "F7FAF9")
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.2
            # plain-ish cell text, remove markdown bold/code markers
            clean = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
            clean = re.sub(r"`([^`]+)`", r"\1", clean)
            add_runs(p, clean, size=8.5 if idx else 8.8, color=WHITE if idx == 0 else TEXT, bold=(idx == 0))
    # caption
    doc.add_paragraph().paragraph_format.space_after = Pt(2)

def add_image(doc, path, alt, index):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run()
    run.add_picture(str(path), width=Cm(15.0))
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.paragraph_format.space_after = Pt(8)
    r = cap.add_run(f"图 {index}  {alt}")
    set_run_font(r, CN_BODY, 9, False, MUTED)

def setup_document():
    doc = Document()
    section = doc.sections[0]
    section.page_width = Cm(21.0); section.page_height = Cm(29.7)
    section.top_margin = Cm(2.0); section.bottom_margin = Cm(1.8)
    section.left_margin = Cm(2.3); section.right_margin = Cm(2.3)
    section.header_distance = Cm(1.0); section.footer_distance = Cm(0.9)
    section.different_first_page_header_footer = True
    # Normal style
    normal = doc.styles["Normal"]
    normal.font.name = CN_BODY
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), CN_BODY)
    normal.font.size = Pt(10.5)
    normal.paragraph_format.line_spacing = 1.5
    normal.paragraph_format.space_after = Pt(6)
    # header/footer (not first page)
    hp = section.header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r = hp.add_run("布谷织译 · 标注与复核操作教程")
    set_run_font(r, CN_HEAD, 8.5, False, MUTED)
    fp = section.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = fp.add_run("第 ")
    set_run_font(r, CN_BODY, 9, False, MUTED)
    add_field(fp, "PAGE")
    r = fp.add_run(" 页")
    set_run_font(r, CN_BODY, 9, False, MUTED)
    return doc

def add_cover(doc):
    for _ in range(3):
        doc.add_paragraph()
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r = p.add_run("布谷织译"); set_run_font(r, CN_HEAD, 24, True, GREEN)
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r = p.add_run("LOOMLINGO · PUNING"); set_run_font(r, CN_HEAD, 9, False, GOLD)
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.space_before = Pt(28)
    r = p.add_run("标注与复核"); set_run_font(r, CN_HEAD, 30, True, TEXT)
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r = p.add_run("操作教程"); set_run_font(r, CN_HEAD, 30, True, TEXT)
    p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(8)
    r = p.add_run("文胸 / 女裤 / 男裤 · 8 属性标注与独立复核")
    set_run_font(r, CN_BODY, 12, False, MUTED)
    # line
    p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(28)
    pPr = p._p.get_or_add_pPr()
    pbdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom"); bottom.set(qn("w:val"), "single"); bottom.set(qn("w:sz"), "12"); bottom.set(qn("w:space"), "1"); bottom.set(qn("w:color"), "C8912F")
    pbdr.append(bottom); pPr.append(pbdr)
    p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(10)
    r = p.add_run("V1.0"); set_run_font(r, CN_HEAD, 12, True, GREEN)
    p = doc.add_paragraph()
    r = p.add_run("适用对象：标注员 / 复核员 / 指导教师 / 管理员"); set_run_font(r, CN_BODY, 10.5, False, MUTED)
    p = doc.add_paragraph()
    r = p.add_run("日期：2026 年 12 月"); set_run_font(r, CN_BODY, 10.5, False, MUTED)
    # page break
    doc.add_page_break()

def add_toc(doc, headings):
    p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(6)
    r = p.add_run("目录"); set_run_font(r, CN_HEAD, 18, True, GREEN)
    p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(2)
    r = p.add_run("按顺序阅读；建议先看第 0–4 节，再进入第 5–6 节操作。")
    set_run_font(r, CN_BODY, 9.5, False, MUTED)
    for h in headings:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(2); p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.left_indent = Cm(0.3)
        r = p.add_run(h); set_run_font(r, CN_BODY, 11, False, TEXT)
    doc.add_page_break()

def parse_table(lines, start):
    rows = []
    i = start
    while i < len(lines) and lines[i].strip().startswith("|"):
        line = lines[i].strip()
        if re.match(r"^\|[\s:\-|]+\|$", line):
            i += 1; continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        rows.append(cells)
        i += 1
    return rows, i

def main():
    text = MD.read_text(encoding="utf-8")
    lines = text.splitlines()
    # find start of section 0
    start = next(i for i, l in enumerate(lines) if l.startswith("## 0."))
    headings = [l[3:].strip() for l in lines[start:] if l.startswith("## ")]
    doc = setup_document()
    add_cover(doc)
    add_toc(doc, headings)
    i = start
    img_idx = 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if not s:
            i += 1; continue
        if s == "---":
            i += 1; continue
        if s.startswith("```"):
            i += 1; block = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i]); i += 1
            i += 1
            add_code(doc, "\n".join(block)); continue
        if s.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:\-|]+\|$", lines[i+1].strip()):
            rows, i = parse_table(lines, i)
            add_table(doc, rows); continue
        m = re.match(r"!\[(.*?)\]\((.*?)\)", s)
        if m:
            alt, rel = m.group(1), m.group(2)
            add_image(doc, (BASE / rel).resolve(), alt, img_idx + 1)
            img_idx += 1; i += 1; continue
        if s.startswith("### "):
            add_heading(doc, s[4:], 2); i += 1; continue
        if s.startswith("## "):
            add_heading(doc, s[3:], 1); i += 1; continue
        if s.startswith("> "):
            add_callout(doc, s[2:]); i += 1; continue
        if s.startswith("- [ ] "):
            add_bullet(doc, s[6:], check=True); i += 1; continue
        if s.startswith("- "):
            add_bullet(doc, s[2:]); i += 1; continue
        m = re.match(r"^(\d+)\.\s+(.*)$", s)
        if m:
            add_numbered(doc, m.group(1), m.group(2)); i += 1; continue
        # accumulate paragraph until blank or block
        para = [s]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#{1,3} |---|\||```|!\[|> |-\s|\d+\.\s)", lines[i].strip()):
            para.append(lines[i].strip()); i += 1
        add_para(doc, "".join(para) if all(not p.endswith("  ") for p in para) else " ".join(para))
    doc.save(OUT)
    print(OUT)

if __name__ == "__main__":
    main()
