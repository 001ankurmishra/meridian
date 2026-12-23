import {
  CircleAlert,
  LoaderCircle,
  Inbox,
  CheckCircle2,
  Info,
} from "lucide-react";
import type { ReactNode } from "react";
export function CaseId({ id }: { id: string }) {
  return (
    <code title={id}>
      {id.slice(0, 4)}…{id.slice(-4)}
    </code>
  );
}

export function Alert({
  children,
  tone = "info",
}: {
  children: ReactNode;
  tone?: string;
}) {
  const Icon =
    tone === "success" ? CheckCircle2 : tone === "info" ? Info : CircleAlert;
  return (
    <div
      className={"alert " + tone}
      role={tone === "danger" ? "alert" : "status"}
    >
      <Icon size={17} />
      <div>{children}</div>
    </div>
  );
}
export function ErrorMessage({ message }: { message?: string }) {
  return message ? <Alert tone="danger">{message}</Alert> : null;
}
export function Loading({ children }: { children: ReactNode }) {
  return (
    <span role="status" className="line">
      <LoaderCircle className="spin" />
      {children}
    </span>
  );
}
export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="empty">
      <Inbox />
      {children}
    </div>
  );
}
export function PageHeader({
  title,
  text,
  children,
}: {
  title: string;
  text?: string;
  children?: ReactNode;
}) {
  return (
    <header className="split">
      <div>
        <h1>{title}</h1>
        {text && <p>{text}</p>}
      </div>
      {children}
    </header>
  );
}
export function StatCard({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="card stat">
      <small>{label}</small>
      <strong>{children}</strong>
    </div>
  );
}
export function DataTable({
  headers,
  rows,
}: {
  headers: string[];
  rows: ReactNode[][];
}) {
  return (
    <div className="scroll" tabIndex={0}>
      <table>
        <thead>
          <tr>
            {headers.map((h) => (
              <th key={h}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((value, j) => (
                <td key={j}>{value ?? "—"}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
export function Field({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <label>
      {label}
      {children}
    </label>
  );
}
export const labels: Record<string, string> = {
  COMPLETE: "Complete evidence",
  COMPLETED: "Job finished",
  COMPLETED_WITH_MISSING_DATA: "Job finished (missing data)",
  QUEUED: "Queued",
  RUNNING: "Running",
  INCOMPLETE_INSUFFICIENT_EVIDENCE: "Incomplete — insufficient evidence",
  FAILED: "Failed",
  IN_PROGRESS: "In progress",
  OPEN: "Open",
  CLOSED_APPROVED: "Closed (Approved)",
  CLOSED_REJECTED: "Closed (Rejected)",
  ESCALATED: "Escalated",
  CLOSED_MORE_INFO: "More information requested",
};
export function coverageLabel(
  status?: string | null,
  complete?: boolean | null,
): string {
  if (status === "complete" || complete === true) return "Complete coverage";
  if (status === "partial") return "Partial coverage";
  if (status === "local_only_unattested") return "Local-only (unattested)";
  return "Unavailable";
}
export function StatusBadge({ value }: { value: string }) {
  return (
    <span
      className={
        "badge " +
        (["COMPLETE", "COMPLETED"].includes(value)
          ? "success"
          : value === "FAILED"
            ? "danger"
            : (value.startsWith("INCOMPLETE") || value === "COMPLETED_WITH_MISSING_DATA")
              ? "warning"
              : "")
      }
    >
      {Object.hasOwn(labels, value) ? labels[value] : value}
    </span>
  );
}
