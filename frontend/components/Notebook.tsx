"use client";
import Link from "next/link";
import { useState, useSyncExternalStore } from "react";
import { Reader } from "./Reader";

type Ref = {
  document_id: string;
  title: string;
  page?: number;
  exact_snippet?: string;
  chunk_id?: string;
};
type Answer = {
  question: string;
  answer: string;
  status: string;
  citations: Ref[];
  retrieved_chunk_ids?: string[];
  supersession_notes?: unknown[];
  abstained: boolean;
  latency_ms: number;
  document_id_filter?: string;
};
type Entry = {
  id: string;
  time: number;
  data: Answer;
  imported?: boolean;
  star: boolean;
  asOf: string;
  history: boolean;
};
const key = "regulens.notebook.v1";
function raw() {
  try {
    return localStorage.getItem(key) || "[]";
  } catch {
    return "[]";
  }
}
function list(serial = raw()): Entry[] {
  try {
    const a = JSON.parse(serial);
    return Array.isArray(a)
      ? a.filter(
          (r) => r?.data?.question && r.id && Array.isArray(r.data.citations),
        )
      : [];
  } catch {
    return [];
  }
}
function subscribe(fn: () => void) {
  window.addEventListener("storage", fn);
  window.addEventListener(key, fn);
  return () => {
    window.removeEventListener("storage", fn);
    window.removeEventListener(key, fn);
  };
}
function write(rows: Entry[]) {
  try {
    localStorage.setItem(key, JSON.stringify(rows));
    window.dispatchEvent(new Event(key));
    return true;
  } catch {
    return false;
  }
}
function update(entry: Entry) {
  let n = 0;
  return write(
    [entry, ...list().filter((r) => r.id !== entry.id)].filter(
      (r) => r.star || ++n <= 60,
    ),
  );
}
export function remember(res: Answer, asOf = "", history = false) {
  const {
    question,
    answer,
    status,
    citations,
    abstained,
    latency_ms,
    document_id_filter,
  } = res;
  const entry = {
    id: crypto.randomUUID(),
    time: Date.now(),
    data: {
      question,
      answer,
      status,
      abstained,
      latency_ms,
      document_id_filter,
      citations: citations.map(
        ({ document_id, title, page, exact_snippet }) => ({
          document_id,
          title,
          page,
          exact_snippet,
        }),
      ),
    },
    asOf,
    history,
    star: false,
  };
  return { ...entry, written: update(entry) };
}
export function Bookmark({ entry }: { entry?: ReturnType<typeof remember> }) {
  const rows = list(useSyncExternalStore(subscribe, raw, () => "[]"));
  const [error, setError] = useState(false);
  if (!entry) return null;
  const saved = rows.find((r) => r.id === entry.id);
  return (
    <div className="toolbar">
      <button
        aria-pressed={!!saved?.star}
        onClick={() => setError(!update({ ...entry, star: !saved?.star }))}
      >
        {saved?.star ? "★ Bookmarked" : "☆ Bookmark answer"}
      </button>
      <Link href="/history">View history</Link>
      {(error || (!entry.written && !saved)) && (
        <span role="alert">Browser storage unavailable or full.</span>
      )}
    </div>
  );
}
function backup(rows: Entry[]) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([JSON.stringify(rows)], { type: "application/json" }),
  );
  link.download = "regulens-history.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
function validRow(row: Entry) {
  const text = (s: unknown) => typeof s === "string";
  const id = (s: unknown) =>
    typeof s === "string" && /^[a-zA-Z0-9_-]{1,128}$/.test(s);
  const d = row?.data;
  return (
    id(row?.id) &&
    Number.isFinite(row.time) &&
    Math.abs(row.time) < 8640000000000000 &&
    typeof row.star === "boolean" &&
    typeof row.history === "boolean" &&
    text(row.asOf) &&
    text(d?.question) &&
    text(d.answer) &&
    text(d.status) &&
    (d.document_id_filter == null || id(d.document_id_filter)) &&
    Array.isArray(d.citations) &&
    d.citations.every(
      (c: Ref) =>
        id(c?.document_id) &&
        text(c.title) &&
        (c.page == null || Number.isInteger(c.page)) &&
        (c.exact_snippet == null || text(c.exact_snippet)),
    )
  );
}
export function Notebook() {
  const rows = list(useSyncExternalStore(subscribe, raw, () => "[]")).sort(
    (a, b) => b.time - a.time,
  );
  const [saved, setSaved] = useState(false),
    [q, setQ] = useState(""),
    [error, setError] = useState(false);
  const [notice, setNotice] = useState("");
  async function restore(file: File) {
    try {
      if (file.size > 5000000) throw Error();
      const incoming = JSON.parse(await file.text());
      if (!Array.isArray(incoming) || !incoming.every(validRow)) throw Error();
      const merged = new Map(list().map((r) => [r.id, r]));
      const count = merged.size;
      for (const r of incoming)
        if (!merged.has(r.id)) merged.set(r.id, { ...r, imported: true });
      if (!write([...merged.values()])) throw Error();
      setNotice(
        "Imported " +
          (merged.size - count) +
          " snapshots. Existing entries kept.",
      );
    } catch {
      setNotice(
        "Import failed. Check the backup format, 5 MB limit and browser storage.",
      );
    }
  }
  const visible = rows.filter(
    (r) =>
      (!saved || r.star) &&
      (r.data.question + " " + r.data.answer)
        .toLowerCase()
        .includes(q.toLowerCase()),
  );
  return (
    <main className="desk lab">
      <h1>History & saved answers</h1>
      <p>
        This browser keeps your last 60 unsaved answers and your bookmarks here.
        These snapshots can become outdated. Removing them leaves server audit
        logs intact. Backups contain private text. Only import your own files.
      </p>
      <div className="toolbar">
        <button disabled={!rows.length} onClick={() => backup(rows)}>
          Export history
        </button>
        <label>
          Import history{" "}
          <input
            type="file"
            accept=".json"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void restore(f);
              e.target.value = "";
            }}
          />
        </label>
        <span role="status">{notice}</span>
        <button aria-pressed={!saved} onClick={() => setSaved(false)}>
          All answers ({rows.length})
        </button>
        <button aria-pressed={saved} onClick={() => setSaved(true)}>
          Bookmarks ({rows.filter((x) => x.star).length})
        </button>
        <input
          aria-label="Search history"
          placeholder="Search questions or answers"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <button
          disabled={!rows.some((x) => !x.star)}
          onClick={() => {
            if (confirm("Delete all unbookmarked answers in this browser?"))
              setError(!write(rows.filter((r) => r.star)));
          }}
        >
          Clear unsaved
        </button>
      </div>
      {error && <p role="alert">Could not save changes.</p>}
      {!visible.length && (
        <div className="panel">
          No matching answers. <Link href="/ask">Ask a question →</Link>
        </div>
      )}
      {visible.map(({ data: d, ...r }) => (
        <article key={r.id} className="panel">
          <small>
            {r.imported && "Imported · "}
            {new Date(r.time).toLocaleString()} · {d.status}{" "}
            {r.asOf && " · As of " + r.asOf}{" "}
            {r.history && " · Includes history"}
          </small>
          <h2>{d.question}</h2>
          <details>
            <summary>
              Read saved answer · {d.citations.length} citations
            </summary>
            <p className="snapshot">{d.answer}</p>
            {d.citations.map((c, i) => (
              <div key={i} className="excerpt">
                <Link href={"/documents/" + c.document_id}>
                  [E{i + 1}] {c.title} · p. {c.page || "—"}
                </Link>
                <p>{c.exact_snippet}</p>
                <Reader source={c} />
              </div>
            ))}
          </details>
          <div className="toolbar">
            <button
              onClick={() =>
                setError(!update({ ...r, data: d, star: !r.star }))
              }
            >
              {r.star ? "★ Remove bookmark" : "☆ Bookmark"}
            </button>
            <Link
              href={
                d.document_id_filter
                  ? "/documents/" + d.document_id_filter
                  : "/ask"
              }
              onClick={() => {
                try {
                  sessionStorage.setItem(
                    "regulens.replay",
                    JSON.stringify({
                      question: d.question,
                      asOf: r.asOf,
                      history: r.history,
                      scope: d.document_id_filter,
                    }),
                  );
                } catch {
                  setError(true);
                }
              }}
            >
              Reuse question
            </Link>
            <button
              onClick={() => {
                if (confirm("Delete this saved answer?"))
                  setError(!write(rows.filter((x) => x.id !== r.id)));
              }}
            >
              Delete
            </button>
          </div>
        </article>
      ))}
    </main>
  );
}
export function Pipeline({ response: r }: { response: Answer }) {
  const ids = new Set(r.retrieved_chunk_ids || []);
  const docs = new Set(r.citations.map((c) => c.document_id));
  const verified = r.citations.filter(
    (c) => c.chunk_id && ids.has(c.chunk_id) && c.exact_snippet,
  ).length;
  const stages = [
    ["Retrieval", ids.size + " passage IDs returned"],
    [
      "Version context",
      (r.supersession_notes?.length || 0) + " relationship notes",
    ],
    [
      "Citation check",
      verified +
        " of " +
        r.citations.length +
        " quotes linked to returned passages",
    ],
    ["Result", r.abstained ? "Abstained" : docs.size + " cited documents"],
  ];
  return (
    <details className="trace" open>
      <summary>Evidence trail · {r.latency_ms.toFixed(1)} ms</summary>
      <ol>
        {stages.map(([label, value], i) => (
          <li key={label}>
            <b>
              {i + 1}. {label}
            </b>
            {value}
          </li>
        ))}
      </ol>
      <small>
        Based on the API response. Passage IDs can be a subset of the search
        results. Check wording and applicability in the original.
      </small>
    </details>
  );
}
