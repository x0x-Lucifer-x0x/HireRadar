"use client";
import { Fragment, useState } from "react";
import useSWR from "swr";
import { Check, Search, Sparkles } from "lucide-react";
import { ApplicationDrawer, EmailCard, LinkCard, type DrawerSection } from "@/components/application-views";
import { EmptyState, ErrorNote, Input, Pagination, Select, Skeleton } from "@/components/ui/primitives";
import { fetcher } from "@/lib/api";
import { useLastVisit, useTick } from "@/lib/hooks";
import type { AppCounts, Application, Paged } from "@/lib/types";
import { cn, dayGroup, STATUS_LABEL } from "@/lib/utils";

// Keep in step with APPLIED_STATUSES in backend/app/services/app_counts.py
const APPLIED = new Set(["SENT", "APPLIED", "REPLIED", "CLOSED", "NOT_INTERESTED"]);
type Tab = "active" | "applied";

function Tabs({ tab, onChange, active, applied }: { tab: Tab; onChange: (t: Tab) => void; active?: number; applied?: number }) {
  const items: { id: Tab; label: string; n?: number }[] = [
    { id: "active", label: "Active", n: active }, { id: "applied", label: "Applied", n: applied },
  ];
  return (
    <div role="tablist" aria-label="Jobs" className="relative mb-4 inline-grid grid-cols-2 rounded-lg bg-line/60 p-1">
      {/* the pill slides between tabs */}
      <span aria-hidden className={cn("absolute inset-y-1 left-1 w-[calc(50%-4px)] rounded-md bg-surface shadow-card transition-transform duration-300 ease-out",
        tab === "applied" && "translate-x-full")} />
      {items.map((t) => (
        <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => onChange(t.id)}
          className={cn("relative z-10 flex w-36 items-center justify-center gap-2 rounded-md px-3 py-1.5 text-sm font-medium transition-colors active:scale-[0.97]",
            tab === t.id ? "text-ink" : "text-muted hover:text-ink")}>
          {t.label}
          {t.n !== undefined && <span key={t.n} className="animate-pop rounded-md bg-paper px-1.5 text-xs tabular-nums text-muted">{t.n}</span>}
        </button>
      ))}
    </div>
  );
}

export function ApplicationList({ method, statuses, history = false, empty }: {
  method?: "EMAIL" | "LINK"; statuses: string[]; history?: boolean; empty: { title: string; body: string };
}) {
  const [tab, setTab] = useState<Tab>("active");
  const [page, setPage] = useState(1);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [minScore, setMinScore] = useState("");
  const [open, setOpen] = useState<{ id: number | null; section: DrawerSection }>({ id: null, section: "details" });
  const now = useTick(30000);
  const [since, markSeen] = useLastVisit(method ?? (history ? "history" : "all"));

  const params = new URLSearchParams({ page: String(page), page_size: "20" });
  if (method) params.set("method", method);
  if (history) params.set("history", "true"); else params.set("tab", tab);
  if (status) params.set("status", status);
  if (q) params.set("q", q);
  if (minScore) params.set("min_score", minScore);
  const { data, error, mutate } = useSWR<Paged<Application>>(`/applications?${params}`, fetcher,
    { refreshInterval: 30000, keepPreviousData: true });
  // Same key as the sidebar, so the numbers on the tabs and the badges always agree.
  const { data: counts, mutate: mutateCounts } = useSWR<AppCounts>("/applications/counts", fetcher, { refreshInterval: 30000 });
  const c = counts ? (method === "EMAIL" ? counts.email : method === "LINK" ? counts.link : counts) : undefined;

  const showTabs = !history;
  const shownStatuses = history ? statuses : statuses.filter((s) => (tab === "applied") === APPLIED.has(s));
  const changeTab = (t: Tab) => { setTab(t); setPage(1); setStatus(""); };

  const isNew = (a: Application) => tab === "active" && since !== null && new Date(a.found_at).getTime() > since;
  const newCount = data ? data.items.filter(isNew).length : 0;
  const refresh = () => { mutate(); mutateCounts(); };
  const open_ = (id: number, section: DrawerSection) => setOpen({ id, section });

  return (
    <>
      {showTabs && <Tabs tab={tab} onChange={changeTab} active={c?.active} applied={c?.applied} />}

      <div className="mb-4 flex flex-wrap gap-2">
        <div className="group relative min-w-[220px] flex-1 sm:max-w-xs">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-faint transition-colors group-focus-within:text-pine" aria-hidden />
          <Input className="pl-9" placeholder="Search company or role" aria-label="Search" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
        </div>
        <Select aria-label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
          <option value="">All statuses</option>
          {shownStatuses.map((s) => <option key={s} value={s}>{STATUS_LABEL[s] ?? s}</option>)}
        </Select>
        <Select aria-label="Minimum match" value={minScore} onChange={(e) => { setMinScore(e.target.value); setPage(1); }}>
          <option value="">Any match</option><option value="50">50+ match</option><option value="70">70+ match</option>
        </Select>
      </div>

      {newCount > 0 && page === 1 && (
        <div className="mb-3 flex animate-fade-in items-center gap-2 rounded-lg bg-pine-soft px-3 py-2 text-sm text-pine">
          <Sparkles className="h-4 w-4" aria-hidden />
          <span><strong className="tabular-nums">{newCount}</strong> new since your last visit</span>
          <button onClick={markSeen} className="ml-auto inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium transition hover:bg-pine/10 active:scale-95">
            <Check className="h-3 w-3" aria-hidden /> Mark as seen
          </button>
        </div>
      )}

      {error ? <ErrorNote error={error} /> : !data ? (
        <div className="space-y-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-36" />)}</div>
      ) : data.items.length === 0 ? (
        <EmptyState {...(tab === "applied" || history ? { title: "Nothing here yet", body: "Jobs move here once you send the email, mark a link as applied, or dismiss them." } : empty)} />
      ) : (
        <div className={cn("space-y-3 transition-opacity duration-200", error ? "opacity-60" : "opacity-100")}>
          {data.items.map((a, i) => {
            const group = tab === "active" && !history ? dayGroup(a.found_at, new Date(now)) : null;
            const prev = i > 0 ? dayGroup(data.items[i - 1].found_at, new Date(now)) : null;
            const props = { app: a, isNew: isNew(a), now, onOpen: open_, style: { animationDelay: `${Math.min(i, 8) * 35}ms` } };
            return (
              <Fragment key={a.id}>
                {group && group !== prev && (
                  <h2 className="animate-fade-in pt-2 text-xs font-semibold text-muted first:pt-0">{group}</h2>
                )}
                {a.method === "LINK" ? <LinkCard {...props} onChanged={refresh} /> : <EmailCard {...props} />}
              </Fragment>
            );
          })}
        </div>
      )}
      {data && <Pagination page={data.page} pages={data.pages} onChange={setPage} />}
      <ApplicationDrawer id={open.id} section={open.section} onClose={() => setOpen({ ...open, id: null })} onChanged={refresh} />
    </>
  );
}
