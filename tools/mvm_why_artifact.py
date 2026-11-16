#!/usr/bin/env python3
"""Package the generated why page and its match reports as a mobile-first artifact.

The why page (``tools/mvm_why.py``) stays the source of truth; this script only
re-wraps its output for publishing as a claude.ai Artifact:

* drops the document skeleton (the Artifact host adds its own),
* replaces the stylesheet with a theme-aware, phone-first one (light, dark and
  the viewer's explicit theme choice; safe-area side gutters),
* adds a sticky section menu, shows each chart's narrow (phone) variant below
  700 px at full width, puts the wide variant and each table in its own
  sideways scroller (with a hint when the wide chart is wider than the screen),
  and gives tap targets room,
* copies the match reports with a doctype and viewport so they render in
  standards mode as supporting pages.

Usage::

    python3 tools/mvm_why_artifact.py --page logs/why/mvm-why.html \
        --reports logs/why/reports --out logs/why-artifact
    python3 tools/mvm_why_artifact.py --self-test
"""

import argparse
import pathlib
import re
import shutil

SECTIONS = [  # (selector attribute, anchor id, menu label)
    ('data-section="summary"', 'summary', 'Summary'),
    ('data-section="turn"', 'turn', 'A turn'),
    ('data-section="stories"', 'stories', 'Two games'),
    ('data-section="models"', 'models', 'What they do'),
    ('data-section="reasons"', 'reasons', 'Reasons'),
    ('data-question="v4"', 'why-v4', 'Why Sol wins'),
    ('data-question="peace"', 'why-peace', 'Why peace drew'),
    ('data-section="limits"', 'limits', 'Limits'),
]

CSS = """
:root{
  --page:#fbfcfd;--surface:#f1f4f8;--ink:#152335;--muted:#4a5a6c;--rule:#d5dde7;--link:#144b88;
  --chart-main:#004b8d;--chart-muted:#526477;--chart-band:#657d98;--chart-alt:#8b3150;--chart-third:#4e5b00;
  --display:"Space Grotesk",system-ui,sans-serif;--body:Inter,system-ui,sans-serif;--mono:"JetBrains Mono",ui-monospace,monospace;
}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
  --page:#111a25;--surface:#182434;--ink:#edf3fa;--muted:#b6c7da;--rule:#2c3b4e;--link:#9bcaff;
  --chart-main:#a4d1ff;--chart-muted:#b6c7da;--chart-band:#8fa9c5;--chart-alt:#ffb4cb;--chart-third:#d4e783;color-scheme:dark}}
:root[data-theme="dark"]{
  --page:#111a25;--surface:#182434;--ink:#edf3fa;--muted:#b6c7da;--rule:#2c3b4e;--link:#9bcaff;
  --chart-main:#a4d1ff;--chart-muted:#b6c7da;--chart-band:#8fa9c5;--chart-alt:#ffb4cb;--chart-third:#d4e783;color-scheme:dark}
body{background:var(--page);color:var(--ink);font:1.0625rem/1.6 var(--body);-webkit-text-size-adjust:100%}
body::before{content:"";position:fixed;inset:0 0 auto;height:env(safe-area-inset-top,0px);z-index:10;background:var(--page)}
main{box-sizing:border-box;max-width:52rem;margin:0 auto;padding-block:.5rem 3rem;
  padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}
h1,h2,h3{font-family:var(--display);line-height:1.2;text-wrap:balance}
h1{font-size:clamp(1.7rem,6vw,2.4rem);margin:1rem 0 .5rem}
h2{font-size:clamp(1.35rem,4.6vw,1.75rem);margin:2.2rem 0 .6rem}
h3{font-size:1.15rem;margin:1.6rem 0 .4rem}
p,li{max-width:68ch}
a{color:var(--link);text-underline-offset:.15em}
section{scroll-margin-top:calc(3.5rem + env(safe-area-inset-top,0px))}
article,section{overflow-wrap:anywhere}
article{border-block-start:1px solid var(--rule);padding:1rem 0}
.why-nav{position:sticky;top:env(safe-area-inset-top,0px);z-index:5;background:var(--page);border-bottom:1px solid var(--rule);
  margin-left:calc(-1*max(16px,env(safe-area-inset-left,0px)));margin-right:calc(-1*max(16px,env(safe-area-inset-right,0px)))}
.why-nav ol{display:flex;gap:.4rem;overflow-x:auto;list-style:none;margin:0;
  padding:.5rem max(16px,env(safe-area-inset-right,0px)) .5rem max(16px,env(safe-area-inset-left,0px));scrollbar-width:none}
.why-nav ol::-webkit-scrollbar{display:none}
.why-nav a{display:inline-flex;align-items:center;min-height:36px;padding:0 .8rem;border:1px solid var(--rule);border-radius:999px;
  white-space:nowrap;text-decoration:none;color:var(--ink);font:500 .9rem var(--body);background:var(--surface)}
.why-nav a:focus-visible,summary:focus-visible{outline:2px solid var(--link);outline-offset:2px}
figure{margin:1.5rem 0;min-width:0}
figcaption{font:500 .95rem/1.5 var(--body);margin-bottom:.25rem}
.chart-legend{color:var(--muted);font-size:.9rem;margin-bottom:.4rem}
.chart-scroll{overflow-x:auto;-webkit-overflow-scrolling:touch;border:1px solid var(--rule);border-radius:6px;background:var(--page)}
.chart-scroll svg{display:block;min-width:850px}
svg{width:100%;height:auto}
svg[data-variant="narrow"]{display:none;max-width:32rem;min-width:0}
.swipe-hint{display:none;color:var(--muted);font-size:.85rem;margin:.2rem 0 .4rem}
@media (max-width:899px){.chart-wide .swipe-hint{display:block}}
@media (max-width:699px){.chart-wide{display:none}svg[data-variant="narrow"]{display:block}}
.table-scroll{overflow-x:auto;-webkit-overflow-scrolling:touch;max-width:100%}
table{border-collapse:collapse;font-size:.9rem;font-variant-numeric:tabular-nums;width:100%}
th,td{border:1px solid var(--rule);padding:.35rem .45rem;text-align:left;vertical-align:top}
th{background:var(--surface);font-weight:600}
details{max-width:100%;margin:.5rem 0}
summary{cursor:pointer;min-height:44px;display:flex;align-items:center;color:var(--link);font-weight:500}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:.85rem/1.5 var(--mono);background:var(--surface);padding:.75rem;border-radius:6px}
.turn-loop{display:flex;flex-wrap:wrap;gap:.5rem}
.turn-loop span{border:1px solid var(--rule);border-radius:6px;padding:.4rem .6rem;background:var(--surface)}
@media (max-width:700px){
  .turn-loop{flex-direction:column;align-items:stretch}
  table{width:max-content;min-width:100%}
  td,th{max-width:16rem}
}
@media (prefers-reduced-motion:no-preference){html{scroll-behavior:smooth}}
"""

HEAD = ('<title>{title}</title>\n<meta name="claude:viewport-fit-sides" content="cover">\n'
        '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600'
        '&family=Space+Grotesk:wght@500;600&family=JetBrains+Mono:wght@400;500&display=swap">\n'
        '<style>{css}</style>\n')


def package_page(page):
    """Return the artifact body for a generated why page.

    Args:
        page: The full HTML document written by ``tools/mvm_why.py``.

    Returns:
        HTML without a document skeleton, with the mobile stylesheet, the section
        menu, and scroll wrappers around charts and tables.

    Raises:
        ValueError: If the page lacks a title, a main element or a section anchor.
    """
    title = re.search(r'<title>(.*?)</title>', page, re.S)
    body = re.search(r'<body>(.*)</body>', page, re.S)
    if not title or not body or '<main>' not in body.group(1):
        raise ValueError('not a why page: title, body or main missing')
    out = body.group(1)
    links = []
    for attr, ident, label in SECTIONS:
        if attr not in out:
            raise ValueError(f'section {attr} missing')
        out = out.replace('<section ' + attr, f'<section id="{ident}" ' + attr, 1)
        links.append(f'<li><a href="#{ident}">{label}</a></li>')
    nav = '<nav class="why-nav" aria-label="Sections"><ol>' + ''.join(links) + '</ol></nav>'
    out = re.sub(r'(<main>\s*<h1>.*?</h1>)', lambda m: m.group(1) + nav, out, count=1, flags=re.S)
    hint = '<p class="swipe-hint">Swipe sideways to see the whole chart.</p>'
    # Narrow (phone) variants stay as they are; only wide charts get the hint and scroller.
    out = re.sub(r'(<svg\b(?![^>]*data-variant="narrow").*?</svg>)',
                 lambda m: '<div class="chart-wide">' + hint + '<div class="chart-scroll">' + m.group(1) + '</div></div>',
                 out, flags=re.S)
    out = re.sub(r'(<table\b.*?</table>)', r'<div class="table-scroll">\1</div>', out, flags=re.S)
    return HEAD.format(title=title.group(1), css=CSS) + out


def package_report(report):
    """Give a match report a doctype and viewport so it renders as its own page.

    Args:
        report: A match report written by ``tools/mvm_report.py``.

    Returns:
        The report with a standards-mode prologue.
    """
    if report.lstrip().lower().startswith('<!doctype'):
        return report
    return ('<!doctype html>\n<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">\n'
            + report)


def build(page_path, reports_dir, out_dir):
    """Write ``index.html`` and ``reports/*.html`` for publishing.

    Args:
        page_path: Path to the generated why page.
        reports_dir: Directory holding the match reports the page links to.
        out_dir: Output directory; recreated on each run.

    Returns:
        The number of report files written.

    Raises:
        FileNotFoundError: If the page links a report that does not exist.
    """
    page = pathlib.Path(page_path).read_text()
    out = pathlib.Path(out_dir)
    if out.exists():
        shutil.rmtree(out)
    (out / 'reports').mkdir(parents=True)
    (out / 'index.html').write_text(package_page(page))
    linked = sorted(set(re.findall(r'href="reports/([^"#]+)', page)))
    for name in linked:
        source = pathlib.Path(reports_dir) / name
        if not source.exists():
            raise FileNotFoundError(f'linked report missing: {source}')
        (out / 'reports' / name).write_text(package_report(source.read_text()))
    return len(linked)


def self_test():
    """Check the packaging on a tiny page; prints MVM-WHY-ARTIFACT PASS."""
    sections = ''.join(f'<section {attr}><h2>x</h2></section>' for attr, _, _ in SECTIONS)
    page = ('<!doctype html><html><head><title>T</title><style>x{}</style></head><body><main><h1>T</h1>'
            + sections + '<figure class="chart"><svg viewBox="0 0 1 1"></svg><table><tr><td>1</td></tr></table></figure>'
            '<figure class="chart"><svg id="c" data-variant="wide" viewBox="0 0 2 1"></svg>'
            '<svg id="c-narrow" data-variant="narrow" viewBox="0 0 1 1"></svg></figure>'
            '</main></body></html>')
    body = package_page(page)
    assert '<!doctype' not in body and '<html' not in body and '<body' not in body
    assert body.startswith('<title>T</title>') and 'claude:viewport-fit-sides' in body
    assert body.count('class="why-nav"') == 1 and 'id="why-peace"' in body
    assert '<div class="chart-scroll"><svg' in body and '<div class="table-scroll"><table' in body
    # Wide charts (and charts without a variant) get the hint and scroller; narrow ones do not.
    assert body.count('class="swipe-hint"') == body.count('class="chart-scroll"') == body.count('class="chart-wide"') == 2
    assert '<div class="chart-scroll"><svg id="c" data-variant="wide"' in body
    assert '</div></div><svg id="c-narrow" data-variant="narrow"' in body
    assert '@media (max-width:699px){.chart-wide{display:none}svg[data-variant="narrow"]{display:block}}' in body
    assert 'svg[data-variant="narrow"]{display:none;max-width:32rem;min-width:0}' in body
    assert ':root[data-theme="dark"]' in body and ':root:not([data-theme="light"])' in body
    assert package_report('<meta charset="utf-8">x').startswith('<!doctype html>')
    try:
        package_page('<title>T</title><body><main></main></body>')
        raise AssertionError('missing sections accepted')
    except ValueError:
        pass
    print('MVM-WHY-ARTIFACT PASS')


def main():
    """Parse arguments and build or self-test."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--page')
    ap.add_argument('--reports')
    ap.add_argument('--out')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        self_test()
        return
    n = build(a.page, a.reports, a.out)
    print(f'MVM-WHY-ARTIFACT built {a.out}/index.html with {n} reports')


if __name__ == '__main__':
    main()
