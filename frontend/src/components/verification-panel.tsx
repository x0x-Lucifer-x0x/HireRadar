"use client";
import { useState } from "react";
import { AlertTriangle, Check, ChevronDown, ExternalLink, ShieldAlert } from "lucide-react";
import { Button, linkButtonClass } from "@/components/ui/button";
import { Textarea } from "@/components/ui/primitives";
import { VerificationLedger } from "@/components/signals";
import { api } from "@/lib/api";
import type { AppEmail, CheckLinks, Finding } from "@/lib/types";
import { cn, dateTime } from "@/lib/utils";

function FindingItem({ f, i, tone }: { f: Finding; i: number; tone: "hard" | "soft" }) {
  return (
    <li className="animate-card-in rounded-lg border border-line bg-surface p-3" style={{ animationDelay: `${i * 50}ms` }}>
      <p className="flex items-start gap-2 text-sm font-medium">
        {tone === "hard" ? <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose" aria-hidden /> : <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber" aria-hidden />}
        {f.title}
      </p>
      {f.what && <p className="mt-1 pl-6 text-sm text-muted">{f.what}</p>}
      <p className="mt-1 pl-6 text-sm"><span className="text-faint">What to do: </span>{f.fix}</p>
    </li>
  );
}

function Links({ links }: { links?: CheckLinks }) {
  const items = [["Open job post", links?.post], ["Company website", links?.company], ["Search the company", links?.search]] as const;
  const shown = items.filter(([, u]) => !!u);
  if (!shown.length) return null;
  return (
    <div className="mt-3 flex flex-wrap gap-2">
      {shown.map(([label, url]) => (
        <a key={label} href={url!} target="_blank" rel="noopener noreferrer" className={cn(linkButtonClass("secondary", "sm"), "gap-1.5")}>
          {label}<ExternalLink className="h-3 w-3" aria-hidden />
        </a>
      ))}
    </div>
  );
}

/** Everything a person needs to decide about one email: what we found, what to do, and (for soft findings) Approve anyway. */
export function VerificationPanel({ appId, email: e, links, autoSendOn, onChanged }: {
  appId: number; email: AppEmail; links?: CheckLinks; autoSendOn: boolean; onChanged: () => void;
}) {
  const v = e.verification;
  const [confirming, setConfirming] = useState(false);
  const [checked, setChecked] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  if (!v) return <p className="text-sm text-muted">Not verified yet. Press Re-verify below.</p>;
  const hard = v.hard ?? [], soft = v.soft ?? [], notes = v.notes ?? [];
  const passed = v.verification_status === "PASSED";
  const approved = !!e.manually_approved && e.status === "VERIFIED";
  const old = !v.findings;  // saved before plain-language findings existed

  const approve = async () => {
    setBusy(true); setErr(null);
    try {
      const res = await api<{ results: { approved: boolean; title: string; fix: string; blocking?: { title: string }[] }[] }>(
        `/applications/${appId}/approve-anyway`, { method: "POST", json: { confirm: true, note: note.trim() || null } });
      const bad = res.results.find((r) => !r.approved);
      if (bad) setErr(`${bad.title}. ${bad.blocking?.map((b) => b.title).join("; ") ?? bad.fix}`);
      else { setConfirming(false); setChecked(false); }
      onChanged();
    } catch (x) { setErr(x instanceof Error ? x.message : "Couldn't approve. Try again."); }
    finally { setBusy(false); }
  };

  const banner = passed
    ? { cls: "bg-pine-soft text-pine", icon: <Check className="h-4 w-4" />, head: "All checks passed", body: "This email is safe to send." }
    : approved
      ? { cls: "bg-pine-soft text-pine", icon: <Check className="h-4 w-4" />, head: "You approved this anyway",
          body: `${e.approved_at ? dateTime(e.approved_at) + ". " : ""}It's ready to send. If anything new comes up, the approval is cancelled.` }
      : hard.length
        ? { cls: "bg-rose-soft text-rose", icon: <ShieldAlert className="h-4 w-4" />, head: "Blocked",
            body: "Fix the items under “Must fix”. They can't be approved anyway." }
        : soft.length && !old
          ? { cls: "bg-amber-soft text-amber", icon: <AlertTriangle className="h-4 w-4" />, head: "Needs your OK",
              body: `We couldn't confirm ${soft.length === 1 ? "one thing" : `${soft.length} things`}. Check ${soft.length === 1 ? "it" : "them"}, then approve anyway if you're happy.` }
          : { cls: "bg-amber-soft text-amber", icon: <AlertTriangle className="h-4 w-4" />, head: "Not passed", body: "Press Re-verify for a clearer explanation." };

  return (
    <div>
      <VerificationLedger v={v} />
      <div key={banner.head} className={cn("mt-4 flex animate-fade-in items-start gap-2 rounded-lg px-3 py-2.5 text-sm", banner.cls)} role="status">
        <span className="mt-0.5">{banner.icon}</span>
        <div><p className="font-medium">{banner.head}</p><p className="opacity-90">{banner.body}</p></div>
      </div>

      {hard.length > 0 && (
        <section className="mt-5"><h4 className="mb-2 text-sm font-semibold">Must fix</h4>
          <ul className="space-y-2">{hard.map((f, i) => <FindingItem key={f.code + i} f={f} i={i} tone="hard" />)}</ul></section>
      )}

      {soft.length > 0 && (
        <section className="mt-5"><h4 className="mb-2 text-sm font-semibold">Check manually</h4>
          <ul className="space-y-2">{soft.map((f, i) => <FindingItem key={f.code + i} f={f} i={i} tone="soft" />)}</ul>
          <Links links={links} />
        </section>
      )}

      {v.can_approve_anyway && !approved && (
        <div className="mt-5">
          {autoSendOn ? (
            <p className="rounded-lg border border-line px-3 py-2 text-sm text-muted">Approve anyway only works in manual mode. Turn auto-send off in Settings to use it.</p>
          ) : !confirming ? (
            <Button onClick={() => setConfirming(true)}>Approve anyway</Button>
          ) : (
            <div className="animate-fade-in space-y-3 rounded-lg border border-amber/40 bg-surface p-4">
              <p className="text-sm font-medium">You&apos;re approving this email with these open:</p>
              <ul className="list-disc space-y-0.5 pl-5 text-sm text-muted">{soft.map((f) => <li key={f.code + f.title}>{f.title}</li>)}</ul>
              <label className="flex cursor-pointer items-start gap-2 text-sm">
                <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[#0E6B57]" checked={checked} onChange={(ev) => setChecked(ev.target.checked)} />
                I&apos;ve checked these and I&apos;m happy to send.
              </label>
              <Textarea aria-label="Note (optional)" placeholder="Note for your records (optional)" className="min-h-[60px]" value={note} onChange={(ev) => setNote(ev.target.value)} />
              {err && <p role="alert" className="text-sm text-rose">{err}</p>}
              <div className="flex gap-2">
                <Button variant="primary" disabled={!checked || busy} onClick={approve}>{busy ? "Approving…" : "Approve anyway"}</Button>
                <Button variant="ghost" disabled={busy} onClick={() => { setConfirming(false); setErr(null); }}>Cancel</Button>
              </div>
              <p className="text-xs text-faint">This is logged. You still press Send now afterwards, and every send rule still applies.</p>
            </div>
          )}
        </div>
      )}

      {notes.length > 0 && (
        <details className="group mt-5 text-sm">
          <summary className="flex cursor-pointer list-none items-center gap-1 text-muted hover:text-ink">
            <ChevronDown className="h-4 w-4 transition-transform group-open:rotate-180" aria-hidden />Minor notes ({notes.length})
          </summary>
          <ul className="mt-2 space-y-1 pl-5 text-muted">{notes.map((f, i) => <li key={f.code + i} className="list-disc">{f.title}{f.what ? `: ${f.what}` : ""}</li>)}</ul>
        </details>
      )}
      {old && v.errors.length > 0 && !hard.length && (
        <ul className="mt-4 list-disc space-y-1 pl-5 text-sm text-muted">{v.errors.map((x) => <li key={x}>{x.replace(/^CRITICAL: /, "")}</li>)}</ul>
      )}
      <p className="mt-4 text-xs text-faint">Checked {dateTime(v.created_at)}</p>
    </div>
  );
}
