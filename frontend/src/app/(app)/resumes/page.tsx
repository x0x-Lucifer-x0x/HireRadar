"use client";
import { useRef, useState } from "react";
import useSWR from "swr";
import { Upload } from "lucide-react";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge, Card, EmptyState, ErrorNote, Input, PageHeader, Skeleton } from "@/components/ui/primitives";
import { Switch } from "@/components/ui/switch";
import { api, apiBase, auth, fetcher } from "@/lib/api";
import type { Job, Resume } from "@/lib/types";
import { dateTime } from "@/lib/utils";

type View = { id: number; kind: "content" | "matches" | "compare" } | null;

export default function ResumeLibrary() {
  const { data, error, mutate } = useSWR<{ items: Resume[] }>("/resumes", fetcher, { refreshInterval: 15000 });
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [view, setView] = useState<View>(null);
  const [picked, setPicked] = useState<number[]>([]);
  const file = useRef<HTMLInputElement>(null);

  async function act(label: string, fn: () => Promise<unknown>) {
    setBusy(label); setErr(null);
    try { await fn(); await mutate(); } catch (e) { setErr(e); } finally { setBusy(null); }
  }
  const upload = (f: File) => act("upload", async () => {
    const fd = new FormData(); fd.append("file", f);
    const res = await fetch(`${apiBase}/api/v1/resumes/upload`, { method: "POST", body: fd, headers: { Authorization: `Bearer ${auth.get()}` } });
    if (!res.ok) throw new Error((await res.json().catch(() => null))?.error?.message ?? "Upload failed");
  });

  return (
    <>
      <PageHeader title="Resume library"
        description="Every resume in assets/resumes/ is read automatically. Originals are never edited, and a resume is only attached when it genuinely fits the job."
        actions={<>
          <input ref={file} type="file" hidden accept=".pdf,.docx,.txt,.md,.markdown,.tex"
            onChange={(e) => { const f = e.target.files?.[0]; if (f) upload(f); e.target.value = ""; }} />
          <Button onClick={() => act("scan", () => api("/resumes/scan", { method: "POST" }))} disabled={!!busy}>{busy === "scan" ? "Scanning…" : "Scan folder"}</Button>
          <Button variant="primary" onClick={() => file.current?.click()} disabled={!!busy}><Upload className="h-4 w-4" /> Upload resume</Button>
        </>} />
      <ErrorNote error={err ?? error} />
      {!data ? <Skeleton className="mt-4 h-40" /> : data.items.length === 0 ? (
        <div className="mt-4"><EmptyState title="No resumes found"
          body="Drop PDF, DOCX, TXT, Markdown or LaTeX files into assets/resumes/original/, or upload one here. They are processed within a couple of minutes." /></div>
      ) : (
        <>
          {picked.length >= 2 && <div className="mb-3"><Button variant="primary" size="sm" onClick={() => setView({ id: picked[0], kind: "compare" })}>Compare {picked.length} resumes</Button></div>}
          <div className="mt-4 space-y-3">
            {data.items.map((r) => (
              <Card key={r.id} className="p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="flex min-w-0 items-start gap-3">
                    <input type="checkbox" className="mt-1.5 h-4 w-4 accent-[#0E6B57]" aria-label={`Select ${r.filename} for comparison`}
                      checked={picked.includes(r.id)} onChange={(e) => setPicked(e.target.checked ? [...picked, r.id].slice(-4) : picked.filter((x) => x !== r.id))} />
                    <div className="min-w-0">
                      <h3 className="truncate text-[15px] font-semibold">{r.filename}</h3>
                      <p className="text-sm text-muted">{r.name ?? "Name not detected"}{r.graduation_year ? ` · graduating ${r.graduation_year}` : ""}</p>
                    </div>
                  </div>
                  <div className="flex items-center gap-3">
                    <Badge tone={r.index_status === "INDEXED" ? "good" : r.index_status === "FAILED" || r.index_status === "MISSING" ? "bad" : "warn"}>
                      {r.index_status === "INDEXED" ? "Indexed" : r.index_status === "FAILED" ? "Could not read" : r.index_status === "MISSING" ? "File missing" : "Pending"}</Badge>
                    <label className="flex items-center gap-2 text-sm text-muted">Use in applications
                      <Switch checked={r.enabled_for_automation} disabled={r.index_status !== "INDEXED" && !r.enabled_for_automation}
                        onCheckedChange={(v) => act("toggle", () => api(`/resumes/${r.id}`, { method: "PATCH", json: { enabled_for_automation: v } }))} aria-label="Use in applications" />
                    </label>
                  </div>
                </div>
                {r.last_error && <p className="mt-2 text-sm text-rose">{r.last_error}</p>}
                <div className="mt-3 flex flex-wrap items-center gap-1.5">
                  {r.tags.map((t) => <Badge key={t} tone="info">{t}</Badge>)}
                  <TagEditor r={r} onSave={(tags) => act("tags", () => api(`/resumes/${r.id}`, { method: "PATCH", json: { manual_tags: tags } }))} />
                </div>
                <div className="mt-3 grid gap-3 text-sm sm:grid-cols-3">
                  <div><p className="text-xs text-faint">Core skills</p><p className="text-muted">{r.core_skills.slice(0, 10).join(", ") || "—"}</p></div>
                  <div><p className="text-xs text-faint">Projects</p><p className="text-muted">{r.projects.slice(0, 4).join(", ") || "—"}</p></div>
                  <div><p className="text-xs text-faint">Education</p><p className="line-clamp-2 text-muted">{r.education[0] ?? "—"}</p></div>
                </div>
                <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-line pt-3">
                  <Button variant="ghost" size="sm" onClick={() => setView({ id: r.id, kind: "content" })}>Extracted content</Button>
                  <Button variant="ghost" size="sm" onClick={() => setView({ id: r.id, kind: "matches" })}>Matching history</Button>
                  <Button variant="ghost" size="sm" disabled={!!busy} onClick={() => act("reprocess", () => api(`/resumes/${r.id}/process`, { method: "POST" }))}>Reprocess</Button>
                  <span className="ml-auto text-xs text-faint">Indexed: {r.embedding_sections.join(", ") || "none"} · processed {dateTime(r.processed_at)}</span>
                </div>
              </Card>
            ))}
          </div>
        </>
      )}
      <Dialog open={!!view} onOpenChange={(o) => !o && setView(null)}>
        {view && <ResumeDrawer view={view} picked={picked} />}
      </Dialog>
    </>
  );
}

function TagEditor({ r, onSave }: { r: Resume; onSave: (t: string[]) => void }) {
  const [edit, setEdit] = useState(false);
  const [v, setV] = useState(r.tags.join(", "));
  if (!edit) return <button className="text-xs text-pine hover:underline" onClick={() => { setV(r.tags.join(", ")); setEdit(true); }}>Edit tags</button>;
  return (
    <form className="flex items-center gap-1.5" onSubmit={(e) => { e.preventDefault(); onSave(v.split(",").map((s) => s.trim()).filter(Boolean)); setEdit(false); }}>
      <Input className="h-7 w-64 text-xs" value={v} onChange={(e) => setV(e.target.value)} aria-label="Tags, comma separated" autoFocus />
      <Button size="sm" variant="primary" className="h-7">Save</Button>
      <Button size="sm" variant="ghost" type="button" className="h-7" onClick={() => setEdit(false)}>Cancel</Button>
    </form>
  );
}

function ResumeDrawer({ view, picked }: { view: NonNullable<View>; picked: number[] }) {
  const path = view.kind === "compare" ? `/resumes/compare?${picked.map((i) => `ids=${i}`).join("&")}` : view.kind === "content" ? `/resumes/${view.id}` : `/resumes/${view.id}/matches`;
  const { data, error } = useSWR<any>(path, fetcher);
  const title = view.kind === "content" ? "Extracted content" : view.kind === "matches" ? "Matching history" : "Compare resumes";
  return (
    <DialogContent title={title}>
      {error ? <ErrorNote error={error} /> : !data ? <Skeleton className="h-32" /> : view.kind === "content" ? (
        <>
          <p className="mb-2 text-sm text-muted">This is the text the system reads. If something is missing here, it cannot be used in an application.</p>
          <pre className="whitespace-pre-wrap rounded-lg bg-paper p-3 text-xs leading-relaxed">{(data as Resume).raw_text}</pre>
        </>
      ) : view.kind === "matches" ? (
        data.items.length === 0 ? <p className="text-sm text-muted">This resume has not been scored against any job yet.</p> :
          <ul className="divide-y divide-line">{(data.items as { job: Job; score: number; selected: boolean; missing_skills: string[] }[]).map((m) => (
            <li key={m.job.id} className="py-3"><div className="flex justify-between gap-3"><p className="text-sm font-medium">{m.job.job_title} · {m.job.company_name}</p>
              <span className="text-sm tabular-nums">{Math.round(m.score)}</span></div>
              <p className="text-xs text-muted">{m.selected ? "Selected for this job" : "Another resume scored higher"}{m.missing_skills.length ? ` · missing ${m.missing_skills.join(", ")}` : ""}</p></li>))}</ul>
      ) : (
        <>
          <p className="mb-3 text-sm"><strong>Shared skills:</strong> <span className="text-muted">{data.common_skills.join(", ") || "none"}</span></p>
          <div className="grid gap-4 sm:grid-cols-2">{(data.resumes as Resume[]).map((r) => (
            <div key={r.id} className="rounded-card border border-line p-3"><p className="text-sm font-semibold">{r.filename}</p>
              <div className="mt-2 flex flex-wrap gap-1">{r.tags.map((t) => <Badge key={t} tone="info">{t}</Badge>)}</div>
              <p className="mt-2 text-xs text-faint">Only in this resume</p><p className="text-sm text-muted">{(data.unique_skills[r.filename] as string[]).join(", ") || "—"}</p>
              <p className="mt-2 text-xs text-faint">Projects</p><p className="text-sm text-muted">{r.projects.join(", ") || "—"}</p></div>))}</div>
        </>
      )}
    </DialogContent>
  );
}
