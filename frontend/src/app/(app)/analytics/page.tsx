"use client";
import { useState } from "react";
import useSWR from "swr";
import { CountUp } from "@/components/ui/count-up";
import { Card, EmptyState, ErrorNote, PageHeader, Skeleton } from "@/components/ui/primitives";
import { fetcher } from "@/lib/api";
import { cn, SOURCE_LABEL } from "@/lib/utils";

type Activity = { scans_run: number; posts_found: number; relevant: number; new_jobs: number; drafts_prepared: number; emails_sent: number; links_applied: number };
type A = {
  activity: Activity;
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

const PERIODS = [
  { id: "day", label: "Today" }, { id: "week", label: "7 days" }, { id: "month", label: "30 days" },
  { id: "year", label: "12 months" }, { id: "all", label: "All time" },
] as const;
type Period = (typeof PERIODS)[number]["id"];

function PeriodSwitch({ value, onChange }: { value: Period; onChange: (p: Period) => void }) {
  const i = PERIODS.findIndex((p) => p.id === value);
  return (
    <div role="tablist" aria-label="Period" className="relative inline-grid grid-cols-5 rounded-lg bg-line/60 p-1">
      <span aria-hidden className="absolute inset-y-1 left-1 w-[calc((100%-8px)/5)] rounded-md bg-surface shadow-card transition-transform duration-300 ease-out"
        style={{ transform: `translateX(${i * 100}%)` }} />
      {PERIODS.map((p) => (
        <button key={p.id} role="tab" aria-selected={value === p.id} onClick={() => onChange(p.id)}
          className={cn("relative z-10 rounded-md px-3 py-1.5 text-sm font-medium transition-colors active:scale-[0.97]", value === p.id ? "text-ink" : "text-muted hover:text-ink")}>
          {p.label}
        </button>
      ))}
    </div>
  );
}

function Stat({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return <div className="p-4"><p className="text-[22px] font-semibold leading-none tracking-tight">{typeof value === "number" ? <CountUp value={value} /> : <span className="text-base leading-tight">{value}</span>}</p><p className="mt-2 text-xs text-muted">{label}</p>{hint && <p className="mt-0.5 text-[11px] text-faint">{hint}</p>}</div>;
}

export default function Analytics() {
  const [period, setPeriod] = useState<Period>("all");
  const { data, error, isValidating } = useSWR<A>(`/analytics?period=${period}`, fetcher, { keepPreviousData: true });
  const label = PERIODS.find((p) => p.id === period)!.label.toLowerCase();

  return (
    <>
      <PageHeader title="Analytics" description="Totals from your own records. Switch the period to see any metric for today, the last week, month or year. Where there isn't enough data, it says so instead of guessing."
        actions={<PeriodSwitch value={period} onChange={setPeriod} />} />
      <ErrorNote error={error} />
      {!data ? <Skeleton className="h-48" /> : data.total_posts_discovered === 0 && data.activity.scans_run === 0 ? (
        <EmptyState title={period === "all" ? "Nothing to analyse yet" : `No activity in ${label}`}
          body={period === "all" ? "Analytics fill in as discovery runs and applications move through the pipeline." : "Try a longer period, or run a scan from Discovery History."} />
      ) : (
        <div className={cn("transition-opacity duration-200", isValidating && "opacity-60")}>
          <Card className="mb-4 grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 [&>*]:border-line max-lg:[&>*:nth-child(n+3)]:border-t lg:[&>*+*]:border-l">
            <Stat label="Scans run" value={data.activity.scans_run} />
            <Stat label="Posts found" value={data.activity.posts_found} />
            <Stat label="Relevant" value={data.activity.relevant} />
            <Stat label="New jobs" value={data.activity.new_jobs} />
            <Stat label="Drafts prepared" value={data.activity.drafts_prepared} />
            <Stat label="Emails sent" value={data.activity.emails_sent} hint={`${data.activity.links_applied} applied via link`} />
          </Card>
          <Card className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 [&>*]:border-line max-lg:[&>*:nth-child(n+3)]:border-t lg:[&>*+*]:border-l">
            <Stat label="Contacts verified" value={data.verified_contacts} />
            <Stat label="Relevant opportunities" value={data.relevant_opportunities} />
            <Stat label="Applications sent" value={data.applications_sent} />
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
        </div>
      )}
    </>
  );
}
