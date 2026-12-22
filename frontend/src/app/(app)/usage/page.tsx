"use client";
import { useState } from "react";
import useSWR, { mutate } from "swr";
import { AlertTriangle, Plug, PlugZap } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Badge, Card, ErrorNote, Input, Label, PageHeader, Select, Skeleton } from "@/components/ui/primitives";
import { Switch } from "@/components/ui/switch";
import { api, fetcher } from "@/lib/api";
import { cn } from "@/lib/utils";

type Provider = {
  name: string; label: string; kind: string; configured: boolean;
  state: "active" | "warning" | "limit_reached" | "disconnected" | "not_configured";
  limit: { value: number | null; unit: string; period: string; period_text: string; warn_pct: number; auto_stop: boolean; is_estimate: boolean; resets_on: string | null };
  used: number | null; percent: number | null; remaining: number | null;
  today: { requests: number; tokens_in: number; tokens_out: number; credits: number; errors: number };
  month: { requests: number; tokens: number; credits: number; errors: number; rate_limited: number };
  series: { day: string; requests: number; tokens: number; credits: number }[];
  disconnected_reason: string | null;
};
type Usage = {
  providers: Provider[]; alerts: { provider: string; label: string; state: string; percent: number; message: string }[];
  totals: { requests_month: number; tokens_month: number; credits_month: number };
};

const n = (v: number) => v.toLocaleString("en-IN");
const compact = (v: number) => (v >= 1_000_000 ? `${(v / 1_000_000).toFixed(1)}M` : v >= 10_000 ? `${(v / 1000).toFixed(0)}k` : n(v));

const STATE: Record<Provider["state"], { label: string; tone: "good" | "warn" | "bad" | "neutral" }> = {
  active: { label: "Active", tone: "good" }, warning: { label: "Near limit", tone: "warn" },
  limit_reached: { label: "Limit reached", tone: "bad" }, disconnected: { label: "Disconnected", tone: "bad" },
  not_configured: { label: "No key added", tone: "neutral" },
};

function Meter({ p }: { p: Provider }) {
  if (p.limit.value == null || p.percent == null) return <p className="text-sm text-muted">No limit set. Usage is still counted below.</p>;
  const pct = Math.min(p.percent, 100);
  const color = p.percent >= 100 ? "bg-rose" : p.percent >= p.limit.warn_pct ? "bg-amber" : "bg-pine";
  return (
    <div>
      <div className="flex items-baseline justify-between text-sm">
        <span className="font-medium tabular-nums">{n(p.used ?? 0)} <span className="font-normal text-muted">of {n(p.limit.value)} {p.limit.unit}</span></span>
        <span className="tabular-nums text-muted">{p.percent}%</span>
      </div>
      <div className="relative mt-2 h-2.5 rounded-full bg-line" role="progressbar" aria-valuenow={Math.round(p.percent)} aria-valuemin={0} aria-valuemax={100}
        aria-label={`${p.label} usage`}>
        <div className={cn("h-full rounded-full transition-all", color)} style={{ width: `${pct}%` }} />
        <span className="absolute top-[-3px] h-[16px] w-px bg-ink/40" style={{ left: `${p.limit.warn_pct}%` }} title={`Warning at ${p.limit.warn_pct}%`} />
      </div>
      <p className="mt-1.5 text-xs text-muted">
        {p.limit.period_text}{p.limit.resets_on ? ` · resets ${p.limit.resets_on} (UTC)` : ""} · {n(p.remaining ?? 0)} left
      </p>
    </div>
  );
}

function Spark({ p }: { p: Provider }) {
  const useTokens = p.limit.unit === "tokens";
  const vals = p.series.map((s) => (useTokens ? s.tokens : p.limit.unit === "credits" ? s.credits : s.requests));
  const max = Math.max(1, ...vals);
  return (
    <div>
      <div className="flex h-12 items-end gap-[3px]" role="img" aria-label={`${p.label} ${p.limit.unit} per day, last 14 days`}>
        {vals.map((v, i) => (
          <div key={i} className="flex-1 rounded-sm bg-pine/70" style={{ height: `${Math.max(v ? 8 : 2, (v / max) * 100)}%`, opacity: v ? 1 : 0.25 }}
            title={`${p.series[i].day}: ${n(v)} ${p.limit.unit}`} />
        ))}
      </div>
      <p className="mt-1 text-xs text-faint">{p.limit.unit} per day, last 14 days</p>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return <div><div className="text-xs text-muted">{label}</div><div className="text-sm font-medium tabular-nums">{value}</div></div>;
}

function EditLimit({ p, onClose }: { p: Provider; onClose: () => void }) {
  const [value, setValue] = useState(p.limit.value?.toString() ?? "");
  const [unit, setUnit] = useState(p.limit.unit);
  const [period, setPeriod] = useState(p.limit.period);
  const [warn, setWarn] = useState(String(p.limit.warn_pct));
  const [auto, setAuto] = useState(p.limit.auto_stop);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      await api(`/usage/${p.name}/limit`, { method: "PUT", json: { value: value ? Number(value) : null, unit, period, warn_pct: Number(warn), auto_stop: auto } });
      await mutate("/usage"); onClose();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={`${p.label} limit`} description="Match this to the free limit shown in the provider's own dashboard.">
        <div className="grid gap-4 sm:grid-cols-2">
          <div><Label htmlFor="lim">Free limit (leave empty for none)</Label><Input id="lim" inputMode="numeric" value={value} onChange={(e) => setValue(e.target.value.replace(/\D/g, ""))} /></div>
          <div><Label htmlFor="unit">Counted in</Label>
            <Select id="unit" value={unit} onChange={(e) => setUnit(e.target.value)}>
              <option value="requests">Requests</option><option value="tokens">Tokens</option><option value="credits">Credits</option></Select></div>
          <div><Label htmlFor="per">Resets</Label>
            <Select id="per" value={period} onChange={(e) => setPeriod(e.target.value)}>
              <option value="day">Every day (UTC)</option><option value="month">Every month</option><option value="once">Never (one-time credits)</option></Select></div>
          <div><Label htmlFor="warn">Warn me at (% used)</Label><Input id="warn" inputMode="numeric" value={warn} onChange={(e) => setWarn(e.target.value.replace(/\D/g, ""))} /></div>
        </div>
        <label className="mt-4 flex items-center gap-3 text-sm">
          <Switch checked={auto} onCheckedChange={setAuto} aria-label="Switch off automatically at 100%" />
          Switch this API off automatically when it reaches 100%
        </label>
        <div className="mt-4"><ErrorNote error={err} /></div>
        <div className="mt-5 flex justify-end gap-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save limit"}</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function ProviderCard({ p }: { p: Provider }) {
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const st = STATE[p.state];
  const act = async (what: "disconnect" | "reconnect") => {
    if (what === "disconnect" && !confirm(`Disconnect ${p.label}? The app will stop using it until you reconnect. Your key stays in .env.`)) return;
    setBusy(true); setErr(null);
    try { await api(`/usage/${p.name}/${what}`, { method: "POST" }); await mutate("/usage"); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const isLlm = p.kind === "AI model";
  return (
    <Card className={cn("p-5", p.state === "limit_reached" && "border-rose/40", p.state === "warning" && "border-amber/40")}>
      <div className="flex items-start justify-between gap-3">
        <div><h3 className="text-[15px] font-semibold">{p.label}</h3><p className="text-xs text-muted">{p.kind}</p></div>
        <Badge tone={st.tone}>{st.label}</Badge>
      </div>

      {p.state === "disconnected" && <p className="mt-3 rounded-md bg-rose-soft px-3 py-2 text-sm text-rose">{p.disconnected_reason ?? "Disconnected"}. Nothing is being sent to this API.</p>}
      {p.state === "warning" && <p className="mt-3 flex gap-2 rounded-md bg-amber-soft px-3 py-2 text-sm text-amber"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
        {p.percent}% of the free limit is used. Disconnect it now if you want to stay inside the free tier.</p>}

      <div className="mt-4"><Meter p={p} /></div>
      {p.limit.is_estimate && p.limit.value != null && <p className="mt-1 text-xs text-faint">This limit is an estimate. Check the provider&apos;s dashboard and edit it if different.</p>}

      <div className="mt-4 grid grid-cols-3 gap-3">
        <Stat label="Calls today" value={n(p.today.requests)} />
        <Stat label="Calls this month" value={n(p.month.requests)} />
        <Stat label="Failed this month" value={n(p.month.errors)} />
        {isLlm && <Stat label="Tokens today" value={compact(p.today.tokens_in + p.today.tokens_out)} />}
        {isLlm && <Stat label="Tokens in / out today" value={`${compact(p.today.tokens_in)} / ${compact(p.today.tokens_out)}`} />}
        {isLlm && <Stat label="Tokens this month" value={compact(p.month.tokens)} />}
        {p.name === "tavily" && <Stat label="Credits this month" value={n(p.month.credits)} />}
        {p.name === "serper" && <Stat label="Credits this month" value={n(p.month.credits)} />}
        {p.month.rate_limited > 0 && <Stat label="Rate-limited" value={n(p.month.rate_limited)} />}
      </div>

      <div className="mt-4"><Spark p={p} /></div>
      <div className="mt-2"><ErrorNote error={err} /></div>
      <div className="mt-4 flex flex-wrap gap-2 border-t border-line pt-4">
        {p.state === "disconnected"
          ? <Button disabled={busy} onClick={() => act("reconnect")}><Plug className="mr-1.5 h-4 w-4" aria-hidden />Reconnect</Button>
          : <Button disabled={busy || !p.configured} onClick={() => act("disconnect")}><PlugZap className="mr-1.5 h-4 w-4" aria-hidden />Disconnect</Button>}
        <Button onClick={() => setEditing(true)}>Edit limit</Button>
      </div>
      {editing && <EditLimit p={p} onClose={() => setEditing(false)} />}
    </Card>
  );
}

export default function UsagePage() {
  const { data, error } = useSWR<Usage>("/usage", fetcher, { refreshInterval: 30000 });
  return (
    <div>
      <PageHeader title="API usage" description="What each connected service has used, how close it is to its free limit, and a switch to turn it off." />
      <ErrorNote error={error} />
      {!data && !error && <div className="grid gap-4 sm:grid-cols-3"><Skeleton className="h-24" /><Skeleton className="h-24" /><Skeleton className="h-24" /></div>}
      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-3">
            <Card className="p-4"><div className="text-sm text-muted">Calls this month</div><div className="mt-1 text-2xl font-semibold tabular-nums">{n(data.totals.requests_month)}</div></Card>
            <Card className="p-4"><div className="text-sm text-muted">AI tokens this month</div><div className="mt-1 text-2xl font-semibold tabular-nums">{compact(data.totals.tokens_month)}</div></Card>
            <Card className="p-4"><div className="text-sm text-muted">Search credits this month</div><div className="mt-1 text-2xl font-semibold tabular-nums">{n(data.totals.credits_month)}</div></Card>
          </div>

          {data.totals.requests_month === 0 && (
            <p className="mt-5 rounded-lg border border-line bg-surface px-4 py-3 text-sm text-muted">
              Nothing has been recorded yet. Counts start the first time the app calls one of these APIs: run a scan from
              Discovery History, or press Prepare email on an application. If you already did that and this is still empty,
              the database migration or the worker has not picked up the update (see the setup notes).
            </p>
          )}

          {data.alerts.length > 0 && (
            <div role="alert" className="mt-5 space-y-2">
              {data.alerts.map((a) => (
                <div key={a.provider} className={cn("flex items-center gap-2 rounded-lg px-4 py-3 text-sm", a.state === "limit_reached" ? "bg-rose-soft text-rose" : "bg-amber-soft text-amber")}>
                  <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden />{a.message} Use the Disconnect button on its card below.
                </div>
              ))}
            </div>
          )}

          <div className="mt-6 grid gap-4 lg:grid-cols-2">
            {data.providers.map((p) => <ProviderCard key={p.name} p={p} />)}
          </div>
          <p className="mt-6 text-xs text-muted">
            Disconnect switches an API off inside this app only. Your key stays in .env, and you can reconnect any time.
            Counts start from when this page was added. Limits are estimates from public free-tier pages, so check your provider&apos;s dashboard.
          </p>
        </>
      )}
    </div>
  );
}