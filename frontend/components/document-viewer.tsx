"use client";

import { useEffect, useState } from "react";
import { Download, ZoomIn, ZoomOut } from "lucide-react";
import { apiBlobUrl } from "@/lib/api";
import { useApi, ErrorBox, Loading } from "@/components/common";
import { Button } from "@/components/ui/button";

type PageInfo = { page_no: number; width: number; height: number; text_method: string; ocr_confidence: number | null; lines: { idx: number; text: string; bbox: number[] }[] };
export type Highlight = { page_no: number; bbox: number[]; label: string } | null;

function PageImage({ invoiceId, page, highlight, showText }: { invoiceId: string; page: PageInfo; highlight: Highlight; showText: boolean }) {
  const [url, setUrl] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  useEffect(() => {
    let revoke: string | null = null;
    apiBlobUrl(`/api/invoices/${invoiceId}/pages/${page.page_no}/image`).then((u) => { revoke = u; setUrl(u); }).catch(setErr);
    return () => { if (revoke) URL.revokeObjectURL(revoke); };
  }, [invoiceId, page.page_no]);
  const box = (b: number[]) => ({
    left: `${(b[0] / page.width) * 100}%`, top: `${(b[1] / page.height) * 100}%`,
    width: `${((b[2] - b[0]) / page.width) * 100}%`, height: `${((b[3] - b[1]) / page.height) * 100}%`,
  });
  const hl = highlight && highlight.page_no === page.page_no ? highlight : null;
  return (
    <div className="relative border bg-white shadow-sm">
      {err ? <ErrorBox error={err} /> : !url ? <Loading text={`Rendering page ${page.page_no}…`} /> : (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={url} alt={`Invoice page ${page.page_no}`} className="block w-full select-none" draggable={false} />
      )}
      {url && showText && page.lines.map((l) => (
        <div key={l.idx} title={l.text} className="absolute border border-sky-400/40 bg-sky-300/10" style={box(l.bbox)} />
      ))}
      {url && hl && (
        <div className="pointer-events-none absolute rounded-sm border-2 border-amber-500 bg-amber-300/30 ring-4 ring-amber-300/30" style={box(hl.bbox)}>
          <span className="absolute -top-5 left-0 whitespace-nowrap rounded bg-amber-500 px-1 text-[10px] font-medium text-white">{hl.label}</span>
        </div>
      )}
      <div className="absolute right-1 top-1 rounded bg-black/60 px-1.5 py-0.5 text-[10px] text-white">
        p{page.page_no} · {page.text_method === "ocr" ? `OCR (Tesseract)${page.ocr_confidence != null ? ` ${Math.round(page.ocr_confidence)}%` : ""}` : "PDF text layer"}
      </div>
    </div>
  );
}

export function DocumentViewer({ invoiceId, highlight, filename, scanStatus }: { invoiceId: string; highlight: Highlight; filename?: string; scanStatus?: string }) {
  const { data, error, isLoading } = useApi<PageInfo[]>(`/api/invoices/${invoiceId}/pages`);
  const [zoom, setZoom] = useState(100);
  const [showText, setShowText] = useState(false);
  async function download() {
    const u = await apiBlobUrl(`/api/invoices/${invoiceId}/document`);
    const a = document.createElement("a");
    a.href = u; a.download = filename || "invoice"; a.click();
    setTimeout(() => URL.revokeObjectURL(u), 5000);
  }
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between gap-2 border-b px-3 py-2 text-xs">
        <span className="truncate font-medium" title={filename}>{filename || "Source document"}</span>
        <div className="flex items-center gap-1">
          <label className="mr-2 flex items-center gap-1"><input type="checkbox" checked={showText} onChange={(e) => setShowText(e.target.checked)} /> text boxes</label>
          <Button variant="ghost" size="icon" aria-label="Zoom out" onClick={() => setZoom(Math.max(50, zoom - 25))}><ZoomOut className="h-4 w-4" /></Button>
          <span className="w-9 text-center tabular">{zoom}%</span>
          <Button variant="ghost" size="icon" aria-label="Zoom in" onClick={() => setZoom(Math.min(250, zoom + 25))}><ZoomIn className="h-4 w-4" /></Button>
          <Button variant="outline" size="sm" onClick={() => void download()} disabled={scanStatus === "infected"}><Download className="h-3.5 w-3.5" /> Original</Button>
        </div>
      </div>
      <div className="flex-1 overflow-auto bg-muted/60 p-3">
        {isLoading && <Loading />}
        <ErrorBox error={error} />
        {data && !data.length && <p className="p-4 text-sm text-muted-foreground">No rendered pages yet (the document may still be scanning or extracting, or was blocked).</p>}
        <div className="mx-auto space-y-3" style={{ width: `${zoom}%` }}>
          {data?.map((p) => <PageImage key={p.page_no} invoiceId={invoiceId} page={p} highlight={highlight} showText={showText} />)}
        </div>
      </div>
    </div>
  );
}
