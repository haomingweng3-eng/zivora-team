"""Exercise generated offline pages in a disposable, disconnected browser."""
import pathlib
import re

from playwright.async_api import async_playwright
from work_agent_sdk import ToolError


async def review_page(html: str, *, interactive: bool = False, standalone: bool = False) -> list[dict]:
    errors, views = [], []
    async with async_playwright() as pw:
        options = {} if pathlib.Path(pw.chromium.executable_path).exists() else {"channel": "chrome"}
        browser = await pw.chromium.launch(chromium_sandbox=True, **options)
        try:
            context = await browser.new_context(offline=True, service_workers="block", accept_downloads=False)
            url = "https://preview.invalid/"
            # Local storage is part of offline files. Use a fresh, disconnected origin
            # for each viewport, never the desktop session or the Pages sandbox.
            sandbox = "sandbox allow-scripts" + (" allow-same-origin" if standalone else "")
            async def route(request):
                if request.request.url != url or request.request.resource_type != "document":
                    await request.abort()
                    return
                await request.fulfill(body=html, content_type="text/html; charset=utf-8", headers={
                    "Content-Security-Policy": sandbox + "; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; base-uri 'none'; form-action 'none'"
                })
            await context.route("**/*", route)
            for width, height in [(1200, 820), (390, 844)]:
                if standalone:
                    url = f"https://preview-{width}.invalid/"
                page = await context.new_page()
                page.set_default_timeout(4500)
                page.on("pageerror", lambda exc: errors.append(str(exc)[:180]))
                await page.add_init_script("""window.addEventListener('error',e=>{
                    if (e.message) window.__previewError={line:e.lineno, col:e.colno, message:e.message};
                });""")
                await page.set_viewport_size(dict(width=width, height=height))
                await page.goto(url)
                for step in range(2):
                    await page.wait_for_timeout(160)
                    state = await page.evaluate("""() => ({
                      text:document.body.innerText.slice(0,3000),
                      width:document.documentElement.scrollWidth,
                      tinyLabels:Array.from(document.querySelectorAll('svg text')).filter(el=>{
                        const box=el.getBoundingClientRect();
                        return box.width>0 && box.height>0 && box.height<8;
                      }).length
                    })""")
                    text = state["text"]
                    if state["tinyLabels"] >= 3:
                        errors.append(f"{width}px: SVG labels below 8px. Use a responsive viewBox and fewer ticks.")
                    if state["width"] > width + 2:
                        errors.append(f"{width}px viewport overflows to {state['width']}px")
                    if re.search(r'\b(?:NaN|Infinity|undefined)\b', text):
                        errors.append("Invalid rendered value: NaN, Infinity or undefined")
                    for match in re.finditer(r'(?:占比|占|构成比|比例为)\s*([0-9]+(?:\.[0-9]+)?)\s*%', text):
                        if float(match[1]) > 100:
                            errors.append(f"Impossible part-of-whole percentage: {match[0]}")
                    problem = await page.evaluate("window.__previewError")
                    if problem:
                        lines = html.splitlines()
                        index = problem['line'] - 1
                        pos = problem.get('col') or 1
                        line = lines[index] if 0 <= index < len(lines) else ""
                        errors.append(f"{problem['message']} near: {line[max(0,pos-110):pos+90]}")
                    views.append(dict(width=width, after_action=bool(step), text=text[:320]))
                    if step:
                        break
                    if standalone:
                        # A truncated script can parse cleanly and still never bind controls.
                        # Check delegated listeners as well as direct ones in the isolated tab.
                        cdp = await context.new_cdp_session(page)
                        try:
                            check = await cdp.send("Runtime.evaluate", {
                                "includeCommandLineAPI": True, "returnByValue": True,
                                "expression": """(() => {
                                  const controls = document.querySelectorAll('input[type=range],button:not([disabled])');
                                  if (!controls.length || !document.scripts.length ||
                                      !document.querySelector('tbody:empty,output:empty,input[type=range]')) return false;
                                  const nodes = new Set([window,document]);
                                  for (const control of document.querySelectorAll('input,button,select,textarea,form')) {
                                    for (let n=control; n && !nodes.has(n); n=n.parentElement) nodes.add(n);
                                  }
                                  return ![...nodes].some(n=>Object.keys(getEventListeners(n)).some(
                                    k=>/^(click|input|change|submit|key|pointer|mouse|touch)/.test(k)));
                                })()"""
                            })
                            if check["result"].get("value") is True:
                                errors.append("No input or action handlers are bound. Check script completeness and initialization.")
                                break
                        finally:
                            await cdp.detach()
                        field = page.locator('input:is([type=range],[type=number],[type=text]):visible:enabled:not([readonly])').first
                        if await field.count():
                            if await field.get_attribute('type') == 'text':
                                await field.fill('Preview')
                            else:
                                await field.press('ArrowUp')
                            await field.press('Tab')
                    if interactive:
                        controls = page.locator(
                            "button:visible, input:visible, select:visible, textarea:visible, "
                            "[role=button]:visible, [tabindex]:visible, summary:visible, canvas:visible, [onclick]:visible"
                        )
                        if not await controls.count():
                            errors.append("No visible interactive controls. Check render(), early returns and empty containers.")
                            break
                        choice = page.locator("input[type=radio]:visible:enabled, input[type=checkbox]:visible:enabled").first
                        if await choice.count():
                            await choice.check()
                            await page.wait_for_timeout(80)
                    button = page.locator('button:visible:enabled:not([aria-pressed=true]):not([aria-selected=true])').first
                    if await button.count():
                        await button.click()
                    elif not interactive and not standalone:
                        break
                await page.close()
        finally:
            await browser.close()
    if errors:
        raise ToolError("Not published. Fix and retry: " + " | ".join(dict.fromkeys(errors))[:600], code="preview_failed")
    return views
