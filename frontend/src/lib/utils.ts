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
  return new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export const SOURCE_LABEL: Record<string, string> = {
  linkedin: "LinkedIn", x: "X", reddit: "Reddit", rss: "RSS", company_site: "Company site",
  web_search: "Web search", manual: "Imported",
};

export const STATUS_LABEL: Record<string, string> = {
  NEW: "New", PROCESSING: "Processing", MATCHED: "Matched", CONTACT_DISCOVERED: "Contact found",
  VERIFICATION_FAILED: "Verification failed", READY_TO_SEND: "Ready to send", SENT: "Sent", SEND_FAILED: "Send failed",
  REVIEW_REQUIRED: "Needs review", REPLIED: "Replied", CLOSED: "Closed", SAVED: "Saved", APPLIED: "Applied",
  NOT_INTERESTED: "Not interested",
};

export const FRESH_LABEL: Record<string, string> = {
  "24h": "Last 24 hours", "48h": "Last 48 hours", "7d": "This week", older: "Older than a week", unknown: "Date unknown",
};

export function experienceLabel(j: { fresher_eligible: boolean | null; experience_requirement: string | null }): string {
  if (j.experience_requirement) return j.experience_requirement;
  if (j.fresher_eligible) return "Freshers welcome";
  return "Experience not stated";
}
