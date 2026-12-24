"use client";
import {
  useState,
  useEffect,
  createContext,
  useContext,
  useRef,
  ReactNode,
} from "react";
import { useParams, usePathname, useSearchParams } from "next/navigation";
import { CaseSearch } from "./case-search";
import Link from "next/link";
import { z } from "zod";
import {
  LayoutDashboard,
  FilePlus2,
  ScanSearch,
  FileText,
  History,
  Scale,
  LogOut,
  PanelLeft,
  Menu,
  X,
  Copy,
  ShieldCheck,
  ArrowRight,
  ChevronRight,
  Check,
  KeyRound,
  Settings,
  Bell,
} from "lucide-react";
import { request, identity, Identity } from "@/lib/client";
import { CaseId, ErrorMessage, Loading, Field, Alert } from "./ui";
const nav = [
  ["Overview", "overview", LayoutDashboard],
  ["Case Intake", "new", FilePlus2],
  ["Investigation", "investigation", ScanSearch],
  ["Report", "report", FileText],
  ["Audit Trail", "audit", History],
  ["Review decision", "decision", Scale],
  ["Integrations", "integrations", ShieldCheck],
  ["Data imports", "imports", FilePlus2],
  ["Corrections", "corrections", History],
  ["Investigation settings", "settings", Settings],
  ["Notifications", "notifications", Bell],
] as const;
const steps = [
  "Case Created",
  "Investigated",
  "Report Fetched",
  "Audit Viewed",
  "Review recorded (optional)",
];
const notice =
  "Synthetic prototype. Findings and recommendations require authorized human review.";
import type { Report, Audit, Draft, decision } from "@/lib/contracts";
export type CaseState = {
  done?: number[];
  status?: string;
  locked?: boolean;
  receipt?: string;
  report?: Report;
  audit?: Audit;
  draft?: Draft;
  decision?: z.infer<typeof decision>;
};
type Workspace = {
  id: string;
  user: Identity;
  state: CaseState;
  update: (changes: CaseState, step?: number, caseId?: string) => void;
};
const Session = createContext<Workspace | null>(null);
export function useCase() {
  return useContext(Session)!;
}
function Brand() {
  return (
    <div className="brand">
      <svg aria-hidden="true" width="34" height="34" viewBox="0 0 36 36">
        <path fill="#699aff" d="M1 30V6h6l11 14L29 6h6L18 29 7 15v15z" />
        <path fill="white" d="M29 30V19l6-8v19zM11 6h7l5 6-4 5z" />
      </svg>
      <div>
        Meridian<small>Financial Intelligence Platform</small>
      </div>
    </div>
  );
}
function Login({
  onLogin,
  error,
}: {
  onLogin: (user: Identity) => void;
  error: string;
}) {
  const [pending, setPending] = useState(false);
  const [issue, setIssue] = useState(() =>
    typeof window !== "undefined" && new URLSearchParams(window.location.search).has("authError")
      ? "Bank sign-in could not be completed. Try again." : error);
  const [providers, setProviders] = useState<string[] | null>(null);
  const [legacy, setLegacy] = useState(false);
  const [enrolling, setEnrolling] = useState(false);
  const [mfaSecret, setMfaSecret] = useState("");
  const [invitation, setInvitation] = useState("");
  const [bank, setBank] = useState("");
  useEffect(() => {
    request("auth/providers", z.array(z.string()))
      .then((items) => { setProviders(items); setBank(items[0] ?? ""); })
      .catch((e) => { if (e.status === 404) setLegacy(true); else setIssue(e.message); setProviders([]); });
  }, []);
  return (
    <main className="login">
      <div>
        <Brand />
        <form className="card stack" onSubmit={async (e) => {
          e.preventDefault();
          const values = new FormData(e.currentTarget);
          setPending(true);
          setIssue("");
          try {
            if (legacy) {
              onLogin(await request("session", identity, "POST", undefined, String(values.get("token")).trim()));
            } else if (enrolling && !mfaSecret) {
              const invite = String(values.get("invitation")).trim();
              const result = await request("auth/enroll", z.object({ secret: z.string(), uri: z.string() }),
                "POST", { invitation: invite, password: String(values.get("password")) });
              setInvitation(invite);
              setMfaSecret(result.secret);
            } else if (enrolling) {
              await request("auth/enroll/confirm", z.object({ enrolled: z.boolean() }),
                "POST", { invitation, code: String(values.get("code")) });
              setMfaSecret(""); setInvitation(""); setEnrolling(false);
              setIssue("Enrollment complete. Sign in with a new authenticator code.");
            } else {
              const result = await request("session", identity, "POST", {
                email: String(values.get("email")), password: String(values.get("password")),
                code: String(values.get("code")),
              });
              onLogin(result);
            }
          } catch (e) { setIssue((e as Error).message); }
          finally { setPending(false); }
        }}>
          <div className="icon"><KeyRound /></div>
          <div><h1>{enrolling ? "Enroll your account" : "Sign in to Meridian"}</h1>
            <p>Open your bank’s investigation workspace.</p></div>
          {providers === null ? <Loading>Checking sign-in options…</Loading> : legacy ? (
            <Field label="Development login token"><input name="token" type="password" autoComplete="off" required /></Field>
          ) : enrolling ? (
            mfaSecret ? <>
              <Field label="Authenticator setup key"><code>{mfaSecret}</code>
                <small>Add this key to your authenticator app to generate time-based codes.</small></Field>
              <Field label="Authenticator code"><input name="code" inputMode="numeric" autoComplete="one-time-code" required /></Field>
            </> : <>
              <Field label="Work email invitation"><input name="invitation" autoComplete="off" required /></Field>
              <Field label="Create password"><input name="password" type="password" autoComplete="new-password" minLength={12} required /></Field>
            </>
          ) : <>
            <Field label="Work email"><input name="email" type="email" autoComplete="username" required /></Field>
            <Field label="Password"><input name="password" type="password" autoComplete="current-password" required /></Field>
            <Field label="Authenticator code"><input name="code" inputMode="numeric" autoComplete="one-time-code" required /></Field>
          </>}
          <ErrorMessage message={issue} />
          <button className="primary" disabled={pending || providers === null}>
            {pending ? "Working…" : enrolling ? (mfaSecret ? "Verify and enroll" : "Set up authenticator") : "Sign in"}
            <ArrowRight />
          </button>
          {!legacy && providers !== null && <button type="button" onClick={() => {
            setEnrolling(!enrolling); setMfaSecret(""); setInvitation(""); setIssue("");
          }}>{enrolling ? "Back to sign in" : "Enroll using bank invitation"}</button>}
          {!legacy && !enrolling && !!providers?.length && <>
            <hr />
            <Field label="Bank SSO"><select value={bank} onChange={(e) => setBank(e.target.value)}>
              {providers.map((key) => <option key={key} value={key}>{key}</option>)}
            </select></Field>
            <button type="button" disabled={pending} onClick={async () => {
              setPending(true);
              try {
                const result = await request("auth/oidc/start", z.object({ authorization_url: z.url() }),
                  "POST", { bank_id: bank });
                window.location.assign(result.authorization_url);
              } catch (e) { setIssue((e as Error).message); setPending(false); }
            }}>Sign in with bank SSO</button>
          </>}
          <small className="line"><ShieldCheck />{notice}</small>
        </form>
      </div>
    </main>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<Identity | null>(),
    [error, setError] = useState("");
  const path = usePathname();
  const channelRef = useRef<BroadcastChannel | null>(null);
  useEffect(() => {
    const expired = (event: Event) => {
      setError(
        (event as CustomEvent<string>).detail ||
          "Your session ended. Sign in again.",
      );
      setUser(null);
    };
    const channel = new BroadcastChannel("meridian-auth");
    channelRef.current = channel;
    channel.onmessage = () => window.location.reload();
    window.addEventListener("expired", expired);
    return () => {
      channelRef.current = null;
      channel.close();
      window.removeEventListener("expired", expired);
    };
  }, []);
  useEffect(() => {
    let active = true;
    request("me", identity)
      .then((me) => {
        if (active) setUser(me);
      })
      .catch((e) => {
        if (active) {
          setError(
            e.status === 401 && !e.message.includes("Request ID")
              ? ""
              : e.message,
          );
          setUser(null);
        }
      });
    return () => {
      active = false;
    };
  }, [path]);
  function change(next: Identity | null) {
    setError("");
    setUser(next);
    channelRef.current?.postMessage("reset");
  }
  if (user === undefined)
    return (
      <main className="login">
        <Loading>Opening workspace…</Loading>
      </main>
    );
  if (!user) return <Login error={error} onLogin={change} />;
  return (
    <WorkspaceShell
      key={user.user_id + user.role + (user.bank_id ?? "")}
      user={user}
      signOut={() => change(null)}
    >
      {children}
    </WorkspaceShell>
  );
}
function Stepper({ done, current }: { done: number[]; current: number }) {
  return (
    <div className="steps">
      <strong>This session</strong>
      {steps.map((s, i) => (
        <span
          key={s}
          aria-current={current === i ? "step" : undefined}
          className={done.includes(i) ? "done" : current === i ? "current" : ""}
        >
          <b
            aria-label={
              done.includes(i) ? "Done" : current === i ? "Current" : "Pending"
            }
          >
            {done.includes(i) ? <Check /> : i + 1}
          </b>
          {s}
        </span>
      ))}
    </div>
  );
}
function Sidebar({
  id,
  page,
  user,
  close,
  signOut,
}: {
  id: string;
  page: string;
  user: Identity;
  close?: () => void;
  signOut: () => void;
}) {
  const role = user.role.replaceAll("_", " ");
  return (
    <aside>
      <Brand />
      {close && (
        <button className="close" onClick={close} aria-label="Close navigation">
          <X />
        </button>
      )}
      <nav>
        {nav.map(([label, key, Icon], i) => {
          if (["imports", "settings", "notifications"].includes(key) && !user.bank_id) return null;
          const href =
            i === 0
              ? "/overview" + (id ? "?caseId=" + id : "")
              : i === 1
                ? "/cases/new"
                : key === "integrations" ? "/integrations"
                : key === "imports" ? "/imports"
                : key === "settings" ? "/settings"
                : key === "notifications" ? "/notifications"
                : id
                  ? "/cases/" + id + "/" + key
                  : "";
          const visibleLabel = user.bank_id && key === "new" ? "New investigation" : user.bank_id && key === "overview" ? "Dashboard" : label;
          const link = (
            <>
              <Icon />
              <span>{visibleLabel}</span>
            </>
          );
          return href ? (
            <Link
              key={key}
              href={href}
              title={visibleLabel}
              aria-label={visibleLabel}
              onClick={close}
              aria-current={page === key ? "page" : undefined}
            >
              {link}
            </Link>
          ) : (
            <span
              key={key}
              title="Open a case by ID first"
              aria-disabled="true"
            >
              {link}
            </span>
          );
        })}
        {user.bank_id && <>
          <Link href="/overview#history" onClick={close}><History /><span>Investigation history</span></Link>
          <Link href="/settings#policies" onClick={close}><FileText /><span>Bank policies</span></Link>
        </>}
      </nav>
      <footer>
        <div title={role} className="role">
          <b>
            {role
              .split(" ")
              .map((w) => w[0])
              .join("")
              .toUpperCase()}
          </b>
          <span>{user.bank_name || role}{user.email && <small>{user.email}</small>}{user.bank_name && <small>Investigator</small>}</span>
        </div>
        <button title="Sign out" aria-label="Sign out" onClick={signOut}>
          <LogOut />
          <span>Sign out</span>
        </button>
      </footer>
    </aside>
  );
}
function WorkspaceShell({
  user,
  children,
  signOut,
}: {
  user: Identity;
  children: ReactNode;
  signOut: () => void;
}) {
  const page = usePathname().split("/").at(-1)!,
    params = useParams(),
    query = useSearchParams();
  const raw = params.caseId ?? query.get("caseId"),
    id = z.uuid().safeParse(raw).data?.toLowerCase() ?? "";
  const [cache, setCache] = useState<Record<string, CaseState>>({}),
    [rail, setRail] = useState(false),
    [message, setMessage] = useState(""),
    [copied, setCopied] = useState(false);
  const drawer = useRef<HTMLDialogElement>(null);
  function update(changes: CaseState, step?: number, caseId = id) {
    setCache((old) => {
      const state = old[caseId] ?? {},
        done = state.done ?? [];
      return {
        ...old,
        [caseId]: {
          ...state,
          ...changes,
          done:
            step === undefined || done.includes(step) ? done : [...done, step],
        },
      };
    });
  }
  const state = cache[id] ?? {};
  const index = nav.findIndex(([, key]) => page === key);
  const sidebar = {
    id,
    user,
    page,
    signOut: async () => {
      try {
        await request("session", z.object({}), "DELETE");
        signOut();
      } catch (e) {
        setMessage((e as Error).message);
      }
    },
  };
  return (
    <Session.Provider value={{ id, user, state, update }}>
      <div className={"shell " + (rail ? "rail" : "")}>
        <Sidebar {...sidebar} />
        <dialog className="drawer" ref={drawer}>
          <Sidebar {...sidebar} close={() => drawer.current?.close()} />
        </dialog>
        <div className="workspace">
          <div className="bar">
            <button
              className="bare desktop"
              aria-label="Toggle sidebar"
              onClick={() => setRail(!rail)}
            >
              <PanelLeft />
            </button>
            <button
              className="bare mobile"
              aria-label="Open navigation"
              onClick={() => drawer.current?.showModal()}
            >
              <Menu />
            </button>
            <span className="crumb">
              Workspace <ChevronRight />
            </span>
            <strong>{nav[index]?.[0]}</strong>
            {id && (
              <button
                className="copy"
                title={id}
                aria-label="Copy case ID"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(id);
                    setCopied(true);
                    setTimeout(() => setCopied(false), 1800);
                  } catch {
                    setMessage("Case ID: " + id);
                  }
                }}
              >
                {copied ? <code>Copied</code> : <CaseId id={id} />}
                <Copy />
              </button>
            )}
            <CaseSearch key={page + id} clearMessage={() => setMessage("")} />
          </div>
          <main className="stack">
            <div className="notice">
              <ShieldCheck />
              {notice}
            </div>
            <ErrorMessage message={message} />
            {id && <Stepper done={state.done ?? []} current={index - 1} />}
            {raw && !id ? (
              <Alert tone="danger">
                Enter a valid Case ID or create a new case in Case Intake.
              </Alert>
            ) : (
              <div
                className="stack"
                key={page === "overview" ? page : page + id}
              >
                {children}
              </div>
            )}
          </main>
        </div>
      </div>
    </Session.Provider>
  );
}
