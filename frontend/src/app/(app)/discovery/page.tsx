"use client";
import { useState } from "react";
import useSWR from "swr";
import { Button } from "@/components/ui/button";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, Pagination, Skeleton } from "@/components/ui/primitives";
import { api, fetcher } from "@/lib/api";
import type { Paged } from "@/lib/types";
import { dateTime } from "@/lib/utils";

type Run = {
  id: number; key: string; kind: string; trigger: string; status: string; started_at: string; finished_at: string | null;
  stats: { posts_seen?: number; new_relevant?: number; needs_review?: number; rejected?: number; duplicates?: number; reposts?: number;
    emails_prepared?: number; errors?: string[]; adapters?: Record<string, { posts?: number; new?: number; skipped?: string | null; error?: string; query_errors?: string[] }> } | null;
  error: string | null; queries: { provider: string; query: string; results: number; cached: boolean; error: string | null }[];
};
type Sched = { paused: boolean; timezone: string; today_slots: string[]; pending_catchup: string[];
  adaptive: { days_of_data: number; sample_size: number; enabled: boolean; by_hour: Record<string, number> } };

export default function Discovery() {
  const [page, setPage] = useState(1);
  const { data, error, mutate } = useSWR<Paged<Run>>(`/discovery/history?page=${page}`, fetcher, { refreshInterval: 10000 });
  const { data: s, mutate: reloadS } = useSWR<Sched>("/scheduler", fetcher, { refreshInterval: 20000 });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [note, setNote] = useState<string | null>(null);
  const [open, setOpen] = useState<number | null>(null);

  async function act(fn: () => Promise<any>) {
    setBusy(true); setErr(null); setNote(null);
    try { const r = await fn(); if (r?.executed_in) setNote(r.executed_in === "celery-worker" ? "Discovery queued on the worker." : r.note ?? "Discovery started."); await mutate(); await reloadS(); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  }

  return (
    <>
      <PageHeader title="Discovery history" description="Every search run, what each source returned, and why posts were kept or dropped."
        actions={<>
          <Button disabled={busy} onClick={() => act(() => api(s?.paused ? "/scheduler/resume" : "/scheduler/pause", { method: "POST" }))}>{s?.paused ? "Resume schedule" : "Pause schedule"}</Button>
          <Button variant="primary" disabled={busy} onClick={() => act(() => api("/discovery/run", { method: "POST" }))}>Run discovery now</Button>
        </>} />
      <ErrorNote error={err ?? error} />
      {note && <p role="status" className="mb-3 rounded-lg bg-sky-soft px-3 py-2 text-sm text-sky">{note}</p>}

      {s && (
        <Card className="mb-5 grid gap-4 p-4 text-sm sm:grid-cols-3">
          <div><p className="text-xs text-faint">Runs today ({s.timezone})</p><p className="mt-1">{s.paused ? "Paused" : s.today_slots.join(", ")}</p></div>
          <div><p className="text-xs text-faint">Missed runs waiting to catch up</p><p className="mt-1">{s.pending_catchup.length ? s.pending_catchup.length : "None"}</p></div>
          <div><p className="text-xs text-faint">Schedule learning</p><p className="mt-1">{s.adaptive.days_of_data < 14 ? `Collecting data: ${s.adaptive.days_of_data} of 14 days` : `${s.adaptive.sample_size} posts analysed`}</p></div>
        </Card>
      )}

      {!data ? <Skeleton className="h-40" /> : data.items.length === 0 ? (
        <EmptyState title="No runs yet" body="Add at least one search provider key (Serper, Tavily or Exa) in .env, then run discovery. You can also import a post link in Settings." />
      ) : (
        <div className="space-y-2">
          {data.items.map((r) => (
            <Card key={r.id}>
              <button className="flex w-full flex-wrap items-center justify-between gap-3 px-4 py-3 text-left" onClick={() => setOpen(open === r.id ? null : r.id)} aria-expanded={open === r.id}>
                <div><p className="text-sm font-medium">{dateTime(r.started_at)} <span className="font-normal text-muted">· {r.trigger}</span></p>
                  <p className="text-xs text-muted">{r.stats ? `${r.stats.posts_seen ?? 0} posts · ${r.stats.new_relevant ?? 0} relevant · ${r.stats.needs_review ?? 0} to review · ${r.stats.duplicates ?? 0} duplicates` : r.error ?? "—"}</p></div>
                <Badge tone={r.status === "SUCCESS" ? "good" : r.status === "PARTIAL" ? "warn" : r.status === "RUNNING" ? "info" : r.status === "SKIPPED" ? "neutral" : "bad"}>{r.status.toLowerCase()}</Badge>
              </button>
              {open === r.id && (
                <div className="space-y-3 border-t border-line px-4 py-3 text-sm">
                  {r.error && <p className="text-rose">{r.error}</p>}
                  {r.stats?.adapters && Object.entries(r.stats.adapters).map(([name, a]) => (
                    <div key={name}><p className="font-medium">{name}</p>
                      <p className="text-xs text-muted">{a.skipped ?? a.error ?? `${a.posts ?? 0} posts, ${a.new ?? 0} new`}</p>
                      {a.query_errors?.slice(0, 3).map((q, i) => <p key={i} className="text-xs text-rose">{q}</p>)}</div>))}
                  {r.queries.length > 0 && <details><summary className="cursor-pointer text-xs text-muted">{r.queries.length} searches</summary>
                    <ul className="mt-2 space-y-1">{r.queries.map((q, i) => <li key={i} className="text-xs text-muted"><span className="text-ink">{q.provider}</span> · {q.results} results{q.cached ? " (cached)" : ""}{q.error ? ` · ${q.error}` : ""}<br /><span className="break-all">{q.query}</span></li>)}</ul></details>}
                </div>)}
            </Card>
          ))}
        </div>
      )}
      {data && <Pagination page={data.page} pages={data.pages} onChange={setPage} />}
    </>
  );
}
