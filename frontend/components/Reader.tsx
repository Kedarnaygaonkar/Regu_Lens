"use client";
import { useEffect, useRef, useState } from "react";
import type { PDFDocumentProxy, RenderTask, TextLayer } from "pdfjs-dist";
import { API_BASE } from "@/lib/api";

type Source = {
  document_id: string;
  title: string;
  page?: number;
  exact_snippet?: string;
};
const normal = (s: string) =>
  s
    .normalize("NFKC")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]/gu, "");

export function Reader({
  source,
  label = "Open original PDF",
}: {
  source: Source;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className="smallAction" onClick={() => setOpen(true)}>
        {label}
      </button>
      {open && <Viewer source={source} close={() => setOpen(false)} />}
    </>
  );
}

function Viewer({ source, close }: { source: Source; close: () => void }) {
  const url =
    API_BASE +
    "/documents/" +
    encodeURIComponent(source.document_id) +
    "/original";
  const modal = useRef<HTMLDialogElement>(null),
    stage = useRef<HTMLDivElement>(null);
  const [pdf, setPdf] = useState<PDFDocumentProxy>(),
    [page, setPage] = useState(source.page || 1),
    [zoom, setZoom] = useState(100);
  const [query, setQuery] = useState(""),
    [highlight, setHighlight] = useState(source.exact_snippet || "");
  const [msg, setMsg] = useState("Loading original…"),
    [error, setError] = useState(""),
    [searching, setSearching] = useState(false);
  const [searchNote, setSearchNote] = useState("");
  const searchId = useRef(0);
  const [ocr, setOcr] = useState<{ page: number; needle: string }>();
  const scanUrl = url.replace(/original$/, "ocr/") + page;
  useEffect(() => {
    const generation = searchId;
    modal.current?.showModal();
    let active = true,
      dispose: () => void = () => {};
    const controller = new AbortController();
    (async () => {
      const lib = await import("pdfjs-dist");
      lib.GlobalWorkerOptions.workerSrc = new URL(
        "pdfjs-dist/build/pdf.worker.min.mjs",
        import.meta.url,
      ).toString();
      if (!active) return;
      const response = await fetch(url, {
        signal: controller.signal,
        cache: "no-store",
      });
      if (!response.ok) throw new Error((await response.json()).detail);
      const data = await response.arrayBuffer();
      if (!active) return;
      const task = lib.getDocument({
        data,
        enableXfa: false,
        stopAtErrors: true,
      });
      dispose = () => {
        void task.destroy();
      };
      const doc = await task.promise;
      if (active) {
        setPage((n) => Math.max(1, Math.min(n, doc.numPages)));
        setPdf(doc);
      }
    })().catch((e) => {
      if (active) setError(e.message || "Cannot load PDF");
    });
    return () => {
      active = false;
      controller.abort();
      dispose();
      generation.current++;
    };
  }, [url]);
  useEffect(() => {
    const host = stage.current;
    if (!pdf || !host) return;
    let active = true,
      render: RenderTask | undefined,
      layer: TextLayer | undefined;
    const controller = new AbortController();
    host.replaceChildren();
    host.scrollTo(0, 0);
    (async () => {
      const lib = await import("pdfjs-dist");
      if (!active) return;
      setMsg("Rendering page…");
      const sheet = await pdf.getPage(page);
      if (!active) return;
      const base = sheet.getViewport({ scale: 1 });
      const scale = Math.min(
        4,
        ((Math.max(300, host.clientWidth - 32) / base.width) * zoom) / 100,
        3800 / Math.max(base.width, base.height),
      );
      const viewport = sheet.getViewport({ scale });
      const paper = document.createElement("div"),
        canvas = document.createElement("canvas"),
        text = document.createElement("div");
      paper.className = "paper";
      text.className = "pdfText";
      paper.style.setProperty("--total-scale-factor", String(scale));
      paper.style.width = viewport.width + "px";
      paper.style.height = viewport.height + "px";
      const ratio = Math.min(
        2,
        devicePixelRatio,
        4096 / Math.max(viewport.width, viewport.height),
      );
      canvas.width = Math.round(viewport.width * ratio);
      canvas.height = Math.round(viewport.height * ratio);
      canvas.style.width = "100%";
      paper.append(canvas, text);
      host.append(paper);
      render = sheet.render({
        canvas,
        viewport,
        transform: [ratio, 0, 0, ratio, 0, 0],
      });
      layer = new lib.TextLayer({
        viewport,
        container: text,
        textContentSource: sheet.streamTextContent(),
      });
      await Promise.all([render.promise, layer.render()]);
      if (!active) return;
      // Match across text runs and PDF line breaks, preserving original glyph positions.
      if (ocr?.page === page) {
        setMsg("Reading this page with OCR…");
        const result = await fetch(scanUrl, {
          signal: controller.signal,
          cache: "no-store",
        });
        if (!result.ok) {
          const err = await result.json();
          if (active) setMsg(err.detail || "OCR unavailable.");
          return;
        }
        const words: {
          text: string;
          x: number;
          y: number;
          w: number;
          h: number;
        }[] = await result.json();
        if (!active) return;
        let full = "";
        const boxes = words.map((word) => {
          const start = full.length;
          full += normal(word.text);
          return { ...word, start, end: full.length };
        });
        const needle = normal(ocr.needle);
        const pos = needle ? full.indexOf(needle) : -1;
        if (pos < 0) {
          setMsg("No OCR match. Try a shorter phrase.");
          return;
        }
        for (const box of boxes) {
          if (box.end <= pos || box.start >= pos + needle.length) continue;
          const mark = document.createElement("mark");
          mark.title = box.text;
          Object.assign(mark.style, {
            position: "absolute",
            left: 100 * box.x + "%",
            top: 100 * box.y + "%",
            width: 100 * box.w + "%",
            height: 100 * box.h + "%",
            background: "#ffc80066",
          });
          paper.append(mark);
        }
        paper
          .querySelector("mark")
          ?.scrollIntoView({ block: "center", inline: "center" });
        setMsg("First OCR match · verify against the scan.");
        return;
      }
      const needle = normal(highlight);
      if (!needle) {
        setMsg("Original page");
        return;
      }
      let joined = "";
      const ranges = layer.textDivs.map((span) => {
        const start = joined.length,
          offsets: number[] = [];
        let offset = 0;
        for (const char of span.textContent || "") {
          const key = normal(char);
          joined += key;
          for (let j = 0; j < key.length; j++) offsets.push(offset);
          offset += char.length;
        }
        return { span, start, end: joined.length, offsets };
      });
      let pos = joined.indexOf(needle),
        count = 0;
      const hits: number[] = [];
      while (pos >= 0 && count < 300) {
        hits.push(pos);
        count++;
        pos = joined.indexOf(needle, pos + needle.length);
      }
      for (const { span, start, end, offsets } of ranges) {
        if (!offsets.length) continue;
        const raw = span.textContent || "";
        let last = 0;
        const fragment = document.createDocumentFragment();
        for (const hit of hits) {
          if (hit >= end || hit + needle.length <= start) continue;
          const from = offsets[Math.max(0, hit - start)],
            tail = offsets[Math.min(end, hit + needle.length) - start - 1],
            to = tail + (raw.codePointAt(tail)! > 65535 ? 2 : 1);
          const mark = document.createElement("mark");
          mark.textContent = raw.slice(from, to);
          fragment.append(raw.slice(last, from), mark);
          last = to;
        }
        if (last) {
          fragment.append(raw.slice(last));
          span.replaceChildren(fragment);
        }
      }
      const first = text.querySelector("mark");
      if (first) {
        host.scrollTop =
          first.getBoundingClientRect().top -
          host.getBoundingClientRect().top -
          host.clientHeight / 3;
        host.scrollLeft =
          first.getBoundingClientRect().left -
          host.getBoundingClientRect().left -
          host.clientWidth / 3;
      }
      setMsg(
        count
          ? count +
              (count === 300 ? "+" : "") +
              " text match" +
              (count === 1 ? "" : "es") +
              " on this page"
          : "No text match on this page. Scanned pages or OCR may differ.",
      );
    })().catch(() => {
      if (active)
        setMsg(
          "This page could not be rendered. Download the original to inspect it.",
        );
    });
    return () => {
      active = false;
      controller.abort();
      render?.cancel();
      layer?.cancel();
    };
  }, [pdf, page, zoom, highlight, ocr, scanUrl]);
  async function find() {
    const needle = normal(query);
    if (!pdf || !needle) return;
    const id = ++searchId.current;
    setOcr(undefined);
    setSearching(true);
    setSearchNote("");
    try {
      for (let i = 0; i < pdf.numPages; i++) {
        const n =
          ((page - 1 + i + (query === highlight ? 1 : 0)) % pdf.numPages) + 1;
        const content = await (await pdf.getPage(n)).getTextContent();
        if (id !== searchId.current) return;
        if (
          normal(
            content.items.map((x) => ("str" in x ? x.str : "")).join(""),
          ).includes(needle)
        ) {
          setHighlight(query);
          setPage(n);
          return;
        }
      }
      setSearchNote("No matching page found.");
    } catch {
      if (id === searchId.current) setSearchNote("PDF search unavailable.");
    } finally {
      if (id === searchId.current) setSearching(false);
    }
  }
  return (
    <dialog
      className="reader"
      ref={modal}
      aria-label="PDF evidence viewer"
      onCancel={close}
    >
      <header>
        <b>{source.title}</b>
        <button className="smallAction" onClick={close}>
          Close ✕
        </button>
      </header>
      {error ? (
        <p role="alert">{error}</p>
      ) : (
        <>
          <div className="toolbar">
            <button
              disabled={!pdf || page <= 1}
              onClick={() => setPage(page - 1)}
            >
              Previous
            </button>
            <label>
              Page{" "}
              <input
                type="number"
                min={1}
                max={pdf?.numPages}
                key={page}
                defaultValue={page}
                onKeyDown={(e) => {
                  if (e.key === "Enter") e.currentTarget.blur();
                }}
                onBlur={(e) => {
                  const n = Number(e.target.value);
                  if (pdf && Number.isInteger(n) && n >= 1 && n <= pdf.numPages)
                    setPage(n);
                  else e.target.value = String(page);
                }}
              />{" "}
              / {pdf?.numPages || "…"}
            </label>
            <button
              disabled={!pdf || page >= pdf.numPages}
              onClick={() => setPage(page + 1)}
            >
              Next
            </button>
            <button disabled={zoom <= 50} onClick={() => setZoom(zoom - 25)}>
              −
            </button>
            {zoom}%
            <button disabled={zoom >= 250} onClick={() => setZoom(zoom + 25)}>
              +
            </button>
            <a href={url} download>
              Download PDF
            </a>
            <button
              onClick={() =>
                document.fullscreenElement
                  ? document.exitFullscreen()
                  : modal.current?.requestFullscreen()
              }
            >
              Fullscreen
            </button>
          </div>
          <form
            className="toolbar"
            onSubmit={(e) => {
              e.preventDefault();
              void find();
            }}
          >
            <input
              placeholder="Find text in PDF"
              aria-label="Find text in PDF"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <button disabled={!pdf || !normal(query) || searching}>
              {searching ? "Searching…" : "Find next page"}
            </button>
            <button
              type="button"
              disabled={!pdf || searching || !normal(query || highlight)}
              onClick={() => {
                setSearchNote("");
                setOcr({ page, needle: query || highlight });
              }}
            >
              OCR this page
            </button>
            {source.exact_snippet && (
              <button
                type="button"
                disabled={searching}
                onClick={() => {
                  setOcr(undefined);
                  setPage(source.page || 1);
                  setHighlight(source.exact_snippet || "");
                  setSearchNote("");
                }}
              >
                Cited passage
              </button>
            )}
            <small role="status">{searchNote || msg}</small>
          </form>
          {source.exact_snippet && (
            <blockquote>{source.exact_snippet}</blockquote>
          )}
          <div ref={stage} className="pdfStage" />
        </>
      )}
    </dialog>
  );
}
