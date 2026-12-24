import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export const cn = (...inputs: ClassValue[]) => twMerge(clsx(inputs));

export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return "Unknown";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 14) return `${Math.round(s / 86400)} d ago`;
  return new Date(iso).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

/** "3s ago", "1 min ago", "2 h ago", "3 d ago". Used for when WE found a job. */
export function foundAgo(
  iso: string | null | undefined,
  now: number = Date.now(),
): string {
  if (!iso) return "Unknown";
  const s = Math.max(0, Math.floor((now - new Date(iso).getTime()) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 86400 * 30) return `${Math.floor(s / 86400)} d ago`;
  return new Date(iso).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

/** Day bucket used for the dividers in the list: Today / Yesterday / Earlier. */
export function dayGroup(
  iso: string | null | undefined,
  now: Date = new Date(),
): "Today" | "Yesterday" | "Earlier" {
  if (!iso) return "Earlier";
  const d = new Date(iso);
  const start = (x: Date) =>
    new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((start(now) - start(d)) / 86400000);
  return diff <= 0 ? "Today" : diff === 1 ? "Yesterday" : "Earlier";
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-IN", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export const SOURCE_LABEL: Record<string, string> = {
  linkedin: "LinkedIn",
  x: "X",
  reddit: "Reddit",
  rss: "RSS",
  company_site: "Company site",
  web_search: "Web search",
  manual: "Imported",
};

export const STATUS_LABEL: Record<string, string> = {
  NEW: "New",
  PROCESSING: "Processing",
  MATCHED: "Matched",
  CONTACT_DISCOVERED: "Contact found",
  VERIFICATION_FAILED: "Verification failed",
  READY_TO_SEND: "Ready to send",
  SENT: "Sent",
  SEND_FAILED: "Send failed",
  REVIEW_REQUIRED: "Needs review",
  REPLIED: "Replied",
  CLOSED: "Closed",
  SAVED: "Saved",
  APPLIED: "Applied",
  NOT_INTERESTED: "Not interested",
};

export const FRESH_LABEL: Record<string, string> = {
  "24h": "Last 24 hours",
  "48h": "Last 48 hours",
  "7d": "This week",
  older: "Older than a week",
  unknown: "Date unknown",
};

export function experienceLabel(j: {
  fresher_eligible: boolean | null;
  experience_requirement: string | null;
}): string {
  if (j.experience_requirement) return j.experience_requirement;
  if (j.fresher_eligible) return "Freshers welcome";
  return "Experience not stated";
}
