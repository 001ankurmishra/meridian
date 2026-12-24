"use client";
import { useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Search, X, ArrowRight } from "lucide-react";
import { z } from "zod";
import { request } from "@/lib/client";
import { CaseId, Empty, ErrorMessage, Loading, StatusBadge } from "./ui";

const resultSchema = z.object({
  matches: z.array(
    z.object({
      customer_id: z.uuid().nullable(),
      customer_name: z.string(),
      case_id: z.uuid(),
      case_status: z.string(),
    }),
  ),
  next_offset: z.number().int().positive().nullable(),
});
type Results = z.infer<typeof resultSchema>;
const investigation = (id: string) => "/cases/" + id + "/investigation";

export function CaseSearch({ clearMessage }: { clearMessage: () => void }) {
  const router = useRouter();
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Results>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const generation = useRef(0);

  async function search(offset: number) {
    const current = ++generation.current;
    setBusy(true);
    setError("");
    try {
      const data = await request("cases/search", resultSchema, "POST", {
        query: query.trim(),
        offset,
      });
      if (current === generation.current)
        setResults((prev) => ({
          ...data,
          matches:
            offset && prev ? [...prev.matches, ...data.matches] : data.matches,
        }));
    } catch (e) {
      if (current === generation.current) setError((e as Error).message);
    } finally {
      if (current === generation.current) setBusy(false);
    }
  }
  const groups = new Map<string, Results["matches"]>();
  for (const match of results?.matches ?? []) {
    const groupKey = match.customer_id ?? match.case_id;
    const group = groups.get(groupKey) ?? [];
    group.push(match);
    groups.set(groupKey, group);
  }
  return (
    <>
      <form
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          clearMessage();
          const value = query.trim();
          if (!value) return;
          if (z.uuid().safeParse(value).success) {
            router.push(investigation(value.toLowerCase()));
            setQuery("");
            return;
          }
          dialog.current?.showModal();
          void search(0);
        }}
      >
        <input
          type="search"
          aria-label="Search by case ID or customer name"
          placeholder="Case ID or customer name"
          autoComplete="off"
          maxLength={200}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          required
        />
        <button
          className="bare"
          aria-label="Search cases"
          disabled={!query.trim()}
        >
          <Search />
        </button>
      </form>
      <dialog
        className="case-results"
        ref={dialog}
        aria-labelledby="search-heading"
        onClose={() => {
          generation.current++;
          setBusy(false);
          setResults(undefined);
          setError("");
        }}
      >
        <div className="stack">
          <div className="split">
            <h2 id="search-heading">Case search</h2>
            <button
              className="bare"
              aria-label="Close search"
              onClick={() => dialog.current?.close()}
            >
              <X />
            </button>
          </div>
          <p>
            Results for <strong>“{query.trim()}”</strong>
          </p>
          <ErrorMessage message={error} />
          {results && !results.matches.length && (
            <Empty>
              No accessible cases found. Check the case ID or try part of the
              customer’s name.
            </Empty>
          )}
          {Array.from(groups, ([customerId, rows]) => (
            <section className="card stack" key={customerId}>
              <div>
                <h3>{rows[0].customer_name}</h3>
                <span>
                  Customer ID · <code>{rows[0].customer_id ?? "Unavailable"}</code>
                </span>
              </div>
              {rows.map((row) => (
                <div className="split search-row" key={row.case_id}>
                  <span>
                    Case <CaseId id={row.case_id} />
                  </span>
                  <StatusBadge value={row.case_status} />
                  <Link
                    className="button"
                    href={investigation(row.case_id)}
                    aria-label={"Open case " + row.case_id}
                    onClick={() => {
                      dialog.current?.close();
                      setQuery("");
                    }}
                  >
                    Open case <ArrowRight />
                  </Link>
                </div>
              ))}
            </section>
          ))}
          {busy ? (
            <Loading>Searching cases…</Loading>
          ) : results?.next_offset || error ? (
            <button onClick={() => void search(results?.next_offset ?? 0)}>
              {error ? "Try again" : "Show more cases"}
            </button>
          ) : null}
        </div>
      </dialog>
    </>
  );
}
