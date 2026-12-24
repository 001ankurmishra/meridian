import { EncryptJWT, jwtDecrypt } from "jose";
import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { CASE_STATUSES, EVIDENCE_STATUSES, HISTORY_SORTS } from "./contracts";

const uuid = z.uuid();
const intake = z.strictObject({
  customer_id: uuid,
  alert_type: z.string(),
  alert_reasons: z.union([
    z.record(z.string(), z.unknown()),
    z.array(z.unknown()),
  ]),
  transaction_id: uuid.optional(),
});
const search = z.strictObject({
  query: z.string().trim().min(1).max(200),
  offset: z.number().int().nonnegative().max(2147483647),
});
const decision = z.strictObject({
  action: z.enum(["APPROVE", "REJECT", "ESCALATE", "REQUEST_MORE_INFO"]),
  reason: z.string().max(2000).optional(),
});
const name = "meridian-session";
const lifetime = 1800;
const tokenPattern = /^[A-Za-z0-9_-]{43}$/;

export function target(parts: string[], method: string) {
  const [root, id, operation, run, last] = parts;
  if (parts.length === 1) {
    if (root === "imports" && method === "GET") return "/imports";
    if (root === "dashboard" && method === "GET") return "/dashboard";
    if (root === "me" && method === "GET") return "/me";
    if (root === "integrations" && method === "GET") return "/integrations";
    if (root === "cases" && method === "POST") return "/cases";
  }
  if (parts.length === 2 && root === "cases" && id === "demo-seed" && method === "GET") return "/cases/demo-seed";
  if (parts.length === 2 && root === "cases" && id === "history" && method === "POST") return "/cases/history";
  if (
    parts.length === 2 &&
    root === "cases" &&
    id === "search" &&
    method === "POST"
  )
    return "/cases/search";
  if (root === "settings") {
    if (parts.length === 1 && ["GET", "POST"].includes(method)) return "/settings";
    if (parts.length === 2 && id === "policies" && ["GET", "POST"].includes(method)) return "/settings/policies";
    if (parts.length === 3 && id === "policies" && uuid.safeParse(operation).success && method === "POST") return "/" + parts.join("/");
    return null;
  }
  if (root === "notifications") {
    if (parts.length === 1 && method === "GET") return "/notifications";
    if (parts.length === 3 && uuid.safeParse(id).success && operation === "read" && method === "POST") return "/" + parts.join("/");
    return null;
  }
  if (root === "jobs" && parts.length === 2 && uuid.safeParse(id).success && method === "GET") return "/" + parts.join("/");
  if (root === "cases" && uuid.safeParse(id).success && parts.length === 4 && operation === "reports" && uuid.safeParse(run).success && method === "GET") return "/" + parts.join("/");
  if (root === "cases" && uuid.safeParse(id).success && parts.length === 5 && operation === "reports" && uuid.safeParse(run).success && ["retry-narrative", "export"].includes(last) && method === "POST") return "/" + parts.join("/");
  if (root === "integrations") {
    if (parts.length === 2 && method === "GET" && ["credentials", "activity", "connector"].includes(id)) return "/" + parts.join("/");
    if (parts.length === 2 && method === "POST" && ["templates", "connector"].includes(id)) return "/" + parts.join("/");
    if (parts.length === 3 && id === "connector" && operation === "test" && method === "POST") return "/" + parts.join("/");
    if (parts.length === 3 && uuid.safeParse(id).success && operation === "credentials" && method === "POST") return "/" + parts.join("/");
    if (parts.length === 5 && uuid.safeParse(id).success && operation === "credentials" && uuid.safeParse(run).success && ["rotate", "revoke"].includes(last) && method === "POST") return "/" + parts.join("/");
    return null;
  }
  if (root === "corrections") {
    if (parts.length === 1 && method === "GET") return "/corrections";
    if (parts.length === 2 && ["propose", "history"].includes(id) && method === "POST") return "/" + parts.join("/");
    if (parts.length === 2 && uuid.safeParse(id).success && method === "GET") return "/" + parts.join("/");
    if (parts.length === 3 && uuid.safeParse(id).success && ["approve", "reject"].includes(operation) && method === "POST") return "/" + parts.join("/");
    return null;
  }
  if (root === "imports") {
    if (parts.length === 2 && ((id === "upload" && method === "POST") ||
        (id === "templates" && method === "GET"))) return "/" + parts.join("/");
    if (parts.length === 3 && ["case", "history"].includes(id) && method === "GET" && uuid.safeParse(operation).success)
      return "/" + parts.join("/");
    if (parts.length === 3 && method === "POST" && uuid.safeParse(id).success &&
        ["suggest", "validate", "confirm", "abandon"].includes(operation)) return "/" + parts.join("/");
    return null;
  }
  if (root !== "cases" || !uuid.safeParse(id).success) return null;
  if (
    parts.length === 3 &&
    ((method === "POST" && ["investigate", "reinvestigate", "decision"].includes(operation)) ||
      (method === "GET" && ["report", "audit-trail", "jobs", "reports"].includes(operation)))
  )
    return "/" + parts.join("/");
  if (
    parts.length === 5 &&
    method === "POST" &&
    operation === "investigations" &&
    uuid.safeParse(run).success &&
    last === "copilot-draft"
  )
    return "/" + parts.join("/");
  return null;
}

export async function gateway(req: NextRequest, parts: string[]) {
  const origin = process.env.MERIDIAN_WEB_ORIGIN;
  const key = process.env.MERIDIAN_SESSION_KEY ?? "";
  const base = process.env.MERIDIAN_API_BASE_URL;
  const login =
    parts.length === 1 && parts[0] === "session" && req.method === "POST";
  const logout =
    parts.length === 1 && parts[0] === "session" && req.method === "DELETE";
  const secure = !/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(
    origin ?? "",
  );
  const flags = {
    httpOnly: true,
    secure,
    sameSite: "strict" as const,
    path: "/api",
  };
  function reply(status: number, data: unknown = {}, id?: string | null) {
    const res = NextResponse.json(data, {
      status,
      headers: { "Cache-Control": "private, no-store" },
    });
    if (id) res.headers.set("X-Request-ID", id);
    if (status === 401 || (logout && status === 200))
      res.cookies.set(name, "", { ...flags, maxAge: 0 });
    return res;
  }
  if (
    !origin ||
    !base ||
    !/^[a-f0-9]{64}$/i.test(key) ||
    (secure && !origin.startsWith("https://"))
  )
    return reply(503);
  if (req.method !== "GET" && req.headers.get("origin") !== origin)
    return reply(403);
  const secret = Buffer.from(key, "hex");
  const authPath = parts.join("/");
  const callback = authPath === "auth/oidc/callback" && req.method === "GET";
  if (req.nextUrl.search && !callback) return reply(404);
  async function authCall(path: string, body?: unknown) {
    return fetch(base + path, {
      method: body === undefined ? "GET" : "POST",
      headers: { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      redirect: "error", cache: "no-store", signal: AbortSignal.timeout(30000),
    });
  }
  async function setSession(res: NextResponse, token: string) {
    const session = await new EncryptJWT({ token })
      .setProtectedHeader({ alg: "dir", enc: "A256GCM" })
      .setAudience(origin!)
      .setIssuedAt()
      .setExpirationTime(Math.floor(Date.now() / 1000) + lifetime)
      .encrypt(secret);
    res.cookies.set(name, session, { ...flags, maxAge: lifetime });
    return res;
  }
  if (callback) {
    const state = req.nextUrl.searchParams.get("state");
    const code = req.nextUrl.searchParams.get("code");
    function callbackRedirect(success: boolean) {
      const res = NextResponse.redirect(new URL(success ? "/overview" : "/overview?authError=1", origin));
      res.headers.set("Cache-Control", "private, no-store");
      res.cookies.set("meridian-oidc-state", "", { ...flags, sameSite: "lax", maxAge: 0 });
      return res;
    }
    if (!state || !code || state !== req.cookies.get("meridian-oidc-state")?.value)
      return callbackRedirect(false);
    try {
      const response = await authCall("/auth/oidc/callback", { state, code });
      const data = await response.json();
      if (response.ok && typeof data.token === "string" && tokenPattern.test(data.token))
        return setSession(callbackRedirect(true), data.token);
    } catch { /* Return to login without disclosing provider details. */ }
    return callbackRedirect(false);

  }
  async function readBoundedBody(limit: number, allowEmpty = false): Promise<string | NextResponse> {
    const reader = req.body?.getReader();
    if (!reader) return allowEmpty ? "" : reply(422);
    const chunks: Uint8Array[] = [];
    let size = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > limit) {
          await reader.cancel();
          return reply(413, { detail: "Request exceeds the size limit." });
        }
        chunks.push(value);
      }
      return Buffer.concat(chunks).toString("utf8");
    } catch {
      return reply(422);
    }
  }
  const publicAuth = ["auth/providers", "auth/enroll", "auth/enroll/confirm", "auth/oidc/start"];
  if (publicAuth.includes(authPath)) {
    if ((authPath === "auth/providers" ? "GET" : "POST") !== req.method) return reply(404);
    try {
      let authPayload: unknown = undefined;
      if (req.method === "POST") {
        const raw = await readBoundedBody(64 * 1024);
        if (raw instanceof NextResponse) return raw;
        try { authPayload = JSON.parse(raw); } catch { return reply(422); }
      }
      const response = await authCall("/" + authPath, authPayload);
      const data = await response.json().catch(() => null);
      if (!response.ok) return reply(response.status);
      const res = reply(response.status, data);
      if (authPath === "auth/oidc/start") {
        if (typeof data.state !== "string" || typeof data.authorization_url !== "string")
          return reply(502);
        res.cookies.set("meridian-oidc-state", data.state, { ...flags, sameSite: "lax", maxAge: 300 });
      }
      return res;
    } catch { return reply(503); }
  }
  const path = login ? "/me" : logout ? "/auth/logout" : target(parts, req.method);
  if (!path) return reply(404);
  let token: unknown;
  if (login) {
    token = req.headers.get("authorization")?.match(/^Bearer (.+)$/)?.[1];
    if (!token) {
      const raw = await readBoundedBody(64 * 1024);
      if (raw instanceof NextResponse) return raw;
      let creds: unknown;
      try { creds = JSON.parse(raw); } catch { return reply(422); }
      try {
        const response = await authCall("/auth/login", creds);
        if (!response.ok) return reply(response.status);
        token = (await response.json()).token;
      } catch { return reply(503); }
    }
  } else {
    try {
      const { payload } = await jwtDecrypt(
        req.cookies.get(name)?.value ?? "",
        secret,
        {
          keyManagementAlgorithms: ["dir"],
          contentEncryptionAlgorithms: ["A256GCM"],
          audience: origin,
          requiredClaims: ["exp"],
        },
      );
      token = payload.token;
    } catch {
      return reply(logout ? 200 : 401);
    }
  }
  if (typeof token !== "string" || !tokenPattern.test(token)) return reply(401);
  let body;
  const schema =
    path === "/cases"
      ? intake
      : path === "/cases/search"
        ? search
        : path === "/cases/history"
          ? z.strictObject({
              offset: z.number().int().nonnegative(),
              query: z.string().max(200).optional(),
              status: z.enum(CASE_STATUSES).nullable().optional(),
              evidence_status: z.enum(EVIDENCE_STATUSES).nullable().optional(),
              alert_type: z.string().max(100).nullable().optional(),
              sort: z.enum(HISTORY_SORTS).optional(),
            })
        : path.endsWith("/decision")
          ? decision
          : null;
  if ((path.startsWith("/imports/") || path.startsWith("/integrations/") || path.startsWith("/corrections") || path.startsWith("/settings")) && req.method === "POST") {
    const limit = path === "/imports/upload" ? 7 * 1024 * 1024 : path === "/settings/policies" ? 512 * 1024 : 64 * 1024;
    const raw = await readBoundedBody(limit);
    if (raw instanceof NextResponse) return raw;
    body = raw;
  } else if (schema) {
    const raw = await readBoundedBody(64 * 1024);
    if (raw instanceof NextResponse) return raw;
    let parsed: unknown = null;
    try { parsed = JSON.parse(raw); } catch { parsed = null; }
    const result = schema.safeParse(parsed);
    if (!result.success) return reply(422);
    body = JSON.stringify(result.data);
  } else if (req.method === "POST" && !login) {
    const raw = await readBoundedBody(64 * 1024, true);
    if (raw instanceof NextResponse) return raw;
    body = raw || undefined;
  }
  const signal = AbortSignal.timeout(
    (path.endsWith("/investigate") || path.endsWith("/reinvestigate")) || path.startsWith("/imports/") ? 120000 : 60000,
  );
  try {
    const response = await fetch(base + path, {
      method: login || path.endsWith("/copilot-draft") ? "GET" : logout ? "POST" : req.method,
      headers: {
        Authorization: "Bearer " + token,
        "Content-Type": "application/json",
      },
      body,
      redirect: "error",
      cache: "no-store",
      signal,
    });
    const id = response.headers.get("X-Request-ID");
    const data = await response.json().catch(() => null);
    if (signal.aborted) return reply(504, { network: true }, id);
    if (logout && response.status === 401) return reply(200);
    if (!response.ok) {
      const detail = String(data?.detail ?? "");
      const already =
        response.status === 422 &&
        path.endsWith("/investigate") &&
        /non-failed investigation run/i.test(detail);
      return reply(
        response.status,
        { already, ambiguous: detail === "Ambiguous investigation history.",
          ...((path.startsWith("/imports") || path.startsWith("/integrations") || path.startsWith("/corrections") || path.startsWith("/settings")) && typeof data?.detail === "string" ? { detail: data.detail } : {}) },
        id,
      );
    }
    if (
      (data === null && path !== "/integrations/connector") ||
      (path === "/me" &&
        (!uuid.safeParse(data.user_id).success ||
          typeof data.role !== "string"))
    )
      return reply(502, {}, id);
    const res = reply(
      response.status,
      path === "/me" ? { role: data.role, user_id: data.user_id, bank_id: data.bank_id, bank_name: data.bank_name, email: data.email, entitlements: data.entitlements } : data,
      id,
    );
    if (login) return setSession(res, token);
    return res;
  } catch {
    return reply(signal.aborted ? 504 : 503, { network: true });
  }
}
