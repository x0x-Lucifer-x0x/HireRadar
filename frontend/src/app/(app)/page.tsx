"use client";
import Link from "next/link";
import { useState } from "react";
import useSWR from "swr";
import { ApplicationDrawer, type DrawerSection } from "@/components/application-views";
import { CountUp } from "@/components/ui/count-up";
import { StatusBadge } from "@/components/signals";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, Skeleton } from "@/components/ui/primitives";
import { fetcher } from "@/lib/api";
import type { Application, Dashboard } from "@/lib/types";
import { timeAgo } from "@/lib/utils";

// Today only. Totals and longer periods are on the Analytics page.
const KPIS: [string, string, string?][] = [
  ["today_scans_run", "Scans run"],
  ["today_posts_found", "Posts found"],
  ["today_relevant", "Relevant"],
  ["today_new_jobs", "New jobs", "/email"],
  ["today_drafts_prepared", "Drafts prepared"],
  ["today_emails_sent", "Emails sent"],
];

const REPLY_LABEL: Record<string, string> = {
  INTERVIEW_INVITATION: "Interview", ASSESSMENT_TEST: "Assessment", REQUEST_FOR_INFORMATION: "Info request",
  REJECTION: "Rejection", GENERAL_RESPONSE: "Response", UNCLEAR: "Unclear",
};

function Row({ a, onOpen }: { a: Application; onOpen: (id: number) => void }) {
  return (
    <button onClick={() => onOpen(a.id)} className="flex w-full items-center justify-between gap-3 border-b border-line px-4 py-3 text-left last:border-0 hover:bg-paper">
      <div className="min-w-0">
        <p className="truncate text-sm font-medium">{a.job.job_title ?? "Role not identified"} <span className="font-normal text-muted">· {a.job.company_name ?? "Unknown company"}</span></p>
        <p className="truncate text-xs text-muted">{a.review_reasons[0] ?? `${a.method === "EMAIL" ? "Email" : "Link"} application`}</p>
      </div>
      <span className="shrink-0"><StatusBadge status={a.status} /></span>
    </button>
  );
}

export default function DashboardPage() {
  const { data, error } = useSWR<Dashboard>("/dashboard", fetcher, { refreshInterval: 30000 });
  const [open, setOpen] = useState<number | null>(null);
  const section: DrawerSection = "details";

  return (
    <>
      <PageHeader title="Dashboard" description="Today so far: what was found, what was sent, and what needs you."
        actions={<Link href="/analytics" className="text-sm text-muted underline-offset-2 hover:text-ink hover:underline">See totals and other periods</Link>} />
      {error ? <ErrorNote error={error} /> : !data ? <Skeleton className="h-24" /> : (
        <>
          <Card className="grid grid-cols-2 divide-line sm:grid-cols-3 lg:grid-cols-6 [&>*]:border-line max-lg:[&>*:nth-child(n+3)]:border-t sm:max-lg:[&>*:nth-child(n+4)]:border-t lg:[&>*+*]:border-l">
            {KPIS.map(([k, label, href]) => {
              const inner = (<><p className="text-[26px] font-semibold leading-none tracking-tight"><CountUp value={data.kpis[k] ?? 0} /></p><p className="mt-2 text-xs text-muted">{label}</p></>);
              return href ? <Link key={k} href={href} className="p-4 transition-colors hover:bg-paper">{inner}</Link> : <div key={k} className="p-4">{inner}</div>;
            })}
          </Card>

          {!data.system.gmail_connected || data.system.indexed_resumes === 0 ? (
            <Card className="mt-4 border-amber/30 bg-amber-soft p-4 text-sm text-amber">
              <p className="font-medium">Setup left to do</p>
              <ul className="mt-1 list-disc pl-5">
                {data.system.indexed_resumes === 0 && <li>Add a resume in <Link className="underline" href="/resumes">Resume Library</Link>. Nothing can be matched without one.</li>}
                {!data.system.gmail_connected && <li>Connect Gmail in <Link className="underline" href="/settings">Settings</Link> to send applications.</li>}
              </ul>
            </Card>
          ) : null}

          <div className="mt-6 grid gap-6 lg:grid-cols-2">
            <section className="min-w-0">
              <div className="mb-2 flex items-baseline justify-between"><h2 className="text-sm font-semibold">Needs your attention</h2>
                <span className="text-xs text-muted">{data.kpis.needs_review} open</span></div>
              <Card>
                {data.needs_attention.length === 0
                  ? <p className="px-4 py-8 text-center text-sm text-muted">Nothing is waiting on you.</p>
                  : data.needs_attention.map((a) => <Row key={a.id} a={a} onOpen={setOpen} />)}
              </Card>
            </section>
            <section className="min-w-0">
              <h2 className="mb-2 text-sm font-semibold">Recruiter replies</h2>
              <Card>
                {data.recent_replies.length === 0
                  ? <p className="px-4 py-8 text-center text-sm text-muted">No replies yet. Turn on reply tracking in Settings to see them here.</p>
                  : data.recent_replies.map((r) => (
                    <div key={r.id} className="border-b border-line px-4 py-3 last:border-0">
                      <div className="flex items-center justify-between gap-2"><p className="truncate text-sm font-medium">{r.subject ?? "(no subject)"}</p>
                        <Badge tone={r.classification === "INTERVIEW_INVITATION" ? "good" : r.classification === "REJECTION" ? "bad" : "info"}>{REPLY_LABEL[r.classification] ?? r.classification}</Badge></div>
                      <p className="truncate text-xs text-muted">{r.from} · {timeAgo(r.received_at)}</p>
                      {r.snippet && <p className="mt-1 line-clamp-2 text-xs text-muted">{r.snippet}</p>}
                    </div>))}
              </Card>
            </section>
          </div>

          <section className="mt-6">
            <h2 className="mb-2 text-sm font-semibold">Recently sent</h2>
            {data.recent_sent.length === 0
              ? <EmptyState title="No applications sent yet" body="Sent emails appear here with the resume that was attached and the checks that passed." />
              : <Card>{data.recent_sent.map((a) => <Row key={a.id} a={a} onOpen={setOpen} />)}</Card>}
          </section>
        </>
      )}
      <ApplicationDrawer id={open} section={section} onClose={() => setOpen(null)} onChanged={() => {}} />
    </>
  );
}
