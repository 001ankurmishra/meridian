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

it("validates case history statuses, evidence statuses, and sorts through the gateway", async () => {
  const origin = "https://meridian.invalid";
  vi.stubEnv("MERIDIAN_WEB_ORIGIN", origin);
  vi.stubEnv("MERIDIAN_SESSION_KEY", randomBytes(32).toString("hex"));
  vi.stubEnv("MERIDIAN_API_BASE_URL", "https://api.invalid");
  const token = randomBytes(32).toString("base64url");
  const remote = vi.fn(async (url: string) =>
    url.endsWith("/cases/history")
      ? Response.json({ matches: [], next_offset: null })
      : Response.json({ user_id: crypto.randomUUID(), role: "investigator" }),
  );
  vi.stubGlobal("fetch", remote);
  const login = await gateway(
    new NextRequest(origin + "/api/session", {
      method: "POST",
      headers: { origin, Authorization: "Bearer " + token },
    }),
    ["session"],
  );
  const session = login.headers.get("set-cookie")!.split(";")[0];
  const postHistory = (body: Record<string, unknown>) =>
    gateway(
      new NextRequest(origin + "/api/cases/history", {
        method: "POST",
        headers: {
          origin,
          cookie: session,
          "content-type": "application/json",
        },
        body: JSON.stringify(body),
      }),
      ["cases", "history"],
    );

  for (const status of [
    "OPEN",
    "IN_REVIEW",
    "ESCALATED",
    "CLOSED_APPROVED",
    "CLOSED_REJECTED",
    "CLOSED_MORE_INFO",
  ]) {
    const res = await postHistory({ offset: 0, status });
    expect(res.status, status).toBe(200);
  }
  for (const evidence_status of [
    "COMPLETE",
    "INCOMPLETE_INSUFFICIENT_EVIDENCE",
    "FAILED",
    "IN_PROGRESS",
    "NOT_RUN",
  ]) {
    const res = await postHistory({ offset: 0, evidence_status });
    expect(res.status, evidence_status).toBe(200);
  }
  for (const sort of ["newest", "oldest", "customer"]) {
    const res = await postHistory({ offset: 0, sort });
    expect(res.status, sort).toBe(200);
  }

  const callsBeforeBad = remote.mock.calls.length;
  for (const badStatus of ["APPROVED", "REJECTED", "PENDING_MORE_INFO"]) {
    const res = await postHistory({ offset: 0, status: badStatus });
    expect(res.status, badStatus).toBe(422);
  }
  expect((await postHistory({ offset: 0, evidence_status: "BOGUS" })).status).toBe(422);
  expect(remote.mock.calls.length).toBe(callsBeforeBad);
});
