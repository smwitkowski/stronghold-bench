"""Browser checks for the why page and match report deep links (requires Playwright)."""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright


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
            tab.goto(url)
            for width in (1280, 390):
                tab.set_viewport_size({"width": width, "height": 900})
                shot = shots / f"page-{width}.png"
                tab.screenshot(path=str(shot), full_page=True)
                print(f"SCREENSHOT {shot}")
                if width == 390:
                    print(f"SCROLLWIDTH-390 {tab.evaluate('document.documentElement.scrollWidth')}")
            print(f"CONSOLE-ERRORS {len(errors)}")
            for error in errors:
                print(error)
        browser.close()


if __name__ == "__main__":
    main()
