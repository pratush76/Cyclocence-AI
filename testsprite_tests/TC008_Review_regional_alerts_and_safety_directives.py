import asyncio
import re
from playwright import async_api
from playwright.async_api import expect

async def run_test():
    pw = None
    browser = None
    context = None

    try:
        # Start a Playwright session in asynchronous mode
        pw = await async_api.async_playwright().start()

        # Launch a Chromium browser in headless mode with custom arguments
        browser = await pw.chromium.launch(
            headless=True,
            args=[
                "--window-size=1280,720",
                "--disable-dev-shm-usage",
                "--ipc=host",
                "--single-process"
            ],
        )

        # Create a new browser context (like an incognito window)
        context = await browser.new_context()
        # Wider default timeout to match the agent's DOM-stability budget;
        # auto-waiting Playwright APIs (expect, locator.wait_for) inherit this.
        context.set_default_timeout(15000)

        # Open a new page in the browser context
        page = await context.new_page()

        # Interact with the page elements to simulate user flow
        # -> navigate
        await page.goto("http://localhost:5173/")
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass
        
        # -> Open the Alerts page by navigating to the /alerts path and check for regional severity information and safety directives.
        await page.goto("http://localhost:5173/alerts")
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass
        
        # -> Scroll the 'Active Alerts & Warnings' page to reveal regional sections and confirm 'Safety Directives' and severity labels such as 'CRITICAL' are present and readable.
        await page.mouse.wheel(0, 300)
        
        # --> Assertions to verify final state
        
        # --> Regional severity information is visible on the Alerts page (e.g., Odisha Coast shows a severity label).
        await page.locator("xpath=/html/body/div/div/div/main/div[2]/section[1]/div[2]/div[1]/div[1]/span").nth(0).scroll_into_view_if_needed()
        # Assert-outcome: passed
        # Assert: A regional severity/icon element (cyclone) is visible in a regional section.
        await expect(page.locator("xpath=/html/body/div/div/div/main/div[2]/section[1]/div[2]/div[1]/div[1]/span").nth(0)).to_be_visible(timeout=15000), "A regional severity/icon element (cyclone) is visible in a regional section."
        
        # --> Safety directives are displayed for the regional sections (e.g., Immediate Evacuation and related icons are present).
        await page.locator("xpath=/html/body/div/div/div/main/div[2]/section[1]/div[2]/div[2]/div[1]/span[1]").nth(0).scroll_into_view_if_needed()
        # Assert-outcome: passed
        # Assert: A safety-directive icon (directions_run) is visible indicating safety directives are shown.
        await expect(page.locator("xpath=/html/body/div/div/div/main/div[2]/section[1]/div[2]/div[2]/div[1]/span[1]").nth(0)).to_be_visible(timeout=15000), "A safety-directive icon (directions_run) is visible indicating safety directives are shown."
        await asyncio.sleep(5)

    finally:
        if context:
            await context.close()
        if browser:
            await browser.close()
        if pw:
            await pw.stop()

asyncio.run(run_test())
    