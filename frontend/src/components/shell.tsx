"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import useSWR from "swr";
import {
  BarChart3,
  FileText,
  Gauge,
  History,
  Inbox,
  LayoutDashboard,
  Link2,
  LogOut,
  Mail,
  Menu,
  Search,
  Settings,
  X,
} from "lucide-react";
import { auth, fetcher } from "@/lib/api";
import type { AppCounts, Dashboard } from "@/lib/types";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard },
  { href: "/email", label: "Email Applications", icon: Mail },
  { href: "/links", label: "Apply Through Link", icon: Link2 },
  { href: "/resumes", label: "Resume Library", icon: FileText },
  { href: "/discovery", label: "Discovery History", icon: Search },
  { href: "/history", label: "Application History", icon: History },
  { href: "/analytics", label: "Analytics", icon: BarChart3 },
  { href: "/usage", label: "API Usage", icon: Gauge },
  { href: "/settings", label: "Settings", icon: Settings },
];

export function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const [ready, setReady] = useState(false);
  const [open, setOpen] = useState(false);
  const { data } = useSWR<Dashboard>(ready ? "/dashboard" : null, fetcher, {
    refreshInterval: 30000,
  });
  const { data: usage } = useSWR<{
    alerts: { provider: string; state: string; message: string }[];
  }>(ready ? "/usage" : null, fetcher, { refreshInterval: 60000 });

  const { data: counts } = useSWR<AppCounts>(
    ready ? "/applications/counts" : null,
    fetcher,
    { refreshInterval: 30000 },
  );

  useEffect(() => {
    if (!auth.get()) router.replace("/login");
    else setReady(true);
  }, [router]);
  useEffect(() => setOpen(false), [path]);
  if (!ready) return null;

  const badge = (href: string) =>
    href === "/email"
      ? (counts?.email.active ?? 0)
      : href === "/links"
        ? (counts?.link.active ?? 0)
        : 0;

  const nav = (
    <nav aria-label="Main" className="flex flex-col gap-0.5 px-3">
      {NAV.map(({ href, label, icon: Icon }) => {
        const active = href === "/" ? path === "/" : path.startsWith(href);
        const n = badge(href);
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
              active
                ? "bg-pine-soft text-pine"
                : "text-muted hover:bg-paper hover:text-ink",
            )}
          >
            <Icon className="h-4 w-4" aria-hidden />
            <span className="flex-1">{label}</span>
            {n > 0 && (
              <span
                key={n}
                className={cn(
                  "animate-pop rounded-md px-1.5 text-xs tabular-nums",
                  active ? "bg-pine/10" : "bg-line text-muted",
                )}
              >
                {n}
              </span>
            )}
          </Link>
        );
      })}
    </nav>
  );

  const status = data?.system;
  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[248px_1fr]">
      <aside className="sticky top-0 hidden h-screen flex-col border-r border-line bg-surface py-5 lg:flex">
        <div className="mb-6 flex items-center gap-2 px-6">
          <div className="grid h-7 w-7 place-items-center rounded-lg bg-pine text-white">
            <Inbox className="h-4 w-4" aria-hidden />
          </div>
          <span className="text-[15px] font-semibold tracking-tight">
            AI Job Hunter
          </span>
        </div>
        {nav}
        <div className="mt-auto space-y-3 px-6">
          {status && (
            <div className="space-y-1.5 text-xs text-muted">
              <StatusLine
                ok={status.gmail_connected}
                label={
                  status.gmail_connected
                    ? "Gmail connected"
                    : "Gmail not connected"
                }
              />
              <StatusLine
                ok={status.auto_send_enabled && !status.send_halted}
                warn={status.send_halted}
                label={
                  status.send_halted
                    ? "Sending halted"
                    : status.auto_send_enabled
                      ? "Auto-send on"
                      : "Auto-send off"
                }
              />
              <StatusLine
                ok={!status.scheduler_paused}
                label={
                  status.scheduler_paused
                    ? "Scheduler paused"
                    : "Scheduler running"
                }
              />
            </div>
          )}
          <button
            onClick={() => {
              auth.clear();
              router.replace("/login");
            }}
            className="flex items-center gap-2 text-sm text-muted hover:text-ink"
          >
            <LogOut className="h-4 w-4" aria-hidden /> Sign out
          </button>
        </div>
      </aside>

      <div className="min-w-0">
        <header className="flex items-center justify-between border-b border-line bg-surface px-4 py-3 lg:hidden">
          <span className="text-[15px] font-semibold">AI Job Hunter</span>
          <button
            aria-label={open ? "Close menu" : "Open menu"}
            onClick={() => setOpen(!open)}
            className="rounded-lg p-2 hover:bg-paper"
          >
            {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
          </button>
        </header>
        {open && (
          <div className="border-b border-line bg-surface py-3 lg:hidden">
            {nav}
          </div>
        )}
        {status?.send_halted && (
          <div
            role="status"
            className="border-b border-rose/20 bg-rose-soft px-6 py-2.5 text-sm text-rose"
          >
            Sending is halted: {status.send_halt_reason}. Fix the cause, then
            resume sending in Settings.
          </div>
        )}
        {usage && usage.alerts.length > 0 && (
          <div
            role="status"
            className="border-b border-amber/20 bg-amber-soft px-6 py-2.5 text-sm text-amber"
          >
            {usage.alerts[0].message}
            {usage.alerts.length > 1
              ? ` (+${usage.alerts.length - 1} more)`
              : ""}{" "}
            <Link href="/usage" className="font-medium underline">
              Review API usage
            </Link>
          </div>
        )}
        <main className="mx-auto max-w-[1200px] px-4 py-8 sm:px-8">
          {children}
        </main>
      </div>
    </div>
  );
}

function StatusLine({
  ok,
  warn,
  label,
}: {
  ok: boolean;
  warn?: boolean;
  label: string;
}) {
  return (
    <div className="flex items-center gap-2">
      <span
        className={cn(
          "h-1.5 w-1.5 rounded-full",
          warn ? "bg-rose" : ok ? "bg-pine" : "bg-faint",
        )}
        aria-hidden
      />
      {label}
    </div>
  );
}
