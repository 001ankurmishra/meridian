import { useState } from "react";
import { Sparkles } from "lucide-react";
import { Draft, Report, eligible } from "@/lib/contracts";
import { useCase } from "@/components/shell";
import { Alert, ErrorMessage } from "@/components/ui";
import { generate, retryNarrative } from "./actions";
export function DraftContent({ value: d }: { value: Draft }) {
  const p = d.policy_provenance;
  return (
    <>
      <strong>
        {d.model_identifier === "deterministic-mock-v1"
          ? "Offline deterministic mock"
          : "AI-generated, non-authoritative"}
      </strong>
      <small>
        Model · {d.model_identifier} · Prompt version · {d.prompt_version}
        <br />
        Package hash · <code>{d.package_hash}</code>
      </small>
      {d.status === "DRAFT" && d.draft ? (
        <>
          {(["summary", "explanations"] as const).map((k) => (
            <div key={k} className="stack">
              <h3>
                {k === "summary" ? "Summary claims" : "Explanation claims"}
              </h3>
              {!d.draft?.[k].length && (
                <p>
                  No {k === "summary" ? "summary" : "explanation"} claims
                  provided.
                </p>
              )}
              {d.draft?.[k].map((c, i) => (
                <article key={i}>
                  {c.text}
                  <br />
                  <small>
                    Kind · {c.kind} · Passage · {c.passage_id}
                    <br />
                    Evidence IDs ·{" "}
                    <code>{c.evidence_ids.join(", ") || "None"}</code>
                  </small>
                </article>
              ))}
            </div>
          ))}
          <p>Uncertainty · {d.draft.uncertainty}</p>
        </>
      ) : (
        <Alert tone="warning">
          {d.status} · {d.reason}
          {d.status === "ABSTAIN"
            ? " — No substantive claims were generated."
            : ""}
        </Alert>
      )}
      <h3>Limitations</h3>
      {d.limitations.length ? (
        <ul>
          {d.limitations.map((l, i) => (
            <li key={i}>{l}</li>
          ))}
        </ul>
      ) : (
        <p>None supplied.</p>
      )}
      {p && (
        <details>
          <summary>Policy provenance</summary>
          <p>Registry version · {p.registry_version}</p>
          <code>Registry hash · {p.registry_hash}</code>
          {p.chunks.map((c) => (
            <p key={c.chunk_id}>
              {c.document_title} · <code>{c.chunk_id}</code>
            </p>
          ))}
        </details>
      )}
    </>
  );
}
export function DraftPanel({ data }: { data: Report }) {
  const { id, state, update } = useCase(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const run = data.investigation_run_id;
  const saved = state.draft?.run_id === run ? state.draft : data.narrative;
  return (
    <section className="card stack draft">
      <div className="split">
        <h2 className="line">
          <Sparkles />
          Copilot investigation draft
        </h2>
        {eligible(data.evidence_completeness_status) && run && (!saved || saved.status === "UNAVAILABLE") ? (
          <button
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              setError("");
              try {
                const draft = data.narrative ? await retryNarrative(id, run) : await generate(id, run);
                update({ draft, report: { ...data, narrative: draft } });
              } catch (e) {
                setError((e as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            {busy ? "Generating…" : saved ? "Retry narrative" : "Generate draft"}
          </button>
        ) : !saved ? (
          <Alert>
            Copilot draft is unavailable because the investigation run is not in
            a completed or evaluated terminal state.
          </Alert>
        ) : null}
      </div>
      <p>
        Supplementary, non-authoritative. Verify all claims against the report
        before human review.
      </p>
      <ErrorMessage message={error} />
      {saved && <DraftContent value={saved} />}
    </section>
  );
}
