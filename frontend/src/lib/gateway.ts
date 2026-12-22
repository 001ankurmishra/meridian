import { EncryptJWT, jwtDecrypt } from "jose";
import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";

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
  reason: z.string().optional(),
});
const name = "meridian-session";
const lifetime = 1800;
const tokenPattern = /^[A-Za-z0-9_-]{43}$/;

export function target(parts: string[], method: string) {
  const [root, id, operation, run, last] = parts;
  if (parts.length === 1) {
    if (root === "me" && method === "GET") return "/me";
    if (root === "cases" && method === "POST") return "/cases";
  }
  if (
    parts.length === 2 &&
    root === "cases" &&
    id === "search" &&
    method === "POST"
  )
    return "/cases/search";
  if (root !== "cases" || !uuid.safeParse(id).success) return null;
  if (
    parts.length === 3 &&
    ((method === "POST" && ["investigate", "decision"].includes(operation)) ||
      (method === "GET" && ["report", "audit-trail"].includes(operation)))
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
  if (req.nextUrl.search) return reply(404);
  if (logout) return reply(200);
  const path = login ? "/me" : target(parts, req.method);
  if (!path) return reply(404);
  const secret = Buffer.from(key, "hex");
  let token: unknown;
  if (login)
    token = req.headers.get("authorization")?.match(/^Bearer (.+)$/)?.[1];
  else {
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
      return reply(401);
    }
  }
  if (typeof token !== "string" || !tokenPattern.test(token)) return reply(401);
  let body;
  const schema =
    path === "/cases"
      ? intake
      : path === "/cases/search"
        ? search
        : path.endsWith("/decision")
          ? decision
          : null;
  if (schema) {
    const result = schema.safeParse(await req.json().catch(() => null));
    if (!result.success) return reply(422);
    body = JSON.stringify(result.data);
  }
  const signal = AbortSignal.timeout(
    path.endsWith("/investigate") ? 120000 : 60000,
  );
  try {
    const response = await fetch(base + path, {
      method: login || path.endsWith("/copilot-draft") ? "GET" : req.method,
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
    if (!response.ok) {
      const detail = String(data?.detail ?? "");
      const already =
        response.status === 422 &&
        path.endsWith("/investigate") &&
        /non-failed investigation run/i.test(detail);
      return reply(
        response.status,
        { already, ambiguous: detail === "Ambiguous investigation history." },
        id,
      );
    }
    if (
      !data ||
      (path === "/me" &&
        (!uuid.safeParse(data.user_id).success ||
          typeof data.role !== "string"))
    )
      return reply(502, {}, id);
    const res = reply(
      response.status,
      path === "/me" ? { role: data.role, user_id: data.user_id } : data,
      id,
    );
    if (login) {
      const session = await new EncryptJWT({ token })
        .setProtectedHeader({ alg: "dir", enc: "A256GCM" })
        .setAudience(origin)
        .setIssuedAt()
        .setExpirationTime(Math.floor(Date.now() / 1000) + lifetime)
        .encrypt(secret);
      res.cookies.set(name, session, flags);
    }
    return res;
  } catch {
    return reply(signal.aborted ? 504 : 503, { network: true });
  }
}
