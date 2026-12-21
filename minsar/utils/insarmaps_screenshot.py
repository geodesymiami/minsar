#!/usr/bin/env python3
"""Save insarmaps views as JPG/PNG with headless Chromium (playwright)."""
import argparse
import asyncio
import sys

EPILOG = """Setup (once):
  python -m venv $SCRATCHDIR/pw_venv
  $SCRATCHDIR/pw_venv/bin/pip install playwright
  PLAYWRIGHT_BROWSERS_PATH=$SCRATCHDIR/pw_browsers $SCRATCHDIR/pw_venv/bin/playwright install chromium
Run with $SCRATCHDIR/pw_venv/bin/python and PLAYWRIGHT_BROWSERS_PATH=$SCRATCHDIR/pw_browsers.

Examples:
  insarmaps_screenshot.py 'http://149.165.153.50/start/-8.24/117.97/14?startDataset=NAME' out.jpg
  insarmaps_screenshot.py --wait 40 URL1 a.jpg URL2 b.jpg
"""


def parse_args():
    p = argparse.ArgumentParser(
        description="Screenshot insarmaps URLs. code.highcharts.com is redirected to jsdelivr "
                    "(some HPC nodes get HTTP 403 from it, which stops datasets from loading).",
        epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("pairs", nargs="+", metavar="URL OUT", help="URL and output file, repeated")
    p.add_argument("--wait", type=int, default=30, help="seconds to wait after page load (default: 30)")
    p.add_argument("--size", default="1400x900", help="viewport WIDTHxHEIGHT (default: 1400x900)")
    a = p.parse_args()
    if len(a.pairs) % 2:
        p.error("give URL OUT pairs")
    return a


async def redirect_highcharts(route):
    path = route.request.url.split("code.highcharts.com/")[1].replace("stock/", "")
    await route.continue_(url="https://cdn.jsdelivr.net/npm/highcharts@11/" + path)


async def main(a):
    from playwright.async_api import async_playwright
    width, height = (int(v) for v in a.size.split("x"))
    async with async_playwright() as p:
        browser = await p.chromium.launch(args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader",
                                                "--ignore-gpu-blocklist"])
        for url, out in zip(a.pairs[::2], a.pairs[1::2]):
            page = await browser.new_page(viewport={"width": width, "height": height})
            await page.route("https://code.highcharts.com/**", redirect_highcharts)
            await page.goto(url, timeout=90000)
            await page.wait_for_timeout(a.wait * 1000)
            kw = {"type": "jpeg", "quality": 85} if out.lower().endswith((".jpg", ".jpeg")) else {}
            await page.screenshot(path=out, **kw)
            await page.close()
            print(out)
        await browser.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main(parse_args())))
