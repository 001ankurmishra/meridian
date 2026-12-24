import { z } from "zod";
export const identity = z.object({ user_id: z.uuid(), role: z.string(), bank_id: z.string().optional(), bank_name: z.string().optional(), email: z.string().optional(), entitlements: z.string().array().optional() });
export type Identity = z.infer<typeof identity>;
const advice: Record<number, string> = {
  401: "Credentials are missing, invalid, revoked or expired.",
  403: "You are not authorized for this action.",
  404: "The record is unavailable or you do not have access.",
  409: "Review the current import state and validate again.",
  413: "The file exceeds the upload limit.",
  422: "Check the supplied values and the current case state.",
  502: "The server returned an unexpected response.",
  503: "The service is unavailable.",
};
export const timeout =
  "The API did not respond within the request limits or is unavailable. A submitted operation may still finish. Check the audit trail before retrying.";
export class Problem extends Error {
  constructor(
    public status: number,
    message: string,
    public already = false,
  ) {
    super(message);
  }
}
export async function request<T>(
  path: string,
  schema: z.ZodType<T>,
  method = "GET",
  data?: unknown,
  auth?: string,
): Promise<T> {
  let r: Response;
  try {
    r = await fetch("/api/" + path, {
      method,
      cache: "no-store",
      headers: auth
        ? { Authorization: "Bearer " + auth }
        : { "Content-Type": "application/json" },
      body: data ? JSON.stringify(data) : undefined,
    });
  } catch {
    throw new Problem(0, timeout);
  }
  const value = await r.json().catch(() => null);
  const id = r.headers.get("X-Request-ID");
  const suffix = id ? " Request ID: " + id : "";
  if (!r.ok) {
    if (r.status === 401 && path !== "session" && !path.startsWith("auth/"))
      window.dispatchEvent(
        new CustomEvent("expired", { detail: advice[401] + suffix }),
      );
    const message =
      value?.network || r.status === 504
        ? timeout
        : value?.already
          ? "Already investigated — open the Report view."
          : value?.ambiguous
            ? "Ambiguous investigation history. Check the audit trail."
            : path.endsWith("/report") && r.status === 422
              ? "Report unavailable. Check evidence and investigation state."
              : (path.startsWith("imports") || path.startsWith("integrations") || path.startsWith("settings")) && typeof value?.detail === "string"
                ? value.detail
                : (advice[r.status] ?? "The operation could not be completed.");
    throw new Problem(
      r.status,
      "HTTP " + r.status + " · " + message + suffix,
      !!value?.already,
    );
  }
  const parsed = schema.safeParse(value);
  if (!parsed.success) throw new Problem(502, advice[502] + suffix);
  return parsed.data;
}
