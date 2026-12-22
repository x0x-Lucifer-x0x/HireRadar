"use client";
import { useEffect, useState } from "react";
import useSWR from "swr";
import { Button } from "@/components/ui/button";
import { Badge, Card, ErrorNote, Input, Label, PageHeader, Select, Skeleton, Textarea } from "@/components/ui/primitives";
import { Switch } from "@/components/ui/switch";
import { api, fetcher } from "@/lib/api";
import type { SettingsPayload } from "@/lib/types";

function Block({ title, description, children }: { title: string; description?: string; children: React.ReactNode }) {
  return (
    <section className="grid gap-4 border-b border-line py-7 first:pt-0 last:border-0 md:grid-cols-[240px_1fr]">
      <div><h2 className="text-sm font-semibold">{title}</h2>{description && <p className="mt-1 text-sm text-muted">{description}</p>}</div>
      <div className="min-w-0">{children}</div>
    </section>
  );
}

export default function Settings() {
  const { data, error, mutate } = useSWR<SettingsPayload>("/settings", fetcher);
  const [err, setErr] = useState<unknown>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [vals, setVals] = useState<Record<string, any>>({});
  const [profile, setProfile] = useState<Record<string, any>>({});
  const [confirm, setConfirm] = useState("");
  const [imp, setImp] = useState({ url: "", text: "" });
  const [src, setSrc] = useState({ adapter: "rss", label: "", url: "" });
  const [sup, setSup] = useState({ kind: "domain", value: "", reason: "" });
  const { data: sups, mutate: reloadSup } = useSWR<{ items: { id: number; kind: string; value: string; reason: string | null }[] }>("/suppression", fetcher);

  useEffect(() => { if (data) { setVals(data.settings); setProfile(data.candidate_profile); } }, [data]);

  async function act(fn: () => Promise<any>, ok?: string) {
    setErr(null); setMsg(null);
    try { const r = await fn(); if (ok) setMsg(typeof ok === "string" ? ok : null); await mutate(); return r; } catch (e) { setErr(e); }
  }
  const set = (k: string, v: any) => setVals((s) => ({ ...s, [k]: v }));
  const list = (v: any) => (Array.isArray(v) ? v.join(", ") : "");
  const csv = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);

  if (error) return <ErrorNote error={error} />;
  if (!data) return <Skeleton className="h-64" />;
  const autoOn = data.settings.auto_send_enabled;
  const halted = data.settings.send_halted;

  return (
    <>
      <PageHeader title="Settings" description="Connect services, set safety limits, and decide what runs on its own." />
      <ErrorNote error={err} />
      {msg && <p role="status" className="mb-4 rounded-lg bg-pine-soft px-3 py-2 text-sm text-pine">{msg}</p>}

      <Block title="Connections" description="Anything not configured is skipped. The rest keeps working.">
        <ul className="divide-y divide-line rounded-card border border-line bg-surface">
          {data.providers.map((p) => (
            <li key={p.name} className="flex items-center justify-between gap-3 px-4 py-2.5 text-sm">
              <div><span className="font-medium capitalize">{p.name.replace("_", " ")}</span>
                {!p.configured && <p className="text-xs text-muted">Add {p.missing.join(", ")} to .env and restart.</p>}
                {data.provider_usage[p.name] && <p className="text-xs text-faint">{data.provider_usage[p.name].requests_used} requests · about ${data.provider_usage[p.name].cost_estimate_usd.toFixed(3)}</p>}</div>
              <Badge tone={p.configured ? "good" : "neutral"}>{p.configured ? "Configured" : "Not configured"}</Badge>
            </li>))}
        </ul>
      </Block>

      <Block title="Gmail" description="Applications are sent from your own account through Google's official API. Your password is never stored; the access token is encrypted.">
        <div className="flex flex-wrap items-center gap-3">
          <Badge tone={data.gmail.connected ? "good" : "neutral"}>{data.gmail.connected ? `Connected${data.gmail.address ? ` as ${data.gmail.address}` : ""}` : "Not connected"}</Badge>
          {data.gmail.connected
            ? <Button onClick={() => act(() => api("/gmail/disconnect", { method: "POST" }), "Gmail disconnected. Auto-send was turned off.")}>Disconnect</Button>
            : <Button variant="primary" onClick={() => act(async () => { const r = await api<{ url: string }>("/gmail/connect"); window.location.href = r.url; })}>Connect Gmail</Button>}
        </div>
        {!data.encryption_configured && <p className="mt-2 text-sm text-amber">Set APP_ENCRYPTION_KEY in .env before connecting. Tokens cannot be stored without it.</p>}
      </Block>

      <Block title="Automatic sending" description="Off by default. When on, emails that pass every check are sent without asking you per job.">
        <div className="space-y-3">
          <div className="flex items-center gap-3"><Badge tone={autoOn ? "good" : "neutral"}>{autoOn ? "On" : "Off"}</Badge>
            {halted && <Badge tone="bad">Halted: {data.settings.send_halt_reason}</Badge>}</div>
          {halted && <Button onClick={() => act(() => api("/settings/resume-sending", { method: "POST" }), "Sending can run again.")}>I fixed the cause, resume sending</Button>}
          {autoOn ? <Button variant="danger" onClick={() => act(() => api("/settings/auto-send", { method: "POST", json: { enable: false } }), "Auto-send is off.")}>Turn off auto-send</Button> : (
            <div className="max-w-md space-y-2">
              <Label htmlFor="confirm">Type ENABLE AUTO SEND to confirm</Label>
              <div className="flex gap-2"><Input id="confirm" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
                <Button variant="primary" disabled={confirm !== "ENABLE AUTO SEND"} onClick={() => act(() => api("/settings/auto-send", { method: "POST", json: { enable: true, confirm } }), "Auto-send is on.")}>Enable</Button></div>
              <p className="text-xs text-muted">Needs Gmail connected and at least one processed resume. Try a few manual sends first.</p>
            </div>)}
        </div>
      </Block>

      <Block title="Safety limits">
        <div className="grid max-w-lg gap-3 sm:grid-cols-2">
          {([["daily_send_limit", "New applications per day"], ["max_contacts_per_job", "Recipients per job"], ["company_cooldown_days", "Days between emails to one company"], ["match_threshold", "Strong match score"], ["max_experience_years", "Maximum years required"]] as const).map(([k, l]) => (
            <div key={k} className="space-y-1.5"><Label htmlFor={k}>{l}</Label><Input id={k} type="number" min={0} step="any" value={vals[k] ?? ""} onChange={(e) => set(k, Number(e.target.value))} /></div>))}
          <div className="space-y-1.5 sm:col-span-2"><Label htmlFor="mev">Lowest recipient check allowed to send</Label>
            <Select id="mev" className="w-full" value={vals.min_email_verification} onChange={(e) => set("min_email_verification", e.target.value)}>
              <option value="VERIFIED">Verified only (recommended)</option><option value="PROBABLY_VALID">Probably valid too</option></Select></div>
        </div>
        <Button className="mt-4" variant="primary" onClick={() => act(() => api("/settings", { method: "PUT", json: { values: Object.fromEntries(["daily_send_limit", "max_contacts_per_job", "company_cooldown_days", "match_threshold", "max_experience_years", "min_email_verification"].map((k) => [k, vals[k]])) } }), "Limits saved.")}>Save limits</Button>
      </Block>

      <Block title="What to look for" description="Cities, extra role keywords and the daily search times (Asia/Kolkata, HH:MM, comma separated).">
        <div className="max-w-xl space-y-3">
          <div className="space-y-1.5"><Label htmlFor="cities">Cities</Label><Input id="cities" value={list(vals.enabled_cities)} onChange={(e) => set("enabled_cities", csv(e.target.value))} /></div>
          <div className="space-y-1.5"><Label htmlFor="kw">Extra role keywords</Label><Input id="kw" value={list(vals.extra_keywords)} onChange={(e) => set("extra_keywords", csv(e.target.value))} placeholder="e.g. Robotics Engineer, Data Engineer" /></div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5"><Label htmlFor="wd">Weekday times</Label><Input id="wd" value={list(vals.weekday_schedule)} onChange={(e) => set("weekday_schedule", csv(e.target.value))} /></div>
            <div className="space-y-1.5"><Label htmlFor="we">Weekend times</Label><Input id="we" value={list(vals.weekend_schedule)} onChange={(e) => set("weekend_schedule", csv(e.target.value))} /></div></div>
          <Toggle label="Include non-technical roles" v={vals.enable_nontechnical_roles} on={(b) => set("enable_nontechnical_roles", b)} />
          <Toggle label="Let the schedule adapt to when posts appear (after two weeks of data)" v={vals.adaptive_scheduling_enabled} on={(b) => set("adaptive_scheduling_enabled", b)} />
          <Toggle label="Track replies in Gmail (read-only, never replies for you)" v={vals.reply_tracking_enabled} on={(b) => set("reply_tracking_enabled", b)} />
          <Button variant="primary" onClick={() => act(() => api("/settings", { method: "PUT", json: { values: Object.fromEntries(["enabled_cities", "extra_keywords", "weekday_schedule", "weekend_schedule", "enable_nontechnical_roles", "adaptive_scheduling_enabled", "reply_tracking_enabled"].map((k) => [k, vals[k]])) } }), "Saved.")}>Save</Button>
        </div>
      </Block>

      <Block title="Your details" description="Used in emails alongside your resume. Leave a field empty to leave it out; nothing is invented.">
        <div className="grid max-w-xl gap-3 sm:grid-cols-2">
          {([["full_name", "Full name"], ["email", "Email"], ["phone", "Phone"], ["graduation_year", "Graduation year"], ["github_url", "GitHub"], ["linkedin_url", "LinkedIn"], ["portfolio_url", "Portfolio"]] as const).map(([k, l]) => (
            <div key={k} className="space-y-1.5"><Label htmlFor={`p-${k}`}>{l}</Label><Input id={`p-${k}`} value={profile[k] ?? ""} onChange={(e) => setProfile({ ...profile, [k]: k === "graduation_year" ? (e.target.value ? Number(e.target.value) : null) : e.target.value || null })} /></div>))}
        </div>
        <Button className="mt-4" variant="primary" onClick={() => act(() => api("/candidate-profile", { method: "PUT", json: profile }), "Details saved.")}>Save details</Button>
      </Block>

      <Block title="Import a post" description="Paste a hiring post link and, if the page needs a login, the post text. Use this for LinkedIn posts the system can't read itself.">
        <div className="max-w-xl space-y-2">
          <Input placeholder="https://…" aria-label="Post URL" value={imp.url} onChange={(e) => setImp({ ...imp, url: e.target.value })} />
          <Textarea placeholder="Paste the post text" aria-label="Post text" value={imp.text} onChange={(e) => setImp({ ...imp, text: e.target.value })} />
          <Button variant="primary" disabled={!imp.url} onClick={() => act(async () => { const r = await api<{ status: string; reason: string | null }>("/jobs/import", { method: "POST", json: { url: imp.url, text: imp.text || null } }); setMsg(r.status === "rejected" ? `Not added: ${r.reason}` : r.status === "duplicate" ? "Already in your list." : "Post added."); setImp({ url: "", text: "" }); })}>Import</Button>
        </div>
      </Block>

      <Block title="Extra sources" description="RSS feeds and company hiring pages to watch.">
        <ul className="mb-3 divide-y divide-line rounded-card border border-line bg-surface">
          {data.sources.length === 0 && <li className="px-4 py-3 text-sm text-muted">None added.</li>}
          {data.sources.map((s) => <li key={s.id} className="flex items-center justify-between gap-3 px-4 py-2 text-sm"><span className="truncate">{s.label} <span className="text-muted">· {s.url}</span></span>
            <Button size="sm" variant="ghost" onClick={() => act(() => api(`/sources/${s.id}`, { method: "DELETE" }))}>Remove</Button></li>)}
        </ul>
        <div className="flex max-w-xl flex-wrap gap-2">
          <Select aria-label="Type" value={src.adapter} onChange={(e) => setSrc({ ...src, adapter: e.target.value })}><option value="rss">RSS feed</option><option value="company_site">Company page</option></Select>
          <Input className="w-40" placeholder="Name" aria-label="Name" value={src.label} onChange={(e) => setSrc({ ...src, label: e.target.value })} />
          <Input className="min-w-[200px] flex-1" placeholder="https://…" aria-label="URL" value={src.url} onChange={(e) => setSrc({ ...src, url: e.target.value })} />
          <Button disabled={!src.label || !src.url} onClick={() => act(async () => { await api("/sources", { method: "POST", json: src }); setSrc({ ...src, label: "", url: "" }); })}>Add</Button>
        </div>
      </Block>

      <Block title="Do not contact" description="Emails and domains the system must never write to.">
        <ul className="mb-3 divide-y divide-line rounded-card border border-line bg-surface">
          {(sups?.items ?? []).length === 0 && <li className="px-4 py-3 text-sm text-muted">Nobody is blocked.</li>}
          {sups?.items.map((s) => <li key={s.id} className="flex items-center justify-between px-4 py-2 text-sm"><span>{s.value} <span className="text-muted">· {s.kind}{s.reason ? ` · ${s.reason}` : ""}</span></span>
            <Button size="sm" variant="ghost" onClick={async () => { await api(`/suppression/${s.id}`, { method: "DELETE" }); reloadSup(); }}>Remove</Button></li>)}
        </ul>
        <div className="flex max-w-xl flex-wrap gap-2">
          <Select aria-label="Kind" value={sup.kind} onChange={(e) => setSup({ ...sup, kind: e.target.value })}><option value="domain">Domain</option><option value="email">Email</option></Select>
          <Input className="min-w-[200px] flex-1" placeholder={sup.kind === "domain" ? "example.com" : "name@example.com"} aria-label="Value" value={sup.value} onChange={(e) => setSup({ ...sup, value: e.target.value })} />
          <Button disabled={!sup.value} onClick={() => act(async () => { await api("/suppression", { method: "POST", json: { ...sup, reason: sup.reason || null } }); setSup({ ...sup, value: "" }); reloadSup(); })}>Block</Button>
        </div>
      </Block>
    </>
  );
}

function Toggle({ label, v, on }: { label: string; v: boolean; on: (b: boolean) => void }) {
  return <label className="flex items-center gap-3 text-sm"><Switch checked={!!v} onCheckedChange={on} aria-label={label} />{label}</label>;
}
