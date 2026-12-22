"use client";
import { useState } from "react";
import useSWR from "swr";
import { Search } from "lucide-react";
import { ApplicationDrawer, EmailCard, LinkCard, type DrawerSection } from "@/components/application-views";
import { EmptyState, ErrorNote, Input, Pagination, Select, Skeleton } from "@/components/ui/primitives";
import { fetcher } from "@/lib/api";
import type { Application, Paged } from "@/lib/types";
import { STATUS_LABEL } from "@/lib/utils";

export function ApplicationList({ method, statuses, history = false, empty }: {
  method?: "EMAIL" | "LINK"; statuses: string[]; history?: boolean; empty: { title: string; body: string };
}) {
  const [page, setPage] = useState(1);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [minScore, setMinScore] = useState("");
  const [open, setOpen] = useState<{ id: number | null; section: DrawerSection }>({ id: null, section: "details" });

  const params = new URLSearchParams({ page: String(page), page_size: "12" });
  if (method) params.set("method", method);
  if (history) params.set("history", "true");
  if (status) params.set("status", status);
  if (q) params.set("q", q);
  if (minScore) params.set("min_score", minScore);
  const { data, error, mutate } = useSWR<Paged<Application>>(`/applications?${params}`, fetcher, { refreshInterval: 30000 });

  return (
    <>
      <div className="mb-4 flex flex-wrap gap-2">
        <div className="relative min-w-[220px] flex-1 sm:max-w-xs">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-faint" aria-hidden />
          <Input className="pl-9" placeholder="Search company or role" aria-label="Search" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
        </div>
        <Select aria-label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
          <option value="">All statuses</option>
          {statuses.map((s) => <option key={s} value={s}>{STATUS_LABEL[s] ?? s}</option>)}
        </Select>
        <Select aria-label="Minimum match" value={minScore} onChange={(e) => { setMinScore(e.target.value); setPage(1); }}>
          <option value="">Any match</option><option value="50">50+ match</option><option value="70">70+ match</option>
        </Select>
      </div>

      {error ? <ErrorNote error={error} /> : !data ? (
        <div className="space-y-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-36" />)}</div>
      ) : data.items.length === 0 ? (
        <EmptyState {...empty} />
      ) : (
        <div className="space-y-3">
          {data.items.map((a) => a.method === "LINK"
            ? <LinkCard key={a.id} app={a} onOpen={(id, section) => setOpen({ id, section })} onChanged={() => mutate()} />
            : <EmailCard key={a.id} app={a} onOpen={(id, section) => setOpen({ id, section })} />)}
        </div>
      )}
      {data && <Pagination page={data.page} pages={data.pages} onChange={setPage} />}
      <ApplicationDrawer id={open.id} section={open.section} onClose={() => setOpen({ ...open, id: null })} onChanged={() => mutate()} />
    </>
  );
}
