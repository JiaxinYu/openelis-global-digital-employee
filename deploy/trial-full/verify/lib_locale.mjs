// Shared helper for verify scripts: switch the OpenELIS locale (the widget follows it; it has no language button of its own).
// Uses the header "Select Locale" <select id="selector"> when the locale is offered there; otherwise writes localStorage "locale"
// (what App.jsx persists) and reloads, then re-opens the widget panel.
export async function setOeLocale(page, code, { reopenWidget = true } = {}) {
  const sel = page.locator("#selector");
  let how = "select";
  if ((await sel.count()) && (await sel.locator(`option[value="${code}"]`).count())) {
    await sel.selectOption(code);
    await page.waitForTimeout(2500);
  } else {
    how = "storage";
    await page.evaluate((c) => localStorage.setItem("locale", c), code);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForTimeout(4000);
  }
  if (reopenWidget) {
    const panel = page.locator('[data-testid="de-panel"]');
    if (!(await panel.isVisible())) {
      await page.locator('[data-testid="de-launcher-btn"]').click();
      await panel.waitFor({ state: "visible", timeout: 20000 });
    }
  }
  return how;
}
