"use client";
import { useState } from "react";
import useSWR, { mutate } from "swr";
import { ExternalLink, Globe } from "lucide-react";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Button, linkButtonClass } from "@/components/ui/button";
import {
  Badge,
  Card,
  ErrorNote,
  Skeleton,
  Textarea,
} from "@/components/ui/primitives";
import {
  FreshBadge,
  ScoreRing,
  StatusBadge,
  VerificationLedger,
  VerifyBadge,
} from "@/components/signals";
import { api, fetcher } from "@/lib/api";
import type { Application } from "@/lib/types";
import { dateTime, experienceLabel, SOURCE_LABEL, timeAgo } from "@/lib/utils";

export type DrawerSection = "details" | "match" | "email" | "verification";

function Meta({ app }: { app: Application }) {
  const j = app.job;
  const where =
    [j.city ?? j.location_raw, j.work_mode].filter(Boolean).join(" · ") ||
    "Location not stated";
  return <p className="mt-0.5 text-sm text-muted">{where}</p>;
}

function CompanyMark({ name }: { name: string | null }) {
  // No logo is fetched from third parties; an initial keeps the card honest and private.
  return (
    <div
      className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-paper text-sm font-semibold text-muted ring-1 ring-inset ring-line"
      aria-hidden
    >
      {(name ?? "?").trim().charAt(0).toUpperCase()}
    </div>
  );
}

export function EmailCard({
  app,
  onOpen,
}: {
  app: Application;
  onOpen: (id: number, s: DrawerSection) => void;
}) {
  const j = app.job;
  const primary = app.recipients[0];
  return (
    <Card className="p-4">
      <div className="flex gap-3">
        <CompanyMark name={j.company_name} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <h3 className="truncate text-[15px] font-semibold">
                {j.job_title ?? "Role not identified"}
              </h3>
              <p className="truncate text-sm text-ink">
                {j.company_name ?? "Company not identified"}
              </p>
              <Meta app={app} />
            </div>
            <div className="flex items-center gap-3">
              <StatusBadge status={app.status} />
              <ScoreRing score={app.match_score} />
            </div>
          </div>

          <div className="mt-3 flex flex-wrap gap-1.5">
            <Badge tone={j.fresher_eligible ? "good" : "neutral"}>
              {experienceLabel(j)}
            </Badge>
            <FreshBadge f={j.freshness} />
            <Badge>{SOURCE_LABEL[j.source_name] ?? j.source_name}</Badge>
            {app.resume && <Badge tone="info">{app.resume.filename}</Badge>}
            {primary && <VerifyBadge status={primary.verification_status} />}
          </div>

          <div className="mt-4 grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end">
            <div>
              <VerificationLedger v={app.verification} compact />
              <p className="mt-1.5 text-xs text-faint">
                {app.recipients.length
                  ? `To ${app.recipients.map((r) => r.email).join(", ")}`
                  : "No recipient yet"}
                {app.sent_at ? ` · sent ${dateTime(app.sent_at)}` : ""}
              </p>
            </div>
            <p className="text-xs text-faint">
              Posted {timeAgo(j.published_at)}
            </p>
          </div>

          {app.review_reasons.length > 0 && app.status !== "SENT" && (
            <p className="mt-3 rounded-lg bg-amber-soft px-3 py-2 text-xs text-amber">
              {app.review_reasons[0]}
            </p>
          )}

          <div className="mt-3 flex flex-wrap gap-1.5 border-t border-line pt-3">
            <a
              href={j.original_post_url}
              target="_blank"
              rel="noopener noreferrer"
              className={linkButtonClass("ghost", "sm")}
            >
              View post <ExternalLink className="h-3 w-3" />
            </a>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onOpen(app.id, "details")}
            >
              Job details
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onOpen(app.id, "match")}
            >
              Resume
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onOpen(app.id, "email")}
            >
              Email
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onOpen(app.id, "verification")}
            >
              Verification
            </Button>
            {j.company_website && (
              <a
                href={j.company_website}
                target="_blank"
                rel="noopener noreferrer"
                className={linkButtonClass("ghost", "sm")}
              >
                <Globe className="h-3 w-3" /> Website
              </a>
            )}
          </div>
        </div>
      </div>
    </Card>
  );
}

export function LinkCard({
  app,
  onOpen,
  onChanged,
}: {
  app: Application;
  onOpen: (id: number, s: DrawerSection) => void;
  onChanged: () => void;
}) {
  const j = app.job;
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const set = async (status: string) => {
    setBusy(true);
    setErr(null);
    try {
      await api(`/applications/${app.id}`, {
        method: "PATCH",
        json: { status },
      });
      onChanged();
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };
  let host = "";
  try {
    host = j.application_url ? new URL(j.application_url).hostname : "";
  } catch {
    /* malformed */
  }
  return (
    <Card className="p-4">
      <div className="flex gap-3">
        <CompanyMark name={j.company_name} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <h3 className="truncate text-[15px] font-semibold">
                {j.job_title ?? "Role not identified"}
              </h3>
              <p className="truncate text-sm">
                {j.company_name ?? "Company not identified"}
              </p>
              <Meta app={app} />
            </div>
            <div className="flex items-center gap-3">
              <StatusBadge status={app.status} />
              <ScoreRing score={app.match_score} />
            </div>
          </div>
          <div className="mt-3 flex flex-wrap gap-1.5">
            <Badge tone={j.fresher_eligible ? "good" : "neutral"}>
              {experienceLabel(j)}
            </Badge>
            <FreshBadge f={j.freshness} />
            {app.resume && <Badge tone="info">{app.resume.filename}</Badge>}
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
            <span>
              Opens{" "}
              <span className="font-medium text-ink">
                {host || "an unverified destination"}
              </span>
            </span>
            <a
              href={j.original_post_url}
              target="_blank"
              rel="noopener noreferrer"
              className="underline-offset-2 hover:underline"
            >
              Original post ({SOURCE_LABEL[j.source_name] ?? j.source_name})
            </a>
            <span>Posted {timeAgo(j.published_at)}</span>
          </div>
          {app.review_reasons.length > 0 &&
            app.status === "REVIEW_REQUIRED" && (
              <p className="mt-3 rounded-lg bg-amber-soft px-3 py-2 text-xs text-amber">
                {app.review_reasons[0]}
              </p>
            )}
          <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-line pt-3">
            {j.application_url && app.status !== "REVIEW_REQUIRED" ? (
              <a
                href={j.application_url}
                target="_blank"
                rel="noopener noreferrer"
                className={linkButtonClass("primary", "sm")}
              >
                Open application <ExternalLink className="h-3 w-3" />
              </a>
            ) : j.application_url ? (
              <a
                href={j.application_url}
                target="_blank"
                rel="noopener noreferrer"
                className={linkButtonClass("secondary", "sm")}
              >
                Open anyway <ExternalLink className="h-3 w-3" />
              </a>
            ) : null}
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onOpen(app.id, "details")}
            >
              Job details
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onOpen(app.id, "match")}
            >
              Why this resume
            </Button>
            <span className="ml-auto flex gap-1.5">
              <Button
                size="sm"
                disabled={busy || app.status === "SAVED"}
                onClick={() => set("SAVED")}
              >
                Save for later
              </Button>
              <Button
                size="sm"
                disabled={busy || app.status === "NOT_INTERESTED"}
                onClick={() => set("NOT_INTERESTED")}
              >
                Not interested
              </Button>
              <Button
                size="sm"
                variant="primary"
                disabled={busy || app.status === "APPLIED"}
                onClick={() => set("APPLIED")}
              >
                Mark applied
              </Button>
            </span>
          </div>
          {err ? (
            <div className="mt-2">
              <ErrorNote error={err} />
            </div>
          ) : null}
        </div>
      </div>
    </Card>
  );
}

function Section({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="mb-7">
      <h3 className="mb-2 text-sm font-semibold">{title}</h3>
      {children}
    </section>
  );
}
const KV = ({ k, v }: { k: string; v: React.ReactNode }) => (
  <div className="flex justify-between gap-4 border-b border-line py-2 text-sm last:border-0">
    <dt className="text-muted">{k}</dt>
    <dd className="text-right">{v ?? "—"}</dd>
  </div>
);

export function ApplicationDrawer({
  id,
  section,
  onClose,
  onChanged,
}: {
  id: number | null;
  section: DrawerSection;
  onClose: () => void;
  onChanged: () => void;
}) {
  const {
    data: a,
    error,
    mutate: reload,
  } = useSWR<Application>(id ? `/applications/${id}` : null, fetcher);
  const [tab, setTab] = useState<DrawerSection>(section);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<unknown>(null);
  const [actionNote, setActionNote] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [lastId, setLastId] = useState<number | null>(null);
  if (id !== lastId) {
    setLastId(id);
    setTab(section);
    setNote(null);
  }

  const run = async (label: string, path: string) => {
    setBusy(label);
    setActionErr(null);
    setActionNote(null);
    try {
      const res = await api<{
        drafts?: number;
        verified?: number;
        reasons?: string[];
      }>(path, { method: "POST" });
      if (label === "prepare" && res && Array.isArray(res.reasons)) {
        setActionNote(
          res.reasons.length
            ? `Not ready yet: ${res.reasons.join("; ")}`
            : `Prepared ${res.drafts ?? 0} draft(s), ${res.verified ?? 0} verified.`,
        );
      }
      await reload();
      onChanged();
      mutate("/dashboard");
    } catch (e) {
      setActionErr(e);
    } finally {
      setBusy(null);
    }
  };

  const tabs: [DrawerSection, string][] = [
    ["details", "Job details"],
    ["match", "Resume match"],
    ["email", "Email"],
    ["verification", "Verification"],
  ];
  const j = a?.job;
  return (
    <Dialog open={id != null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent
        title={
          j
            ? `${j.job_title ?? "Role"} · ${j.company_name ?? "Company"}`
            : "Application"
        }
        description={
          a ? `Status: ${a.status.replace(/_/g, " ").toLowerCase()}` : undefined
        }
      >
        {error ? (
          <ErrorNote error={error} />
        ) : !a ? (
          <Skeleton className="h-40" />
        ) : (
          <>
            <div
              role="tablist"
              className="mb-5 flex gap-1 border-b border-line"
            >
              {tabs.map(([k, l]) => (
                <button
                  key={k}
                  role="tab"
                  aria-selected={tab === k}
                  onClick={() => setTab(k)}
                  className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium ${tab === k ? "border-pine text-pine" : "border-transparent text-muted hover:text-ink"}`}
                >
                  {l}
                </button>
              ))}
            </div>

            {tab === "details" && j && (
              <>
                <Section title="Role">
                  <dl>
                    <KV k="Experience" v={experienceLabel(j)} />
                    <KV k="Education" v={j.education_requirement} />
                    <KV k="Graduation year" v={j.graduation_year} />
                    <KV k="Employment" v={j.employment_type} />
                    <KV k="Salary / stipend" v={j.salary} />
                    <KV k="Work mode" v={j.work_mode} />
                    <KV k="Location" v={j.location_raw ?? j.city} />
                    <KV
                      k="Posted"
                      v={
                        j.published_at
                          ? `${dateTime(j.published_at)}${j.published_at_source === "snippet_relative" ? " (approximate)" : ""}`
                          : "Not available"
                      }
                    />
                    <KV k="Discovered" v={dateTime(j.discovered_at)} />
                    <KV
                      k="Credibility"
                      v={
                        j.credibility_score != null
                          ? `${Math.round(j.credibility_score * 100)}%`
                          : "—"
                      }
                    />
                    <KV
                      k="Extraction confidence"
                      v={
                        j.extraction_confidence != null
                          ? `${Math.round(j.extraction_confidence * 100)}%`
                          : "—"
                      }
                    />
                  </dl>
                </Section>
                {j.required_skills.length > 0 && (
                  <Section title="Skills mentioned">
                    <div className="flex flex-wrap gap-1.5">
                      {j.required_skills.map((s) => (
                        <Badge key={s}>{s}</Badge>
                      ))}
                    </div>
                  </Section>
                )}
                {j.review_reasons.length > 0 && (
                  <Section title="Flags">
                    <ul className="list-disc space-y-1 pl-5 text-sm text-muted">
                      {j.review_reasons.map((r) => (
                        <li key={r}>{r}</li>
                      ))}
                    </ul>
                  </Section>
                )}
                <Section title="Original post">
                  <p className="whitespace-pre-wrap rounded-lg bg-paper p-3 text-sm text-muted">
                    {j.raw_text ?? j.job_description}
                  </p>
                  <a
                    className="mt-2 inline-block text-sm text-pine underline-offset-2 hover:underline"
                    href={j.original_post_url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    Open original post
                  </a>
                </Section>
                {j.evidence && Object.keys(j.evidence).length > 0 && (
                  <Section title="Where each detail came from">
                    <dl>
                      {Object.entries(j.evidence).map(([k, e]) => (
                        <KV
                          key={k}
                          k={k.replace(/_/g, " ")}
                          v={
                            <span className="text-xs text-muted">
                              “{e.snippet}”
                            </span>
                          }
                        />
                      ))}
                    </dl>
                  </Section>
                )}
              </>
            )}

            {tab === "match" &&
              (a.match ? (
                <>
                  <div className="mb-5 flex items-center gap-4">
                    <ScoreRing score={a.match.score} size={64} />
                    <div>
                      <p className="text-sm font-medium">
                        {a.resume?.filename}
                      </p>
                      <p className="text-sm text-muted">
                        {a.match.explanation}
                      </p>
                    </div>
                  </div>
                  <Section title="Score breakdown">
                    <dl>
                      {Object.entries(a.match.breakdown).map(([k, v]) => (
                        <KV key={k} k={k} v={`${v}`} />
                      ))}
                    </dl>
                  </Section>
                  <Section title="Skills you have">
                    <div className="flex flex-wrap gap-1.5">
                      {a.match.matching_skills.length ? (
                        a.match.matching_skills.map((s) => (
                          <Badge key={s} tone="good">
                            {s}
                          </Badge>
                        ))
                      ) : (
                        <span className="text-sm text-muted">None matched</span>
                      )}
                    </div>
                  </Section>
                  <Section title="Skills the post asks for that your resume lacks">
                    <div className="flex flex-wrap gap-1.5">
                      {a.match.missing_skills.length ? (
                        a.match.missing_skills.map((s) => (
                          <Badge key={s} tone="warn">
                            {s}
                          </Badge>
                        ))
                      ) : (
                        <span className="text-sm text-muted">None</span>
                      )}
                    </div>
                  </Section>
                  {a.match.relevant_projects.length > 0 && (
                    <Section title="Relevant projects">
                      <ul className="space-y-1 text-sm">
                        {a.match.relevant_projects.map((p) => (
                          <li key={p.name}>{p.name}</li>
                        ))}
                      </ul>
                    </Section>
                  )}
                  <Button
                    size="sm"
                    disabled={busy === "rematch"}
                    onClick={() =>
                      run("rematch", `/applications/${a.id}/rematch`)
                    }
                  >
                    Re-run matching
                  </Button>
                </>
              ) : (
                <p className="text-sm text-muted">
                  No resume genuinely supports this job. Add or enable a resume
                  in Resume Library, then re-run matching.
                </p>
              ))}

            {tab === "email" &&
              (a.method !== "EMAIL" ? (
                <p className="text-sm text-muted">
                  This job is applied to through a link, so no email is
                  generated.
                </p>
              ) : a.emails?.length ? (
                a.emails.map((e) => (
                  <div
                    key={e.id}
                    className="mb-6 rounded-card border border-line"
                  >
                    <div className="flex items-center justify-between border-b border-line px-4 py-2.5 text-sm">
                      <span>
                        To <strong>{e.recipient_email}</strong>
                      </span>
                      <StatusBadge
                        status={
                          e.status === "VERIFIED"
                            ? "READY_TO_SEND"
                            : e.status === "BLOCKED"
                              ? "VERIFICATION_FAILED"
                              : e.status
                        }
                      />
                    </div>
                    <div className="space-y-3 px-4 py-3">
                      <p className="text-sm">
                        <span className="text-muted">Subject: </span>
                        {e.subject}
                      </p>
                      <Textarea
                        readOnly
                        value={e.body}
                        className="min-h-[260px] bg-paper text-[13px] leading-relaxed"
                        aria-label="Email body"
                      />
                      <p className="text-xs text-muted">
                        Attachment: {e.attachment ?? "none"} · written by{" "}
                        {e.generator === "llm"
                          ? "the language model"
                          : "a fixed template"}
                      </p>
                      {e.attempts.length > 0 && (
                        <ul className="text-xs text-muted">
                          {e.attempts.map((t, i) => (
                            <li key={i}>
                              {dateTime(t.at)} · {t.outcome}
                              {t.error ? ` · ${t.error}` : ""}
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  </div>
                ))
              ) : (
                <p className="text-sm text-muted">
                  No email has been generated yet. Prepare it to find
                  recipients, write the email and run verification.
                </p>
              ))}

            {tab === "verification" &&
              (a.method !== "EMAIL" ? (
                <p className="text-sm text-muted">
                  Link applications are not emailed, so there is nothing to
                  verify.
                </p>
              ) : a.emails?.length ? (
                a.emails.map((e) => (
                  <div key={e.id} className="mb-6">
                    <p className="mb-2 text-sm font-medium">
                      {e.recipient_email}
                    </p>
                    {e.verification ? (
                      <>
                        <VerificationLedger v={e.verification} />
                        <p className="mt-3 text-sm">
                          <Badge
                            tone={
                              e.verification.verification_status === "PASSED"
                                ? "good"
                                : "bad"
                            }
                          >
                            {e.verification.verification_status === "PASSED"
                              ? "Passed"
                              : "Failed"}
                          </Badge>
                          <span className="ml-2 text-muted">
                            Recommendation:{" "}
                            {e.verification.approval_recommendation.toLowerCase()}{" "}
                            · confidence{" "}
                            {Math.round(e.verification.confidence_score * 100)}%
                          </span>
                        </p>
                        {e.verification.errors.length > 0 && (
                          <Section title="Errors">
                            <ul className="list-disc space-y-1 pl-5 text-sm text-rose">
                              {e.verification.errors.map((x) => (
                                <li key={x}>{x.replace(/^CRITICAL: /, "")}</li>
                              ))}
                            </ul>
                          </Section>
                        )}
                        {e.verification.warnings.length > 0 && (
                          <Section title="Warnings">
                            <ul className="list-disc space-y-1 pl-5 text-sm text-amber">
                              {e.verification.warnings.map((x) => (
                                <li key={x}>{x}</li>
                              ))}
                            </ul>
                          </Section>
                        )}
                        <p className="text-xs text-faint">
                          Checked {dateTime(e.verification.created_at)}
                        </p>
                      </>
                    ) : (
                      <p className="text-sm text-muted">Not verified yet.</p>
                    )}
                  </div>
                ))
              ) : (
                <p className="text-sm text-muted">
                  Nothing to verify until an email is prepared.
                </p>
              ))}

            <div className="mt-8 border-t border-line pt-4">
              <ErrorNote error={actionErr} />
              {actionNote && (
                <p
                  role="status"
                  className="mt-2 rounded-md border border-line px-3 py-2 text-sm text-amber"
                >
                  {actionNote}
                </p>
              )}
              {a.method === "EMAIL" &&
                a.status !== "SENT" &&
                a.status !== "REPLIED" && (
                  <div className="mt-2 flex flex-wrap gap-2">
                    <Button
                      disabled={!!busy}
                      onClick={() =>
                        run("prepare", `/applications/${a.id}/prepare`)
                      }
                    >
                      {busy === "prepare" ? "Preparing…" : "Prepare email"}
                    </Button>
                    <Button
                      disabled={!!busy || !a.emails?.length}
                      onClick={() =>
                        run("verify", `/applications/${a.id}/verify-email`)
                      }
                    >
                      {busy === "verify" ? "Verifying…" : "Re-verify"}
                    </Button>
                    <Button
                      variant="primary"
                      disabled={
                        !!busy ||
                        !a.emails?.some((e) => e.status === "VERIFIED")
                      }
                      onClick={() => {
                        if (
                          confirm(
                            "Send this application now? It still has to pass every send check.",
                          )
                        )
                          run("send", `/applications/${a.id}/send`);
                      }}
                    >
                      {busy === "send" ? "Sending…" : "Send now"}
                    </Button>
                  </div>
                )}
              <div className="mt-4">
                <label htmlFor="notes" className="text-sm font-medium">
                  Notes
                </label>
                <Textarea
                  id="notes"
                  className="mt-1"
                  defaultValue={a.notes ?? ""}
                  onChange={(e) => setNote(e.target.value)}
                />
                <Button
                  size="sm"
                  className="mt-2"
                  disabled={note == null}
                  onClick={async () => {
                    await api(`/applications/${a.id}`, {
                      method: "PATCH",
                      json: { notes: note },
                    });
                    setNote(null);
                    reload();
                  }}
                >
                  Save notes
                </Button>
              </div>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
