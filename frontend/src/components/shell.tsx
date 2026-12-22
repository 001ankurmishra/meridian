"use client";
import {
  useState,
  useEffect,
  createContext,
  useContext,
  useRef,
  ReactNode,
} from "react";
import {
  useParams,
  usePathname,
  useSearchParams,
  useRouter,
} from "next/navigation";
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
} from "lucide-react";
import { request, identity, Identity } from "@/lib/client";
import { CaseId, ErrorMessage, Loading, Field, Alert } from "./ui";
const nav = [
  ["Overview", "overview", LayoutDashboard],
  ["Case Intake", "new", FilePlus2],
  ["Investigation", "investigation", ScanSearch],
  ["Report", "report", FileText],
  ["Audit Trail", "audit", History],
  ["Human Decision", "decision", Scale],
] as const;
const steps = [
  "Case Created",
  "Investigated",
  "Report Fetched",
  "Audit Viewed",
  "Decision Submitted",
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
  const [pending, setPending] = useState(false),
    [issue, setIssue] = useState(error);
  return (
    <main className="login">
      <div>
        <Brand />
        <form
          className="card stack"
          onSubmit={async (e) => {
            e.preventDefault();
            const field = e.currentTarget.elements.namedItem(
              "token",
            ) as HTMLInputElement;
            const token = field.value.trim();
            field.value = "";
            setPending(true);
            try {
              onLogin(
                await request("session", identity, "POST", undefined, token),
              );
            } catch (e) {
              setIssue((e as Error).message);
            } finally {
              setPending(false);
            }
          }}
        >
          <div className="icon">
            <KeyRound />
          </div>
          <div>
            <h1>Sign in to Meridian</h1>
            <p>Open your investigation workspace.</p>
          </div>
          <Field label="Login token">
            <input
              type="password"
              name="token"
              autoComplete="off"
              placeholder="Enter your token"
              required
            />
            <small>
              Use the Token value. The Token ID is only for revocation.
            </small>
          </Field>
          <ErrorMessage message={issue} />
          <button className="primary" disabled={pending}>
            {pending ? "Signing in…" : "Sign in"}
            <ArrowRight />
          </button>
          <small className="line">
            <ShieldCheck />
            {notice}
          </small>
        </form>
      </div>
    </main>
  );
}
export function AppShell({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<Identity | null>(),
    [error, setError] = useState("");
  const path = usePathname();
  useEffect(() => {
    const expired = (event: Event) => {
      setError(
        (event as CustomEvent<string>).detail ||
          "Your session ended. Sign in again.",
      );
      setUser(null);
    };
    const channel = new BroadcastChannel("meridian-auth");
    channel.onmessage = () => window.location.reload();
    window.addEventListener("expired", expired);
    return () => {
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
    const c = new BroadcastChannel("meridian-auth");
    c.postMessage("reset");
    c.close();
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
      key={user.user_id + user.role}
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
          const href =
            i === 0
              ? "/overview" + (id ? "?caseId=" + id : "")
              : i === 1
                ? "/cases/new"
                : id
                  ? "/cases/" + id + "/" + key
                  : "";
          const link = (
            <>
              <Icon />
              <span>{label}</span>
            </>
          );
          return href ? (
            <Link
              key={key}
              href={href}
              title={label}
              aria-label={label}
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
          <span>{role}</span>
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
    query = useSearchParams(),
    router = useRouter();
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
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const value = String(
                  new FormData(e.currentTarget).get("case"),
                ).trim();
                if (!z.uuid().safeParse(value).success)
                  return setMessage(
                    "Enter a valid Case ID (UUID). Use the full ID copied from the case header.",
                  );
                setMessage("");
                e.currentTarget.reset();
                router.push("/cases/" + value.toLowerCase() + "/investigation");
              }}
            >
              <input
                name="case"
                aria-label="Open case by ID"
                placeholder="Open by full case ID"
                required
              />
              <button className="bare" aria-label="Open case">
                <ArrowRight />
              </button>
            </form>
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
