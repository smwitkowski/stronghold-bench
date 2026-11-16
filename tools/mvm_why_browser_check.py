"""Browser checks for the why page and match report deep links (requires Playwright)."""
import argparse
from pathlib import Path
import json

from playwright.sync_api import sync_playwright


# Read rendered SVG colours, not CSS variable declarations. Ignore invisible
# strokes and transparent fills; these do not convey chart information.
CONTRAST_SCRIPT = r"""() => {
    function rgba(value) {
        const match = value.match(/^rgba?\(\s*([\d.]+)[, ]+\s*([\d.]+)[, ]+\s*([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)$/);
        if (!match) return null;
        let alpha = match[4] === undefined ? 1 : parseFloat(match[4]);
        if (match[4] && match[4].endsWith('%')) alpha /= 100;
        return [Number(match[1]), Number(match[2]), Number(match[3]), alpha];
    }
    function composite(fg, bg) {
        return fg.slice(0, 3).map((v, i) => v * fg[3] + bg[i] * (1 - fg[3])).concat(1);
    }
    function luminance(color) {
        const c = color.slice(0, 3).map(v => {
            v /= 255;
            return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126*c[0] + 0.7152*c[1] + 0.0722*c[2];
    }
    let bg = [255, 255, 255, 1];
    for (const element of [document.documentElement, document.body]) {
        const color = rgba(getComputedStyle(element).backgroundColor);
        if (color) bg = composite(color, bg);
    }
    const ratios = [];
    for (const svg of document.querySelectorAll('svg')) {
        for (const el of svg.querySelectorAll('*')) {
            const style = getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden') continue;
            const colors = [];
            if (el.matches('text, tspan')) colors.push(style.fill);
            if (el.matches('path, line, polyline, polygon, circle, rect, ellipse')) colors.push(style.stroke);
            for (const value of colors) {
                const color = rgba(value);
                if (!color || color[3] === 0) continue;
                const l1 = luminance(composite(color, bg)), l2 = luminance(bg);
                ratios.push((Math.max(l1,l2)+0.05)/(Math.min(l1,l2)+0.05));
            }
        }
    }
    return ratios.length ? Math.min(...ratios) : null;
}"""


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    report = sub.add_parser("report")
    report.add_argument("file", type=Path)
    report.add_argument("--tick", type=int, required=True)
    page = sub.add_parser("page")
    page.add_argument("file", type=Path)
    args = parser.parse_args()
    shots = Path("logs/why-local/shots")
    shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        tab = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        tab.on("pageerror", lambda error: errors.append(str(error)))
        tab.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
        url = args.file.resolve().as_uri()
        if args.command == "report":
            tab.goto(f"{url}#t={args.tick}")
            clock = tab.locator("#clock").inner_text()
            print(f"CLOCK {clock.split()[1]}")
            shot = shots / "report.png"
            tab.screenshot(path=str(shot), full_page=True)
            print(f"SCREENSHOT {shot}")
        else:
            external = []
            tab.on("request", lambda request: external.append(request.url)
                   if not request.url.startswith(("file:", "data:")) else None)
            for scheme in ("light", "dark"):
                tab.emulate_media(color_scheme=scheme)
                tab.goto(url)
                for width in (1280, 390):
                    tab.set_viewport_size({"width": width, "height": 900})
                    shot = shots / f"page-{width}-{scheme}.png"
                    tab.screenshot(path=str(shot), full_page=True)
                    print(f"SCREENSHOT {shot}")
                    if width == 390:
                        scrollwidth = tab.evaluate('document.documentElement.scrollWidth')
                        print(f"SCROLLWIDTH-390 {scrollwidth}")
                        if scrollwidth > width:
                            errors.append(f"page overflows at {width}px: {scrollwidth}px")
                        minimum = tab.evaluate("""() => {
                            const sizes = [...document.querySelectorAll('figure.chart svg text')]
                                .filter(el => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden')
                                .map(el => parseFloat(getComputedStyle(el).fontSize) * Math.hypot(el.getScreenCTM().a, el.getScreenCTM().b));
                            return sizes.length ? Math.min(...sizes) : null;
                        }""")
                        print(f"MIN-CHART-TEXT-390 {minimum:.2f}" if minimum is not None else "MIN-CHART-TEXT-390 bad")
                        if minimum is None or minimum < 14:
                            errors.append(f"chart text too small at 390px: {minimum}")
                contrast = tab.evaluate(CONTRAST_SCRIPT)
                print(f"CONTRAST-MIN {scheme} {contrast:.2f}" if contrast is not None
                      else f"CONTRAST-MIN {scheme} bad")
            print(f"CONSOLE-ERRORS {len(errors)}")
            for error in errors:
                print(error)
            print(f"REQUESTS-EXTERNAL {len(external)}")
            for request in external:
                print(request)
            rounded = tab.locator('[data-n][title]').all()
            hover_ok = False
            data = json.loads(tab.locator('#why-data').text_content())
            for number in rounded:
                if not number.is_visible():
                    continue
                key = number.get_attribute('data-n')
                title = number.get_attribute('title')
                if key in data and number.inner_text().strip() != str(data[key]):
                    number.hover()
                    hover_ok = title == str(data[key])
                    break
            print(f"HOVER-EXACT {'ok' if hover_ok else 'bad'}")
            evidence = tab.locator('details').filter(has=tab.locator('summary', has_text='Show all'))
            show_ok = False
            for detail in evidence.all():
                links = detail.locator('a')
                if links.count() and not links.first.is_visible():
                    detail.locator('summary').first.click()
                    show_ok = links.first.is_visible()
                    break
            print(f"SHOW-ALL {'ok' if show_ok else 'bad'}")
        browser.close()
        if errors:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
