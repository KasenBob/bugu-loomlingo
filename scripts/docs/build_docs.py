#!/usr/bin/env python3
"""把仓库中的 9 份 Markdown 交付文档生成 DOCX。

用法（在仓库根执行，需安装 python-docx；本仓库用 DSH 自带 Python 运行）：

    python scripts/docs/build_docs.py

输出：docs/docx/<文档名>.docx；不修改 Markdown 源文件。
PDF 由 DSH 的 office/document_convert 统一转换，脚本不负责 PDF。

保留 Markdown 的标题、段落、列表、表格、引用、行内强调/代码/链接、
代码块与 Mermaid 源码（Mermaid 以代码块保留，不在此脚本里渲染成图片）。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

REPO_ROOT = Path(__file__).resolve().parents[2]
INPUT_DOCS = [
    REPO_ROOT / "README.md",
    REPO_ROOT / "docs" / "部署手册.md",
    REPO_ROOT / "docs" / "系统配置与账号权限清单.md",
    REPO_ROOT / "docs" / "用户操作手册.md",
    REPO_ROOT / "docs" / "系统架构与部署图.md",
    REPO_ROOT / "docs" / "接口API文档.md",
    REPO_ROOT / "docs" / "数据库设计说明与数据字典.md",
    REPO_ROOT / "docs" / "需求规格与需求跟踪矩阵.md",
    REPO_ROOT / "docs" / "概要设计与关键详细设计.md",
]
OUTPUT_DIR = REPO_ROOT / "docs" / "docx"
LINK_SOURCE: Path | None = None
LINK_OUTPUT_DIR: Path | None = None
BLUE = RGBColor(0x1D, 0x4E, 0x89)
GRAY = RGBColor(0x55, 0x55, 0x55)
CODE_BG = "F4F6F8"
TABLE_HEADER = "0F766E"


def set_east_asia(run, font_name: str) -> None:
    """python-docx 的 font.name 只设置西文字体；中文需要额外设置 eastAsia。"""
    run.font.name = font_name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:eastAsia"), font_name)


def shade(element, fill: str) -> None:
    """给段落/单元格/run 加背景色（直接写 w:shd，兼容 Word/LibreOffice）。"""
    ppr = element.get_or_add_pPr() if hasattr(element, "get_or_add_pPr") else element
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    ppr.append(shd)


def set_cell_shading(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def add_page_number(paragraph) -> None:
    """在页脚插入 PAGE 域。"""
    run = paragraph.add_run("第 ")
    set_east_asia(run, "Hiragino Sans GB")
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run2 = paragraph.add_run()
    run2._r.append(fld_begin)
    run2._r.append(instr)
    run2._r.append(fld_end)
    run3 = paragraph.add_run(" 页")
    set_east_asia(run3, "Hiragino Sans GB")


def add_hyperlink(paragraph, text: str, url: str) -> None:
    """插入真正的外部超链接；本地相对链接由调用方降级为“文字（路径）”。"""
    part = paragraph.part
    r_id = part.relate_to(url, RT.HYPERLINK, is_external=True)
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), r_id)
    new_run = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    rpr.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    rpr.append(underline)
    new_run.append(rpr)
    text_el = OxmlElement("w:t")
    text_el.text = text
    new_run.append(text_el)
    hyperlink.append(new_run)
    paragraph._p.append(hyperlink)


def add_internal_hyperlink(paragraph, text: str, anchor: str) -> None:
    """插入指向同文档书签的内部超链接（目录、章节跳转）。"""
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("w:anchor"), anchor)
    new_run = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    rpr.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    rpr.append(underline)
    new_run.append(rpr)
    text_el = OxmlElement("w:t")
    text_el.text = text
    new_run.append(text_el)
    hyperlink.append(new_run)
    paragraph._p.append(hyperlink)


def add_bookmark(paragraph, name: str, bookmark_id: int) -> None:
    """给标题段落加书签，供目录/正文的 #锚点 链接跳转。"""
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), str(bookmark_id))
    start.set(qn("w:name"), name)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), str(bookmark_id))
    ppr = paragraph._p.pPr
    if ppr is not None:
        ppr.addnext(start)
    else:
        paragraph._p.insert(0, start)
    paragraph._p.append(end)


def slugify(text: str) -> str:
    """生成与 GitHub/常见 Markdown 查看器一致的标题锚点。"""
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("**", "").lower()
    text = re.sub(r"[^\w\s\-\u4e00-\u9fff]", "", text)
    return re.sub(r"\s+", "-", text).strip("-")


INLINE_PATTERN = re.compile(
    r"(?P<code>`[^`]+`)|(?P<bold>\*\*[^*]+\*\*)|(?P<link>\[[^\]]+\]\([^)]+\))"
)
LINK_PATTERN = re.compile(r"^\[([^\]]+)\]\(([^)]+)\)$")


def add_inline(paragraph, text: str, *,
               size: Pt | None = None,
               color: RGBColor | None = None,
               bold: bool = False) -> None:
    """解析行内 **bold**、`code`、[label](url)，其余按普通文字输出。"""
    pos = 0
    for match in INLINE_PATTERN.finditer(text):
        if match.start() > pos:
            run = paragraph.add_run(text[pos:match.start()])
            if bold:
                run.bold = True
            if size:
                run.font.size = size
            if color:
                run.font.color.rgb = color
            set_east_asia(run, "Hiragino Sans GB")
        token = match.group(0)
        if match.group("code"):
            code_text = token[1:-1]
            run = paragraph.add_run(code_text)
            run.font.name = "Consolas"
            run.font.size = size or Pt(9)
            run.font.color.rgb = RGBColor(0x7A, 0x1F, 0x1F)
            set_east_asia(run, "Hiragino Sans GB")
        elif match.group("bold"):
            run = paragraph.add_run(token[2:-2])
            run.bold = True
            if size:
                run.font.size = size
            if color:
                run.font.color.rgb = color
            set_east_asia(run, "Hiragino Sans GB")
        elif match.group("link"):
            label, url = LINK_PATTERN.match(token).groups()  # type: ignore[union-attr]
            if url.startswith("#"):
                add_internal_hyperlink(paragraph, label, url[1:])
            elif url.startswith(("http://", "https://", "mailto:")):
                add_hyperlink(paragraph, label, url)
            else:
                # 本地文件链接：转为相对 DOCX 位置的路径，并把标签做成可点击链接。
                relative_url = url
                if LINK_SOURCE is not None and LINK_OUTPUT_DIR is not None:
                    target = (LINK_SOURCE.parent / url.split("#")[0]).resolve()
                    relative_url = os.path.relpath(target, LINK_OUTPUT_DIR).replace(os.sep, "/")
                add_hyperlink(paragraph, label, relative_url)
                if label != url:
                    run = paragraph.add_run(f"（{url}）")
                    run.font.color.rgb = BLUE
                    if size:
                        run.font.size = size
                    set_east_asia(run, "Hiragino Sans GB")
                pos = match.end()
                continue
        pos = match.end()
    if pos < len(text):
        run = paragraph.add_run(text[pos:])
        if bold:
            run.bold = True
        if size:
            run.font.size = size
        if color:
            run.font.color.rgb = color
        set_east_asia(run, "Hiragino Sans GB")


def add_rule(paragraph) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    border = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "A7B7B0")
    border.append(bottom)
    p_pr.append(border)


def split_table_row(line: str) -> list[str]:
    line = line.strip()
    line = line.removeprefix("|")
    line = line.removesuffix("|")
    cells = re.split(r"(?<!\\)\|", line)
    return [c.strip().replace("\\|", "|") for c in cells]


def is_table_separator(line: str) -> bool:
    cells = split_table_row(line)
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c) for c in cells)


def add_code_block(doc: Document, lines: list[str], language: str) -> None:
    label = language or "text"
    caption = doc.add_paragraph()
    caption.paragraph_format.space_before = Pt(4)
    caption.paragraph_format.space_after = Pt(1)
    run = caption.add_run(
        "Mermaid 源码（以代码块保留，图形请在支持 Mermaid 的查看器渲染）"
        if label.lower() == "mermaid" else f"代码块（{label}）"
    )
    run.italic = True
    run.font.size = Pt(8)
    run.font.color.rgb = GRAY
    set_east_asia(run, "Hiragino Sans GB")
    for line in lines or [""]:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.left_indent = Cm(0.2)
        p.paragraph_format.line_spacing = 1.0
        p_pr = p._p.get_or_add_pPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), CODE_BG)
        p_pr.append(shd)
        r = p.add_run(line if line else " ")
        r.font.name = "Consolas"
        r.font.size = Pt(8)
        set_east_asia(r, "Hiragino Sans GB")


def add_table(doc: Document, rows: list[list[str]]) -> None:
    if not rows:
        return
    cols = max(len(r) for r in rows)
    rows = [r + [""] * (cols - len(r)) for r in rows]
    table = doc.add_table(rows=len(rows), cols=cols)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True
    # 内容区宽度约 17cm；窄表给最小宽度，宽表让 Word 自动换行。
    width = Cm(17.0 / cols)
    for row_idx, row in enumerate(rows):
        # 表头行跨页重复，便于长表阅读。
        if row_idx == 0:
            tr_pr = table.rows[0]._tr.get_or_add_trPr()
            tbl_header = OxmlElement("w:tblHeader")
            tbl_header.set(qn("w:val"), "true")
            tr_pr.append(tbl_header)
        for col_idx, text in enumerate(row):
            cell = table.cell(row_idx, col_idx)
            cell.width = width
            if row_idx == 0:
                set_cell_shading(cell, TABLE_HEADER)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(1)
            p.paragraph_format.space_after = Pt(1)
            p.paragraph_format.line_spacing = 1.05
            add_inline(
                p, text,
                size=Pt(8.2),
                color=RGBColor(0xFF, 0xFF, 0xFF) if row_idx == 0 else None,
                bold=row_idx == 0,
            )
            if row_idx == 0:
                # 表头单元格里的文字统一白色（add_inline 的 code 分支会重新着色，这里兜底）
                for run in p.runs:
                    run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                    run.bold = True
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def add_quote(doc: Document, lines: list[str]) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.45)
    p.paragraph_format.space_before = Pt(3)
    p.paragraph_format.space_after = Pt(5)
    p.paragraph_format.line_spacing = 1.2
    ppr = p._p.get_or_add_pPr()
    border = OxmlElement("w:pBdr")
    left = OxmlElement("w:left")
    left.set(qn("w:val"), "single")
    left.set(qn("w:sz"), "12")
    left.set(qn("w:space"), "8")
    left.set(qn("w:color"), "0F766E")
    border.append(left)
    ppr.append(border)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:fill"), "F6F9F8")
    ppr.append(shd)
    for idx, line in enumerate(lines):
        if idx:
            p.add_run("\n")
        add_inline(p, line, size=Pt(10), color=GRAY)


def add_list_item(doc: Document, text: str, marker: str, level: int) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.55 + 0.55 * level)
    p.paragraph_format.first_line_indent = Cm(-0.35)
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.line_spacing = 1.2
    marker_run = p.add_run(marker)
    marker_run.bold = True
    set_east_asia(marker_run, "Hiragino Sans GB")
    add_inline(p, text, size=Pt(10.5))


BLOCK_PREFIX = re.compile(
    r"^(#{1,6}\s+|```|>\s?|\s*[-*+]\s+|\s*\d+[.)]\s+|---+\s*$)"
)


def configure_document(title: str, source: Path) -> Document:
    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.PORTRAIT
    section.top_margin = Cm(1.8)
    section.bottom_margin = Cm(1.7)
    section.left_margin = Cm(1.8)
    section.right_margin = Cm(1.8)

    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "Hiragino Sans GB")
    normal.paragraph_format.line_spacing = 1.2
    normal.paragraph_format.space_after = Pt(4)

    for level in range(1, 7):
        style = doc.styles[f"Heading {level}"]
        style.font.name = "Calibri"
        style.element.rPr.rFonts.set(qn("w:eastAsia"), "Hiragino Sans GB")
        style.font.color.rgb = RGBColor(0x10, 0x2A, 0x25)
        style.font.bold = True
        style.font.size = Pt({1: 20, 2: 15, 3: 12.5, 4: 11, 5: 10.5, 6: 10}[level])
        style.paragraph_format.space_before = Pt({1: 0, 2: 12, 3: 9, 4: 7, 5: 6, 6: 5}[level])
        style.paragraph_format.space_after = Pt({1: 8, 2: 5, 3: 4, 4: 3, 5: 2, 6: 2}[level])
        style.paragraph_format.keep_with_next = True

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    h_run = header.add_run(f"布谷织译 · {title} · 源文件 {source.relative_to(REPO_ROOT)}")
    h_run.font.size = Pt(7.5)
    h_run.font.color.rgb = GRAY
    set_east_asia(h_run, "Hiragino Sans GB")

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    add_page_number(footer)

    doc.core_properties.title = title
    doc.core_properties.subject = "布谷织译项目交付文档"
    doc.core_properties.author = "布谷织译项目组"
    doc.core_properties.comments = "由 scripts/docs/build_docs.py 从 Markdown 生成；Mermaid 以代码块保留。"
    return doc


def build_docx(source: Path, output_path: Path) -> None:
    global LINK_SOURCE, LINK_OUTPUT_DIR
    LINK_SOURCE = source
    LINK_OUTPUT_DIR = output_path.parent
    text = source.read_text(encoding="utf-8")
    title = source.stem if source.name != "README.md" else "README"
    doc = configure_document(title, source)
    lines = text.splitlines()
    used_slugs: set[str] = set()
    bookmark_id = 1
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        if line.startswith("```"):
            language = line[3:].strip()
            i += 1
            code: list[str] = []
            while i < len(lines) and not lines[i].startswith("```"):
                code.append(lines[i])
                i += 1
            if i < len(lines):
                i += 1
            add_code_block(doc, code, language)
            continue

        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            level = len(heading.group(1))
            p = doc.add_paragraph(style=f"Heading {level}")
            base_slug = slugify(heading.group(2).strip()) or f"section-{bookmark_id}"
            slug = base_slug
            suffix = 2
            while slug in used_slugs:
                slug = f"{base_slug}-{suffix}"
                suffix += 1
            used_slugs.add(slug)
            add_bookmark(p, slug, bookmark_id)
            bookmark_id += 1
            add_inline(p, heading.group(2).strip())
            i += 1
            continue

        if re.match(r"^\s*---+\s*$", line):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(3)
            p.paragraph_format.space_after = Pt(3)
            add_rule(p)
            i += 1
            continue

        # 表格：当前行和下一行必须符合 GFM 表头/分隔行。
        if "|" in line and i + 1 < len(lines) and is_table_separator(lines[i + 1]):
            table_lines = [line]
            i += 1
            while i < len(lines) and lines[i].strip() and "|" in lines[i]:
                if is_table_separator(lines[i]):
                    i += 1
                    continue
                table_lines.append(lines[i])
                i += 1
            rows = [split_table_row(row) for row in table_lines]
            add_table(doc, rows)
            continue

        if line.startswith(">"):
            quote: list[str] = []
            while i < len(lines) and lines[i].startswith(">"):
                quote.append(re.sub(r"^>\s?", "", lines[i]))
                i += 1
            add_quote(doc, quote)
            continue

        bullet = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
        if bullet:
            level = len(bullet.group(1)) // 2
            add_list_item(doc, bullet.group(2), "• ", level)
            i += 1
            continue

        ordered = re.match(r"^(\s*)(\d+)[.)]\s+(.*)$", line)
        if ordered:
            level = len(ordered.group(1)) // 2
            add_list_item(doc, ordered.group(3), f"{ordered.group(2)}. ", level)
            i += 1
            continue

        # 普通段落：合并到空行/下一个块级结构前。
        para_lines = [line.strip()]
        i += 1
        while (
            i < len(lines)
            and lines[i].strip()
            and not BLOCK_PREFIX.match(lines[i])
            and not (
                "|" in lines[i]
                and i + 1 < len(lines)
                and is_table_separator(lines[i + 1])
            )
        ):
            para_lines.append(lines[i].strip())
            i += 1
        p = doc.add_paragraph()
        add_inline(p, " ".join(para_lines))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(output_path)


def main() -> None:
    missing = [str(p.relative_to(REPO_ROOT)) for p in INPUT_DOCS if not p.exists()]
    if missing:
        raise SystemExit("Markdown 源文件缺失：" + ", ".join(missing))
    for source in INPUT_DOCS:
        output = OUTPUT_DIR / f"{source.stem}.docx"
        build_docx(source, output)
        print(f"DOCX: {output.relative_to(REPO_ROOT)}")
    print(f"完成：{len(INPUT_DOCS)} 份 → {OUTPUT_DIR.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
