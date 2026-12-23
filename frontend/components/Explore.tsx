"use client";
import { useState, useRef, useEffect } from "react";
import { Reader } from "./Reader";
import Link from "next/link";
import { API_BASE, resolveOperativeRule } from "@/lib/api";

export type Doc = {
  document_id: string;
  title: string;
  status: string;
  publication_date?: string;
  effective_date?: string;
  source_type?: string;
  binding_status?: string;
  section_count: number;
  chunk_count: number;
};
type Edge = {
  mention?: { document_id: string; page: number; exact_snippet: string };
  matches?: {
    topic: string;
    quotes: { document_id: string; page: number; exact_snippet: string }[];
  }[];
  relationship_id: string;
  source_document_id: string;
  target_document_id: string;
  relationship_type: string;
  effective_from?: string;
  effective_date?: string;
  metadata?: { scope?: string; origin?: string };
};
type Library = { docs: Doc[]; edges: Edge[] };
const neat = (title: string) =>
  title.replace(/^RBI .*? — /, "").replaceAll("_", " ");
const pretty = (word: string) => word.replaceAll("_", " ").toLowerCase();
const date = (day?: string) => day?.slice(0, 10) || "Undated";
const href = (id: string) => "/documents/" + id;
const palette = [
  "#76e7c6",
  "#86bdff",
  "#f5b676",
  "#bfadff",
  "#f2a7c9",
  "#79cada",
];
const tone = (s: string) =>
  s === "CURRENT" ? palette[0] : s === "GUIDANCE" ? palette[1] : palette[2];

export function Analytics({ docs }: { docs: Doc[] }) {
  type Usage = {
    requests: number;
    abstained: number;
    median: number | null;
    p95: number | null;
    latencies: number[];
  };
  const [stats, setStats] = useState<Usage | null>(),
    [filter, setFilter] = useState("");
  const [metric, setMetric] = useState<"source_type" | "status">("source_type");
  useEffect(() => {
    const c = new AbortController();
    fetch(API_BASE + "/workspace/activity", {
      signal: c.signal,
      cache: "no-store",
    })
      .then((r) => (r.ok ? r.json() : null))
      .then(setStats)
      .catch(() => {
        if (!c.signal.aborted) setStats(null);
      });
    return () => c.abort();
  }, []);
  const groups = Array.from(new Set(docs.map((d) => d[metric] || "Other")))
    .map((name) => ({
      name,
      count: docs.filter((d) => (d[metric] || "Other") === name).length,
    }))
    .sort((a, b) => b.count - a.count);

  const gradient = groups
    .map(({ count }, i) => {
      const start =
        (groups.slice(0, i).reduce((n, g) => n + g.count, 0) * 360) /
        docs.length;
      const angle = start + (count / docs.length) * 360;
      return palette[i % 6] + " " + start + "deg " + angle + "deg";
    })
    .join(",");
  const times = stats?.latencies || [],
    top = Math.max(1, ...times);
  const [point, setPoint] = useState<number>();
  return (
    <section className="analytics">
      <div className="panel">
        <header>
          <h2>Library mix</h2>
          <select
            aria-label="Group documents"
            value={metric}
            onChange={(e) => {
              setMetric(e.target.value as typeof metric);
              setFilter("");
            }}
          >
            <option value="source_type">By type</option>
            <option value="status">By status</option>
          </select>
        </header>
        <div className="mix">
          <div
            className="donut"
            style={{
              background: gradient
                ? "conic-gradient(" + gradient + ")"
                : "#283946",
            }}
          >
            <b>{docs.length}</b>
          </div>
          <div>
            {groups.map(({ name, count }, i) => (
              <button
                key={name}
                aria-pressed={filter === name}
                onClick={() => setFilter(filter === name ? "" : name)}
              >
                <i style={{ background: palette[i % 6] }} />
                {pretty(name)}
                <strong>{count}</strong>
              </button>
            ))}
          </div>
        </div>
        {filter &&
          docs
            .filter((d) => (d[metric] || "Other") === filter)
            .map((d) => (
              <Link
                className="docline"
                key={d.document_id}
                href={href(d.document_id)}
              >
                {d.title}
              </Link>
            ))}
      </div>
      <div className="panel">
        <header>
          <h2>Answer latency</h2>
          <Link href="/evaluation">Evaluation ↗</Link>
        </header>
        {stats === undefined ? (
          "Loading…"
        ) : !stats ? (
          "Activity unavailable"
        ) : !times.length ? (
          "No recorded requests yet."
        ) : (
          <>
            <div className="statrow">
              <strong>
                {stats.median?.toFixed(1)} ms <small>median</small>
              </strong>
              <strong>
                {stats.p95?.toFixed(1)} ms <small>p95</small>
              </strong>
            </div>
            <svg
              viewBox="0 0 400 96"
              role="img"
              aria-label="Logged latency in milliseconds, oldest to newest"
              onPointerMove={(e) => {
                const b = e.currentTarget.getBoundingClientRect();
                setPoint(
                  Math.min(
                    times.length - 1,
                    Math.max(
                      0,
                      Math.floor(
                        ((e.clientX - b.left) * times.length) / b.width,
                      ),
                    ),
                  ),
                );
              }}
              onPointerLeave={() => setPoint(undefined)}
            >
              {times.map((v, i) => (
                <rect
                  key={i}
                  x={(400 * i) / times.length}
                  y={94 - (90 * v) / top}
                  width={Math.max(1, 400 / times.length - 1)}
                  height={Math.max(1, (90 * v) / top)}
                  fill={point === i ? "#f5b676" : "#66cdb7"}
                >
                  <title>{v.toFixed(1)} ms</title>
                </rect>
              ))}
            </svg>
            <small>
              {point !== undefined
                ? "Request " +
                  (point + 1) +
                  " · " +
                  times[point].toFixed(2) +
                  " ms"
                : "Last " +
                  stats.requests +
                  " logged requests · " +
                  stats.abstained +
                  " abstentions"}
            </small>
            <p>Server timings include evaluation traffic.</p>
          </>
        )}
        <div className="toolbar">
          <Link href="/graph">Explore graph ↗</Link>
          <Link href="/timeline">View timeline ↗</Link>
        </div>
      </div>
    </section>
  );
}

export function Graph({ docs, edges }: Library) {
  const [kind, setKind] = useState(""),
    [focus, setFocus] = useState(
      edges[0]?.source_document_id || docs[0]?.document_id,
    ),
    [zoom, setZoom] = useState(1),
    [only, setOnly] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const drag = useRef<number[]>([]);
  const [topic, setTopic] = useState("");
  const choices = Array.from(
    new Set(edges.flatMap((e) => e.matches?.map((m) => m.topic) || [])),
  ).sort();
  const shown = edges.filter(
    (e) =>
      (!kind || e.relationship_type === kind) &&
      (!topic || e.matches?.some((m) => m.topic === topic)),
  );
  const linked = shown.filter((e) =>
    [e.source_document_id, e.target_document_id].includes(focus),
  );
  const near = new Set([
    focus,
    ...linked.flatMap((e) => [e.source_document_id, e.target_document_id]),
  ]);
  const doc = docs.find((d) => d.document_id === focus);
  const connected = new Set(
    shown.flatMap((e) => [e.source_document_id, e.target_document_id]),
  );
  const nodes = docs
    .filter((d) => !only || near.has(d.document_id))
    .sort(
      (a, b) =>
        Number(connected.has(b.document_id)) -
        Number(connected.has(a.document_id)),
    );
  const coords = new Map(
    nodes.map((d, i) => [
      d.document_id,
      { x: 138 + (i % 3) * 285, y: 88 + Math.floor(i / 3) * 161 },
    ]),
  );
  const height = Math.max(340, Math.ceil(nodes.length / 3) * 161 + 30);
  if (!doc) return <p>Upload documents to explore connections.</p>;
  return (
    <>
      <div className="toolbar">
        <select
          aria-label="Relationship type"
          value={kind}
          onChange={(e) => {
            setKind(e.target.value);
            setTopic("");
          }}
        >
          <option value="">All link types</option>
          {Array.from(new Set(edges.map((e) => e.relationship_type))).map(
            (k) => (
              <option key={k} value={k}>
                {pretty(k)}
              </option>
            ),
          )}
        </select>
        {choices.length > 0 && (
          <select
            aria-label="Shared topic"
            value={topic}
            onChange={(e) => {
              setKind("");
              setTopic(e.target.value);
              const edge = edges.find((x) =>
                x.matches?.some((m) => m.topic === e.target.value),
              );
              if (edge) setFocus(edge.source_document_id);
            }}
          >
            <option value="">All topics</option>
            {choices.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        )}
        <label>
          <input
            type="checkbox"
            checked={only}
            onChange={(e) => setOnly(e.target.checked)}
          />{" "}
          Selected neighbourhood
        </label>
        <button onClick={() => setZoom(Math.max(0.5, zoom - 0.15))}>−</button>
        {Math.round(zoom * 100)}%
        <button onClick={() => setZoom(Math.min(2.5, zoom + 0.15))}>+</button>
        <button
          onClick={() => {
            setZoom(1);
            viewport.current?.scrollTo(0, 0);
          }}
        >
          Reset view
        </button>
        <Link href="/relationships">Manage links ↗</Link>
      </div>
      <div className="exploreGrid">
        <section className="panel">
          <header>
            <h2>{nodes.length} documents</h2>
            <small>{only ? linked.length : shown.length} visible links</small>
          </header>
          <div
            className="map"
            ref={viewport}
            onPointerDown={(e) => {
              if ((e.target as Element).closest("button")) return;
              drag.current = [
                e.clientX + e.currentTarget.scrollLeft,
                e.clientY + e.currentTarget.scrollTop,
              ];
              e.currentTarget.setPointerCapture(e.pointerId);
            }}
            onPointerMove={(e) => {
              if (
                drag.current.length &&
                e.currentTarget.hasPointerCapture(e.pointerId)
              )
                e.currentTarget.scrollTo(
                  drag.current[0] - e.clientX,
                  drag.current[1] - e.clientY,
                );
            }}
            onLostPointerCapture={() => (drag.current = [])}
          >
            <div
              style={{
                width: 850 * zoom,
                height: height * zoom,
                overflow: "hidden",
              }}
            >
              <div
                style={{
                  width: 850,
                  height,
                  position: "relative",
                  transform: "scale(" + zoom + ")",
                  transformOrigin: "top left",
                }}
              >
                <svg width="850" height={height} aria-hidden="true">
                  <defs>
                    <marker
                      id="tip"
                      viewBox="0 0 10 10"
                      refX="9"
                      refY="5"
                      markerWidth="6"
                      markerHeight="6"
                      orient="auto"
                    >
                      <path d="M0 0 L10 5 L0 10Z" fill="#77e6cc" />
                    </marker>
                  </defs>
                  {shown.map((e) => {
                    const a = coords.get(e.source_document_id),
                      b = coords.get(e.target_document_id);
                    if (!a || !b) return null;
                    const dx = b.x - a.x,
                      dy = b.y - a.y,
                      f = 1 / Math.max(Math.abs(dx) / 100, Math.abs(dy) / 46);
                    const bend =
                      (Math.abs(dx) > 290 && !dy ? -115 : 0) +
                      (e.matches ? 36 : e.mention ? -36 : 0);
                    return (
                      <path
                        key={e.relationship_id}
                        d={[
                          "M",
                          a.x + dx * f,
                          a.y + dy * f,
                          "Q",
                          (a.x + b.x) / 2 +
                            (!dx ? (Math.abs(dy) > 165 ? 220 : 0) + bend : 0),
                          (a.y + b.y) / 2 + bend,
                          b.x - dx * f,
                          b.y - dy * f,
                        ].join(" ")}
                        fill="none"
                        stroke={linked.includes(e) ? "#77e6cc" : "#55798c"}
                        strokeWidth="2.5"
                        strokeDasharray={
                          e.matches ? "6 5" : e.mention ? "2 4" : undefined
                        }
                        markerEnd={e.matches ? undefined : "url(#tip)"}
                      />
                    );
                  })}
                </svg>
                {nodes.map((d) => {
                  const pt = coords.get(d.document_id)!;
                  return (
                    <button
                      key={d.document_id}
                      className="vertex"
                      style={{
                        left: pt.x - 98,
                        top: pt.y - 44,
                        borderColor: near.has(d.document_id)
                          ? tone(d.status)
                          : undefined,
                      }}
                      aria-pressed={focus === d.document_id}
                      title={d.title}
                      onClick={() => setFocus(d.document_id)}
                    >
                      <small style={{ color: tone(d.status) }}>
                        {d.status}
                      </small>
                      <b>{neat(d.title)}</b>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
          <small>
            Drag to pan. Solid arrows show recorded links. Dotted arrows
            identify title mentions. Dashed lines connect shared topics. Only
            recorded version links affect precedence.
          </small>
        </section>
        <section className="panel">
          <small style={{ color: tone(doc.status) }}>{doc.status}</small>
          <h2>{doc.title}</h2>
          <p>
            {pretty(doc.source_type || "document")} ·{" "}
            {date(doc.publication_date)}
          </p>
          <p>
            {doc.chunk_count} passages · {doc.section_count} sections
          </p>
          <div className="toolbar">
            <Link href={href(focus)}>Open & ask ↗</Link>
            <Link href={"/timeline?doc=" + focus}>Dates ↗</Link>
          </div>
          <h3>Connections</h3>
          {!linked.length && <p>No links for this selection.</p>}
          {linked.map((e) => {
            const from = e.source_document_id === focus;
            const other = from ? e.target_document_id : e.source_document_id;
            return (
              <div className="excerpt" key={e.relationship_id}>
                <small>
                  {e.matches ? "Topic match" : from ? "Outgoing" : "Incoming"} ·{" "}
                  {pretty(e.relationship_type)}
                </small>
                <button onClick={() => setFocus(other)}>
                  {docs.find((d) => d.document_id === other)?.title || other}
                </button>
                {e.mention ? (
                  <div>
                    <p>{e.mention.exact_snippet}</p>
                    <Reader
                      source={{
                        ...e.mention,
                        title:
                          docs.find(
                            (d) => d.document_id === e.source_document_id,
                          )?.title || "Source",
                      }}
                      label={"Check mention · p. " + e.mention.page}
                    />
                  </div>
                ) : e.matches ? (
                  e.matches
                    .filter((m) => !topic || m.topic === topic)
                    .map((m) => (
                      <details key={m.topic}>
                        <summary>{m.topic}</summary>
                        {m.quotes.map((q) => (
                          <div key={q.document_id}>
                            <p>…{q.exact_snippet}…</p>
                            <Reader
                              source={{
                                ...q,
                                title:
                                  docs.find(
                                    (d) => d.document_id === q.document_id,
                                  )?.title || "Source",
                              }}
                              label={
                                (q.document_id === focus
                                  ? "Selected"
                                  : "Related") +
                                " · p. " +
                                q.page
                              }
                            />
                          </div>
                        ))}
                      </details>
                    ))
                ) : (
                  <p>
                    {date(e.effective_from || e.effective_date)} ·{" "}
                    {e.metadata?.origin || "Recorded"}
                  </p>
                )}
                <p>{e.metadata?.scope}</p>
              </div>
            );
          })}
        </section>
      </div>
    </>
  );
}

export function Timeline({
  docs,
  edges,
  initial,
}: Library & { initial: string }) {
  const [id, setId] = useState(initial),
    [kind, setKind] = useState(""),
    [day, setDay] = useState(""),
    [asc, setAsc] = useState(false);
  const [result, setResult] = useState("");
  const ticket = useRef(0);
  const events = [
    ...docs.flatMap((d) =>
      [
        ["Published", d.publication_date],
        ["Effective", d.effective_date],
      ]
        .filter(([, value]) => value)
        .map(([type, value]) => ({
          type: type!,
          when: date(value),
          ids: [d.document_id],
          note: "",
        })),
    ),
    ...edges.map((e) => ({
      type: pretty(e.relationship_type),
      when: date(e.effective_from || e.effective_date),
      ids: [e.source_document_id, e.target_document_id],
      note: e.metadata?.scope || "",
    })),
  ];
  const filtered = events
    .filter(
      (e) =>
        (!id || e.ids.includes(id)) &&
        (!kind || e.type === kind) &&
        (!day || e.when <= day),
    )
    .sort((a, b) => (asc ? 1 : -1) * a.when.localeCompare(b.when));
  function clear() {
    ticket.current++;
    setResult("");
  }
  async function resolve() {
    const key = ++ticket.current;
    setResult("Checking…");
    try {
      const data = await resolveOperativeRule(id, day);
      if (key === ticket.current)
        setResult(
          [
            data.operative_document?.title || "No operative document resolved",
            ...(data.scope_notes || []),
          ].join(" · "),
        );
    } catch {
      if (key === ticket.current) setResult("Resolution unavailable.");
    }
  }
  return (
    <>
      <div className="toolbar">
        <select
          aria-label="Filter documents"
          value={id}
          onChange={(e) => {
            setId(e.target.value);
            clear();
          }}
        >
          <option value="">All documents</option>
          {docs.map((d) => (
            <option key={d.document_id} value={d.document_id}>
              {d.title}
            </option>
          ))}
        </select>
        <select
          aria-label="Event type"
          value={kind}
          onChange={(e) => setKind(e.target.value)}
        >
          <option value="">All events</option>
          {Array.from(new Set(events.map((e) => e.type))).map((t) => (
            <option key={t}>{t}</option>
          ))}
        </select>
        <label>
          Through{" "}
          <input
            type="date"
            value={day}
            onChange={(e) => {
              setDay(e.target.value);
              clear();
            }}
          />
        </label>
        <button onClick={() => setAsc(!asc)}>
          {asc ? "Oldest first" : "Newest first"}
        </button>
        <button disabled={!id} onClick={resolve}>
          Resolve on {day || "today’s date"}
        </button>
      </div>
      {result && (
        <div className="panel" role="status">
          {result}
        </div>
      )}
      <p>
        {filtered.length} events · Select a document and date to check the
        operative version.
      </p>
      <div className="chronology">
        {filtered.map((e, i) => (
          <article key={i}>
            <time>{e.when}</time>
            <div>
              <small>{e.type}</small>
              {e.ids.map((k) => (
                <Link className="docline" key={k} href={href(k)}>
                  {docs.find((d) => d.document_id === k)?.title || k}
                </Link>
              ))}
              <p>{e.note}</p>
              <button
                onClick={() => {
                  setId(e.ids[e.ids.length - 1]);
                  setDay(e.when === "Undated" ? "" : e.when);
                  clear();
                }}
              >
                Focus on this event
              </button>
            </div>
          </article>
        ))}
      </div>
    </>
  );
}
