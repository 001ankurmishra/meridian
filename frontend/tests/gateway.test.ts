import { it, expect } from "vitest";
import { target } from "../src/lib/gateway";
it("rejects arbitrary routes and methods", () => {
  const id = crypto.randomUUID();
  expect(target(["cases", id, "report"], "GET")).toBe(
    "/cases/" + id + "/report",
  );
  expect(target(["cases", "search"], "POST")).toBe("/cases/search");
  for (const parts of [
    ["health"],
    ["cases", "search"],
    ["cases"],
    ["cases", "..", "report"],
    ["cases", id, "decision"],
    ["https://example.org"],
    ["cases", id, "report", "x"],
  ])
    expect(target(parts, "GET")).toBeNull();
});
import { afterEach, vi } from "vitest";
import { NextRequest } from "next/server";
import { gateway } from "../src/lib/gateway";
import { randomBytes } from "node:crypto";
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});
it("encrypts the cookie, limits methods, rejects tampering and expires", async () => {
  const origin = "https://meridian.invalid";
  vi.stubEnv("MERIDIAN_WEB_ORIGIN", origin);
  vi.stubEnv("MERIDIAN_SESSION_KEY", randomBytes(32).toString("hex"));
  vi.stubEnv("MERIDIAN_API_BASE_URL", "https://api.invalid");
  const token = randomBytes(32).toString("base64url");
  const remote = vi.fn(async () =>
    Response.json({ user_id: crypto.randomUUID(), role: "investigator" }),
  );
  vi.stubGlobal("fetch", remote);
  const timer = vi.spyOn(AbortSignal, "timeout");
  const login = await gateway(
    new NextRequest(origin + "/api/session", {
      method: "POST",
      headers: { origin, Authorization: "Bearer " + token },
    }),
    ["session"],
  );
  const cookie = login.headers.get("set-cookie")!;
  for (const attr of ["Secure", "HttpOnly", "SameSite=strict", "Path=/api"])
    expect(cookie.toLowerCase()).toContain(attr.toLowerCase());
  expect(cookie.includes(token)).toBe(false);
  expect((await login.text()).includes(token)).toBe(false);
  const session = cookie.split(";")[0];
  const request = (value: string, parts: string[], method = "GET") =>
    gateway(
      new NextRequest(origin + "/api/" + parts.join("/"), {
        method,
        headers: { origin, cookie: value },
      }),
      parts,
    );
  expect((await request(session + "x", ["me"])).status).toBe(401);
  expect(remote).toHaveBeenCalledTimes(1);
  expect((await request(session, ["me"])).status).toBe(200);
  expect(timer).toHaveBeenLastCalledWith(60000);
  await request(session, ["cases", crypto.randomUUID(), "investigate"], "POST");
  expect(timer).toHaveBeenLastCalledWith(120000);
  vi.useFakeTimers();
  try {
    vi.advanceTimersByTime(1801000);
    expect((await request(session, ["me"])).status).toBe(401);
  } finally {
    vi.useRealTimers();
  }
});

it("binds the OIDC callback to the browser state and clears failed state", async () => {
  const origin = "https://meridian.invalid";
  vi.stubEnv("MERIDIAN_WEB_ORIGIN", origin);
  vi.stubEnv("MERIDIAN_SESSION_KEY", randomBytes(32).toString("hex"));
  vi.stubEnv("MERIDIAN_API_BASE_URL", "https://api.invalid");
  const remote = vi.fn();
  vi.stubGlobal("fetch", remote);
  const response = await gateway(
    new NextRequest(origin + "/api/auth/oidc/callback?state=wrong&code=test", {
      headers: { cookie: "meridian-oidc-state=expected" },
    }),
    ["auth", "oidc", "callback"],
  );
  expect(response.status).toBe(307);
  expect(response.headers.get("location")).toContain("authError=1");
  expect(response.headers.get("set-cookie")).toContain("Max-Age=0");
  expect(remote).not.toHaveBeenCalled();
});
