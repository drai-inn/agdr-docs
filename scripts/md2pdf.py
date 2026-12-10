"""Convert each MkDocs markdown page to its own PDF via headless Chrome.

The PDFs mirror the docs/ folder layout, and links between pages point at
the matching PDFs. Pages are A4 portrait and use the look of the AGDR
kaitiaki information leaflet: the kākāpō hexagon banner, leaflet colours
and fonts, and a footer of partner logos at the bottom of every page. The graphics
live in scripts/pdf_assets/.

Requirements: Google Chrome, plus
    pip install markdown pymdown-extensions pyyaml

Usage (from the repository root):
    python scripts/md2pdf.py                 # docs/ -> pdf/
    python scripts/md2pdf.py <docs_dir> <out_dir>
"""
import base64
import html
import pathlib
import re
import subprocess
import sys
import tempfile

import markdown
import yaml

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = pathlib.Path(__file__).resolve().parent / "pdf_assets"
SITE_NAME = "Aotearoa Genomic Data Repository"

# Colours taken from the kaitiaki leaflet (January 2026).
INK = "#080606"         # body text
PURPLE = "#42346e"      # section headings
GREEN = "#4b793d"       # title, hexagon
CYAN = "#00aeef"        # links
SLATE = "#535b84"       # hexagon
TEAL = "#537374"        # hexagon
MIST = "#dfe3e1"        # hexagon
SAND = "#cfc6b1"        # hexagon
BULLET = "#8c9b9d"      # list markers

# Page margins (mm). The page itself has no side margins, and the first page
# no top margin, so the banner art can sit against the page edges as on the
# leaflet; the side margins are padding on the content instead. The bottom
# margin holds the logo footer.
M_TOP, M_SIDE, M_BOTTOM = 16, 16, 30
FOOTER_H = 22  # height of the logo footer strip (mm)
ART_SCALE = 0.32  # leaflet points -> mm for the banner art (1pt = 0.353mm)

CSS = f"""
@page {{ size: A4 portrait; margin: {M_TOP}mm 0 {M_BOTTOM}mm 0;
         @bottom-center {{ content: ""; background: url("{{footer}}") center 4mm / 210mm {FOOTER_H}mm no-repeat; }} }}
@page :first {{ margin-top: 0; }}
html {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
body {{ font-family: Arial, "Helvetica Neue", Helvetica, sans-serif; font-size: 10pt;
       line-height: 1.5; color: {INK}; margin: 0; }}

main, .online {{ padding: 0 {M_SIDE}mm; }}
.masthead {{ position: relative; min-height: {140 * ART_SCALE + 4:.1f}mm; box-sizing: border-box;
            padding: {M_TOP + 9}mm {M_SIDE}mm 0 {165 * ART_SCALE + 5:.1f}mm; margin-bottom: 6mm; }}
.masthead .art-left {{ position: absolute; top: 0; left: 0;
                      width: {165 * ART_SCALE:.1f}mm; height: {140 * ART_SCALE:.1f}mm; }}
.masthead .art-right {{ position: absolute; top: 0; right: 0;
                       width: {139 * ART_SCALE:.1f}mm; height: {65 * ART_SCALE:.1f}mm; }}
.masthead .kicker, .masthead h1 {{ font-family: "Arial Black", Arial, sans-serif;
                                  font-weight: 900; line-height: 1.15; margin: 0; }}
.masthead .kicker {{ font-size: 15pt; color: {INK}; }}
.masthead h1 {{ font-size: 21pt; color: {GREEN}; border: 0; padding: 0; }}

h1, h2, h3, h4 {{ color: {PURPLE}; font-weight: bold; line-height: 1.25;
                 page-break-after: avoid; break-after: avoid; }}
h1 {{ font-size: 15pt; }}
h2 {{ font-size: 13pt; margin: 1.3em 0 0.4em; }}
h3 {{ font-size: 11pt; margin: 1.1em 0 0.3em; }}
h4 {{ font-size: 10pt; }}
p {{ margin: 0 0 0.7em; }}
a {{ color: {CYAN}; text-decoration: none; }}
ins {{ text-decoration: none; }}
strong {{ color: {INK}; }}
ul, ol {{ padding-left: 1.4em; }}
li {{ margin: 0.15em 0; }}
li::marker {{ color: {BULLET}; }}
ol > li::marker {{ color: {PURPLE}; font-weight: bold; }}
img {{ max-width: 100%; height: auto; display: block; margin: 0.6em 0;
      page-break-inside: avoid; break-inside: avoid; }}
table {{ border-collapse: collapse; margin: 0.8em 0; width: 100%; font-size: 9pt; background: #fff; }}
th, td {{ border: 1px solid {MIST}; padding: 4px 8px; text-align: left; vertical-align: top; }}
th {{ background: {PURPLE}; color: #fff; }}
tr {{ page-break-inside: avoid; break-inside: avoid; }}
code {{ background: #fff; border: 1px solid {MIST}; padding: 0 4px; border-radius: 3px; font-size: 8.5pt; }}
pre {{ background: #fff; border: 1px solid {MIST}; padding: 8px; border-radius: 4px; white-space: pre-wrap; }}
pre code {{ border: 0; padding: 0; }}
blockquote {{ border-left: 3px solid {BULLET}; margin-left: 0; padding-left: 12px; color: #444; }}
.admonition, details {{ border-left: 4px solid {GREEN}; background: #fff;
                       padding: 6px 12px; margin: 0.8em 0; border-radius: 3px; }}
.admonition-title, summary {{ font-weight: bold; color: {GREEN}; margin: 0.2em 0; }}
.admonition.warning, .admonition.caution {{ border-color: #d9822b; }}
.admonition.warning .admonition-title, .admonition.caution .admonition-title {{ color: #b8661b; }}
.admonition.danger, .admonition.error {{ border-color: #c23030; }}
.admonition.danger .admonition-title, .admonition.error .admonition-title {{ color: #c23030; }}
.headerlink {{ display: none; }}

.online {{ margin-top: 8mm; font-size: 8pt; color: #444; }}
"""


def hexagon(points, colour, opacity=0.65):
    pts = " ".join(f"{x},{y}" for x, y in points)
    return f'<polygon points="{pts}" fill="{colour}" fill-opacity="{opacity}"/>'


def banner_art():
    """The leaflet's top-left and top-right hexagon art (leaflet coordinates, in points)."""
    kakapo = (ASSETS / "kakapo.png").as_uri()
    left = (
        '<svg class="art-left" viewBox="0 0 165 140" xmlns="http://www.w3.org/2000/svg">'
        + hexagon([(4.5, -19.2), (-55.8, -19.2), (-86, 33), (-55.8, 85.2), (4.5, 85.2), (34.7, 33)], TEAL)
        + hexagon([(163, -21.3), (132.6, 31.4), (36.7, 31.4), (6.3, -21.3), (36.7, -74), (132.6, -74)], GREEN)
        + f'<image href="{kakapo}" x="7" y="34" width="157" height="106" preserveAspectRatio="none"/>'
        + "</svg>"
    )
    right = (
        '<svg class="art-right" viewBox="703 0 139 65" xmlns="http://www.w3.org/2000/svg">'
        + hexagon([(741, 0), (716.3, 0), (703.9, 21.4), (716.3, 42.8), (741, 42.8), (753.4, 21.4)], SLATE)
        + hexagon([(779.1, 21.6), (754.4, 21.6), (742, 43), (754.4, 64.4), (779.1, 64.4), (791.4, 43)], TEAL)
        + hexagon([(817, 0), (792.3, 0), (779.9, 21.4), (792.3, 42.8), (817, 42.8), (829.4, 21.4)], MIST, 1)
        + hexagon([(854.9, 64.8), (830.2, 64.8), (817.8, 43.4), (830.2, 22), (854.9, 22), (867.2, 43.4)], SAND)
        + "</svg>"
    )
    return left + right


def footer_strip():
    """The partner logos as one SVG (a data URI), 210mm wide to match the page.

    It is drawn in the page's bottom margin, so it sits in the same place on
    every page whatever the length of the text. The logos are spread across
    the text width, with a thin rule above them.
    """
    logos = [  # file, height in mm (REANNZ's image has extra white space round it)
        ("logo_genomics_aotearoa.png", 9),
        ("logo_university_of_auckland.png", 8),
        ("logo_university_of_otago.png", 10),
        ("logo_reannz.png", 13),
    ]
    sizes = []
    for name, h in logos:
        data = (ASSETS / name).read_bytes()
        w_px, h_px = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        sizes.append((data, h * w_px / h_px, h))
    left, right, mid = M_SIDE, 210 - M_SIDE, 3 + (FOOTER_H - 3) / 2
    gap = (right - left - sum(w for _, w, _ in sizes)) / (len(sizes) - 1)
    parts, x = [], left
    for data, w, h in sizes:
        uri = "data:image/png;base64," + base64.b64encode(data).decode()
        parts.append(f'<image href="{uri}" x="{x:.2f}" y="{mid - h / 2:.2f}" width="{w:.2f}" height="{h}"/>')
        x += w + gap
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 210 {FOOTER_H}">'
           f'<line x1="{left}" y1="1" x2="{right}" y2="1" stroke="{MIST}" stroke-width="0.3"/>'
           + "".join(parts) + "</svg>")
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def online_line(online_url):
    return (f'<div class="online">Online version: '
            f'<a href="{online_url}">{online_url}</a></div>')


EXTENSIONS = [
    "abbr", "admonition", "attr_list", "footnotes", "tables", "md_in_html",
    "toc", "pymdownx.details", "pymdownx.superfences", "pymdownx.highlight",
    "pymdownx.inlinehilite", "pymdownx.tabbed",
]
EXT_CONFIG = {"pymdownx.tabbed": {"alternate_style": True},
              "pymdownx.highlight": {"use_pygments": False}}

FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
MD_LINK = re.compile(r'href="(?!https?:|mailto:)([^"#]+)\.md(#[^"]*)?"')
FIRST_H1 = re.compile(r"<h1[^>]*>(.*?)</h1>\s*", re.S)


def humanise(name):
    return name.replace("_", " ").strip().capitalize()


def site_url():
    m = re.search(r"^site_url:\s*(\S+)", (ROOT / "mkdocs.yml").read_text(), re.M)
    return (m.group(1).rstrip("/") + "/") if m else ""


def convert(md_path, docs_dir, out_dir, tmp, base_url, css):
    text = md_path.read_text(encoding="utf-8")
    meta = {}
    m = FRONT_MATTER.match(text)
    if m:
        meta = yaml.safe_load(m.group(1)) or {}
        text = text[m.end():]

    body = markdown.markdown(text, extensions=EXTENSIONS, extension_configs=EXT_CONFIG)
    # Links to other pages point at their PDFs, which sit at the same relative path.
    body = MD_LINK.sub(lambda mm: f'href="{mm.group(1)}.pdf{mm.group(2) or ""}"', body)

    # As in MkDocs, the page's own H1 is its heading, else the front-matter title,
    # else the file name. The heading moves into the banner.
    title = str(meta.get("title") or "").strip() or humanise(md_path.stem)
    h1 = FIRST_H1.search(body)
    if h1 and re.search(r"^# ", text, re.M):
        title = html.unescape(re.sub(r"<[^>]+>", "", h1.group(1))).strip()
        body = body[:h1.start()] + body[h1.end():]
    # The banner already shows "Aotearoa Genomic Data Repository:" in black, so
    # don't repeat it in the green title. For example the Introduction's heading
    # "Aotearoa Genomic Data Repository: general information for users" becomes
    # "General information for users", and the home page's heading, which is
    # only the name, becomes "Documentation".
    if title.startswith(SITE_NAME):
        rest = title[len(SITE_NAME):].lstrip(" :–-").strip()
        title = (rest[0].upper() + rest[1:]) if rest else "Documentation"

    rel = md_path.relative_to(docs_dir).with_suffix("")
    online = base_url if rel.as_posix() == "index" else f"{base_url}{rel.as_posix()}/"

    masthead = (f'<header class="masthead">{banner_art()}'
                f'<div class="kicker">{SITE_NAME}:</div>'
                f"<h1>{html.escape(title)}</h1></header>")

    base = md_path.parent.resolve().as_uri() + "/"
    doc = (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
           f'<base href="{base}"><title>{html.escape(title)}</title>'
           f"<style>{css}</style></head><body>{masthead}<main>{body}</main>"
           f"{online_line(online)}</body></html>")

    html_file = tmp / (str(rel).replace("/", "__") + ".html")
    html_file.write_text(doc, encoding="utf-8")
    pdf_file = out_dir / rel.with_suffix(".pdf")
    pdf_file.parent.mkdir(parents=True, exist_ok=True)

    subprocess.run(
        [CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
         "--allow-file-access-from-files", f"--print-to-pdf={pdf_file}",
         html_file.as_uri()],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    return pdf_file


def main():
    docs_dir = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "docs").resolve()
    out_dir = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else ROOT / "pdf").resolve()
    base_url = site_url()
    css = CSS.replace("{footer}", footer_strip())
    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        pages = sorted(docs_dir.rglob("*.md"))
        for p in pages:
            print(convert(p, docs_dir, out_dir, tmp, base_url, css).relative_to(out_dir))
        print(f"{len(pages)} pages converted")


if __name__ == "__main__":
    main()
