import { Badge } from "@/components/ui/primitives";
import { cn, FRESH_LABEL, STATUS_LABEL } from "@/lib/utils";
import type { Verification } from "@/lib/types";

/** Match score as a ring. The number is the point; the ring only shows how far from the 100 ceiling it is. */
export function ScoreRing({ score, size = 44 }: { score: number | null; size?: number }) {
  const r = (size - 6) / 2, c = 2 * Math.PI * r;
  const s = score ?? 0;
  const tone = score == null ? "#8A93A1" : s >= 70 ? "#0E6B57" : s >= 50 ? "#B45309" : "#B42318";
  return (
    <div className="relative shrink-0" style={{ width: size, height: size }} role="img"
      aria-label={score == null ? "No resume match" : `Resume match ${Math.round(s)} out of 100`}>
      <svg width={size} height={size} className="-rotate-90">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="#E4E7EC" strokeWidth={3.5} />
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={tone} strokeWidth={3.5} strokeLinecap="round"
          strokeDasharray={c} strokeDashoffset={c * (1 - s / 100)} />
      </svg>
      <span className="absolute inset-0 grid place-items-center text-[13px] font-semibold tabular-nums">{score == null ? "–" : Math.round(s)}</span>
    </div>
  );
}

const CHECKS: [keyof Verification, string][] = [
  ["job_details_valid", "Job"], ["candidate_details_valid", "Candidate"], ["email_content_valid", "Content"],
  ["recipient_valid", "Recipient"], ["attachment_valid", "Attachment"],
];

/** Five segments, one per independent check. Grey = not run yet; green = passed; red = failed. */
export function VerificationLedger({ v, compact = false }: { v: Verification | null | undefined; compact?: boolean }) {
  return (
    <div className={cn("flex gap-1", compact ? "w-full" : "w-full max-w-sm")} role="group"
      aria-label={v ? `Verification ${v.verification_status}` : "Verification not run"}>
      {CHECKS.map(([key, label]) => {
        const ok = v ? (v[key] as boolean) : null;
        return (
          <div key={key} className="min-w-0 flex-1">
            <div className={cn("h-1.5 rounded-full", ok == null ? "bg-line" : ok ? "bg-pine" : "bg-rose")} />
            {!compact && <p className={cn("mt-1 truncate text-[11px]", ok === false ? "text-rose" : "text-faint")}>{label}</p>}
          </div>
        );
      })}
    </div>
  );
}

const TONE: Record<string, "good" | "warn" | "bad" | "info" | "neutral"> = {
  SENT: "good", REPLIED: "good", APPLIED: "good", READY_TO_SEND: "info", MATCHED: "info", CONTACT_DISCOVERED: "info",
  PROCESSING: "info", REVIEW_REQUIRED: "warn", VERIFICATION_FAILED: "bad", SEND_FAILED: "bad", NEW: "neutral",
  CLOSED: "neutral", SAVED: "neutral", NOT_INTERESTED: "neutral",
};
export const StatusBadge = ({ status }: { status: string }) => <Badge tone={TONE[status] ?? "neutral"}>{STATUS_LABEL[status] ?? status}</Badge>;

const VTONE: Record<string, "good" | "warn" | "bad" | "neutral"> = {
  VERIFIED: "good", PROBABLY_VALID: "warn", ACCEPT_ALL: "warn", UNKNOWN: "warn", INVALID: "bad", UNSUPPORTED_DOMAIN: "bad",
};
export const VerifyBadge = ({ status }: { status: string | null }) =>
  status ? <Badge tone={VTONE[status] ?? "neutral"}>{status === "VERIFIED" ? "Verified recipient" : status.replace(/_/g, " ").toLowerCase().replace(/^./, (c) => c.toUpperCase())}</Badge> : null;

export const FreshBadge = ({ f }: { f: string }) =>
  <Badge tone={f === "24h" ? "good" : f === "older" || f === "unknown" ? "neutral" : "info"}>{FRESH_LABEL[f] ?? f}</Badge>;
