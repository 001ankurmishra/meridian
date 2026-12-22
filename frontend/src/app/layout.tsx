import "@fontsource-variable/inter";
import "./globals.css";
import { Suspense } from "react";
import { AppShell } from "@/components/shell";
export const metadata = { title: "Meridian · Investigation workspace" };
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Suspense fallback={<p>Loading workspace…</p>}>
          <AppShell>{children}</AppShell>
        </Suspense>
      </body>
    </html>
  );
}
