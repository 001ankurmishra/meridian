import { test, expect } from "@playwright/test";
import { login, createCase } from "./helpers";
for (const width of [375, 768, 1440])
  test("keyboard and layout " + width, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 940 });
    await login(page);
    await page.screenshot({ path: info.outputPath("overview.png") });
    if (width <= 768) {
      await page.getByLabel("Open navigation").press("Enter");
      await expect(page.getByRole("dialog")).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(page.getByLabel("Open navigation")).toBeFocused();
    } else {
      await page.getByLabel("Toggle sidebar").press("Enter");
      await expect(page.getByRole("complementary")).toHaveCSS("width", "64px");
      await page.getByLabel("Toggle sidebar").press("Enter");
    }
    const id = await createCase(page);
    for (const key of [
      "overview",
      "cases/new",
      ...["investigation", "report", "audit", "decision"].map(
        (k) => "cases/" + id + "/" + k,
      ),
    ]) {
      await page.goto("/" + key);
      await expect(page.locator("main h1")).toBeVisible();
      if (key.endsWith("/report") || key.endsWith("/audit")) {
        await page.getByRole("button", { name: /Fetch/ }).click();
        await expect(
          page.getByText(
            key.endsWith("/audit")
              ? "Case status"
              : "Customer KYC rating (source data)",
          ),
        ).toBeVisible();
      }
      if (key.endsWith("/decision"))
        await expect(
          page.getByText("Review summary", { exact: true }),
        ).toBeVisible();
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
        key,
      ).toBeLessThanOrEqual(width);
      await page.screenshot({
        path: info.outputPath(key.split("/").pop() + ".png"),
      });
    }
  });
