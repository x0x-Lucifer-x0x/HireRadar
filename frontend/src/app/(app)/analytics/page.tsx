"use client";
import { useState } from "react";
import useSWR from "swr";
import { Card, EmptyState, ErrorNote, Input, PageHeader, Skeleton } from "@/components/ui/primitives";
import { fetcher } from "@/lib/api";
import { SOURCE_LABEL } from "@/lib/utils";

type A = {
  total_posts_discovered: number; relevant_opportunities: number; jobs_by_city: Record<string, number>;
  jobs_by_role: Record<string, number>; jobs_by_experience: Record<string, number>; applications_sent: number;
  link_applications_pending: number; link_applications_applied: number;
  resume_performance: { resume: string; sent: number; replies: number }[]; match_distribution: Record<string, number>;
  contact_discovery_success: { email_applications: number; with_recipient: number; rate: number | null };
  invalid_email_rate: number | null; verified_contacts: number; reply_rate: number | null;
  applications_by_day: Record<string, number>;
  discovery_source_performance: { source: string; discovered: number; relevant: number }[];
  provider_performance: { provider: string; queries: number; results: number; errors: number }[];
};

const pct = (n: number | null) => (n == null ? "Not enough data" : `${Math.round(n * 100)}%`);

function Bars({ title, data, empty = "No data in this range" }: { title: string; data: Record<string, number>; empty?: string }) {
  const rows = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const max = Math.max(1, ...rows.map((r) => r[1]));
  return (
    <Card className="p-4">
      <h3 className="mb-3 text-sm font-semibold">{title}</h3>
      {rows.length === 0 ? <p className="text-sm text-muted">{empty}</p> : (
        <ul className="space-y-2">{rows.map(([k, v]) => (
          <li key={k} className="grid grid-cols-[110px_1fr_32px] items-center gap-3 text-sm">
            <span className="truncate text-muted" title={k}>{k}</span>
            <div className="h-2 rounded-full bg-paper"><div className="h-2 rounded-full bg-pine" style={{ width: `${(v / max) * 100}%` }} /></div>
            <span className="text-right tabular-nums">{v}</span>
          </li>))}</ul>)}
    </Card>
  );
}

function Stat({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return <div className="p-4"><p className="text-[22px] font-semibold leading-none tracking-tight">{value}</p><p className="mt-2 text-xs text-muted">{label}</p>{hint && <p className="mt-0.5 text-[11px] text-faint">{hint}</p>}</div>;
}

export default function Analytics() {
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const qs = new URLSearchParams();
  if (start) qs.set("start", new Date(start).toISOString());
  if (end) qs.set("end", new Date(end + "T23:59:59").toISOString());
  const { data, error } = useSWR<A>(`/analytics?${qs}`, fetcher);

  return (
    <>
      <PageHeader title="Analytics" description="Computed from your own records only. Where there isn't enough data, it says so instead of guessing."
        actions={<div className="flex items-center gap-2 text-sm text-muted">
          <label className="flex items-center gap-1.5">From <Input type="date" className="w-auto" value={start} onChange={(e) => setStart(e.target.value)} /></label>
          <label className="flex items-center gap-1.5">To <Input type="date" className="w-auto" value={end} onChange={(e) => setEnd(e.target.value)} /></label></div>} />
      <ErrorNote error={error} />
      {!data ? <Skeleton className="h-48" /> : data.total_posts_discovered === 0 ? (
        <EmptyState title="Nothing to analyse yet" body="Analytics fill in as discovery runs and applications move through the pipeline." />
      ) : (
        <>
          <Card className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 [&>*]:border-line max-lg:[&>*:nth-child(n+3)]:border-t lg:[&>*+*]:border-l">
            <Stat label="Posts discovered" value={data.total_posts_discovered} />
            <Stat label="Relevant" value={data.relevant_opportunities} />
            <Stat label="Emails sent" value={data.applications_sent} />
            <Stat label="Links pending" value={data.link_applications_pending} hint={`${data.link_applications_applied} applied`} />
            <Stat label="Invalid email rate" value={pct(data.invalid_email_rate)} />
            <Stat label="Reply rate" value={pct(data.reply_rate)} hint={data.reply_rate == null ? "Needs sent emails and reply tracking" : undefined} />
          </Card>
          <div className="mt-5 grid gap-4 md:grid-cols-2">
            <Bars title="Jobs by city" data={data.jobs_by_city} />
            <Bars title="Jobs by role" data={data.jobs_by_role} />
            <Bars title="Jobs by experience required" data={data.jobs_by_experience} />
            <Bars title="Resume match distribution" data={data.match_distribution} />
            <Bars title="Applications sent by day" data={data.applications_by_day} empty="No emails sent in this range" />
            <Bars title="Source performance (relevant posts)" data={Object.fromEntries(data.discovery_source_performance.map((s) => [SOURCE_LABEL[s.source] ?? s.source, s.relevant]))} />
            <Card className="p-4"><h3 className="mb-3 text-sm font-semibold">Contact discovery</h3>
              <p className="text-sm text-muted">{data.contact_discovery_success.with_recipient} of {data.contact_discovery_success.email_applications} email applications have a recipient ({pct(data.contact_discovery_success.rate)}). {data.verified_contacts} verified contacts.</p></Card>
            <Card className="p-4"><h3 className="mb-3 text-sm font-semibold">Resume results</h3>
              {data.resume_performance.length === 0 ? <p className="text-sm text-muted">No sent emails yet, so no resume has a track record.</p> :
                <ul className="space-y-1 text-sm">{data.resume_performance.map((r) => <li key={r.resume} className="flex justify-between"><span className="truncate">{r.resume}</span><span className="tabular-nums text-muted">{r.sent} sent · {r.replies} replies</span></li>)}</ul>}</Card>
            <Card className="p-4 md:col-span-2"><h3 className="mb-3 text-sm font-semibold">Search providers</h3>
              {data.provider_performance.length === 0 ? <p className="text-sm text-muted">No searches recorded.</p> :
                <ul className="space-y-1 text-sm">{data.provider_performance.map((p) => <li key={p.provider} className="flex justify-between"><span>{p.provider}</span><span className="tabular-nums text-muted">{p.queries} searches · {p.results} results · {p.errors} errors</span></li>)}</ul>}</Card>
          </div>
        </>
      )}
    </>
  );
}
