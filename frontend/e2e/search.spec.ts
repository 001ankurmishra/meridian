import { test, expect } from "@playwright/test";
import { api, auth, login, origin } from "./helpers";
import { creation, seed } from "../src/lib/contracts";

test("same name keeps separate customers and all their cases", async ({
  page,
}) => {
  const first = process.env.FIRST_CUSTOMER!,
    second = process.env.SECOND_CUSTOMER!;
  const ids: string[] = [];
  for (const customer_id of [first, first, second]) {
    const created = await page.request.post(api, {
      headers: auth(),
      data: { ...seed, transaction_id: undefined, customer_id },
    });
    expect(created.status()).toBe(201);
    ids.push(creation.parse(await created.json()).case_id);
  }
  await login(page);
  const input = page.getByRole("searchbox", { name: "Search by case ID or customer name" });
  await input.fill(process.env.SEARCH_NAME!.toLowerCase());
  await input.press("Enter");
  const dialog = page.getByRole("dialog");
  await expect(dialog.locator("section")).toHaveCount(2);
  for (const [index, id] of ids.entries()) {
    const customer = dialog
      .locator("section")
      .filter({ hasText: index === 2 ? second : first });
    await expect(
      customer.getByRole("link", { name: "Open case " + id }),
    ).toBeVisible();
  }
  await dialog.getByRole("link", { name: "Open case " + ids[2] }).click();
  await expect(page).toHaveURL(origin + "/cases/" + ids[2] + "/investigation");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByLabel("Login token")).toBeVisible();
  await login(page, "colleague");
  await input.fill(process.env.SEARCH_NAME!);
  await input.press("Enter");
  await expect(dialog.locator("section")).toHaveCount(2);
  await expect(dialog.getByRole("link")).toHaveCount(3);
});
