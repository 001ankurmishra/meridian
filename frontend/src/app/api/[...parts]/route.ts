import { gateway } from "@/lib/gateway";
import type { NextRequest } from "next/server";
async function handle(
  req: NextRequest,
  ctx: { params: Promise<{ parts: string[] }> },
) {
  return gateway(req, (await ctx.params).parts);
}
export { handle as GET, handle as POST, handle as DELETE };
