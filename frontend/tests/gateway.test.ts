import { it, expect } from "vitest";
import { target } from "../src/lib/gateway";
it("rejects arbitrary routes and methods", () => {
  const id = crypto.randomUUID();
  expect(target(["cases", id, "report"], "GET")).toBe(
    "/cases/" + id + "/report",
  );
  for (const parts of [
    ["health"],
    ["cases"],
    ["cases", "..", "report"],
    ["cases", id, "decision"],
    ["https://example.org"],
    ["cases", id, "report", "x"],
  ])
    expect(target(parts, "GET")).toBeNull();
});
