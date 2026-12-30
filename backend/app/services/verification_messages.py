"""One place that decides, for every verification finding:
  - its level: HARD (can never be overridden), SOFT (a person can "Approve anyway"), WARN (just a note)
  - what to tell the person, in plain language: what happened and what to do next.

Rule of thumb for the level:
  HARD  = anything about safety or truth: wrong/unverified recipient, suppression, missing or changed resume file,
          claims the resume does not support, template leftovers, instruction-like text.
  SOFT  = something we simply could not find or confirm, or a wording problem a person can judge by reading the email.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Msg:
    level: str          # HARD | SOFT | WARN
    legacy: str         # fixed start of the older technical message (used to classify reports saved before this change)
    title: str
    what: str
    fix: str


M = {
    # ---- job
    "NOT_EMAIL_JOB": Msg("HARD", "CRITICAL: job does not accept email", "This job isn't an email application",
                         "The post doesn't ask for applications by email.", "Use the job's own apply link instead."),
    "COMPANY_MISSING": Msg("SOFT", "CRITICAL: company name missing", "Company name not found",
                           "We couldn't work out which company posted this job.",
                           "Open the post and find the company name. If it looks genuine, approve anyway."),
    "COMPANY_NOT_IN_EMAIL": Msg("SOFT", "Company name not present", "Email doesn't mention the company",
                                "The email never names {company}.", "Read the email. If it still reads well, approve anyway."),
    "TITLE_MISSING": Msg("SOFT", "CRITICAL: job title missing", "Job title not found",
                         "We couldn't find the role title in the post.", "Open the post to check the role, then approve anyway if it fits you."),
    "TITLE_NOT_IN_EMAIL": Msg("SOFT", "Job title not present", "Email doesn't mention the role",
                              "The email never names the role \"{title}\".", "Read the email. If it still reads well, approve anyway."),
    "LOCATION_NOT_IN_EMAIL": Msg("WARN", "Job location is not mentioned", "Location isn't mentioned",
                                 "The post is based in {city}, but the email doesn't say so.", "Optional: mention it."),
    "JOB_INACTIVE": Msg("HARD", "CRITICAL: job is no longer", "This job looks closed",
                        "The post is no longer marked as active.", "Check the post. If it is still open, mark it active again."),
    "NOT_ANNOUNCEMENT": Msg("HARD", "CRITICAL: record is not a hiring", "This isn't a hiring post",
                            "The saved item doesn't look like a real hiring announcement.", "Skip it."),
    "POST_URL_MISSING": Msg("SOFT", "Original post URL missing", "Link to the original post is missing",
                            "We can't point back to where this job was found.", "Find the post yourself, then approve anyway if it is real."),
    # ---- candidate
    "CANDIDATE_NAME_UNKNOWN": Msg("HARD", "CRITICAL: candidate name unknown", "Your name isn't set",
                                  "We don't know what name to sign the email with.", "Add your full name in Settings, then prepare again."),
    "NAME_NOT_IN_BODY": Msg("SOFT", "Candidate name not found", "Email isn't signed with your name",
                            "Your name doesn't appear in the email body.", "Read the email's sign-off. If it's fine, approve anyway."),
    "NAME_MISMATCH": Msg("WARN", "Profile name", "Name differs from the resume",
                         "Your profile says \"{profile}\" but the resume says \"{resume}\".", "Make them match when you can."),
    "UNSUPPORTED_SKILLS": Msg("HARD", "CRITICAL: email claims skills", "Email claims skills your resume doesn't show",
                              "These skills aren't on your resume: {skills}.", "Prepare the email again, or add the skill to your resume if it's true."),
    "YEAR_NOT_ON_RESUME": Msg("HARD", "CRITICAL: year", "A year in the email isn't on your resume",
                              "The email mentions {year}, which isn't on your resume.", "Prepare the email again."),
    "GRAD_YEAR_CONTRADICTS": Msg("HARD", "CRITICAL: graduation year", "Graduation year doesn't match",
                                 "The email says you graduate in {year}, but your profile says {profile_year}.", "Fix your profile or prepare again."),
    "PROJECTS_NOT_ON_RESUME": Msg("HARD", "CRITICAL: email lists projects", "Email lists projects that aren't on your resume",
                                  "None of the projects named in the email are on the resume.", "Prepare the email again."),
    "UNSUPPORTED_METRIC": Msg("HARD", "CRITICAL: unsupported metric", "A number in the email isn't on your resume",
                              "The email says \"{token}\", which your resume doesn't show.", "Prepare the email again."),
    "OVERCLAIM": Msg("HARD", "CRITICAL: email makes seniority", "Email overstates your experience",
                     "The email makes seniority claims your resume doesn't support.", "Prepare the email again."),
    "EXPERIENCE_CLAIM": Msg("HARD", "CRITICAL: email states years of experience", "Email claims years of experience",
                            "The email states years of experience, but your resume shows none.", "Prepare the email again."),
    # ---- content
    "PLACEHOLDER": Msg("HARD", "CRITICAL: email contains a placeholder", "Email has unfinished text",
                       "A template placeholder (like [Name]) was left in the email.", "Prepare the email again."),
    "SUBJECT_BAD": Msg("SOFT", "Subject is empty", "Subject line needs a look",
                       "The subject is empty or very long.", "Check the subject, then approve anyway if it's fine."),
    "BODY_SHORT": Msg("SOFT", "Email body is too short", "Email is very short",
                      "The email has fewer than 50 words.", "Read it. If it says enough, approve anyway."),
    "BODY_LONG": Msg("WARN", "Email body is long", "Email is long", "It's over 300 words.", "Shorter emails get read more."),
    "NO_SALUTATION": Msg("SOFT", "Missing salutation", "No greeting",
                         "The email doesn't start with Dear / Hello / Hi.", "Read the opening. If it's fine, approve anyway."),
    "SALUTATION_WRONG_COMPANY": Msg("SOFT", "Generic salutation names the wrong company", "Greeting names a different company",
                                    "The greeting doesn't match {company}.", "Read the greeting before approving."),
    "SALUTATION_RECIPIENT_MISMATCH": Msg("SOFT", "Salutation does not match", "Greeting doesn't match the recipient",
                                         "The email is addressed to someone other than the person it's going to.", "Read the greeting before approving."),
    "SALUTATION_UNKNOWN_PERSON": Msg("SOFT", "Salutation names a person", "Greeting uses a name we don't have",
                                     "The email names a person, but we don't know the recipient's name.", "Read the greeting before approving."),
    "BUZZWORDS": Msg("WARN", "Contains buzzwords", "Buzzwords", "The email uses a few buzzwords.", "Optional: simplify."),
    "NO_RESUME_MENTION": Msg("WARN", "Email does not mention the attached", "Attachment not mentioned",
                             "The email doesn't say the resume is attached.", "Optional: add a line."),
    "REPEATED_WORD": Msg("SOFT", "Repeated word", "Possible typo", "A word is repeated back to back.", "Read the email. If it's fine, approve anyway."),
    "SPACING": Msg("WARN", "Spacing before punctuation", "Spacing", "There's a space before some punctuation.", "Cosmetic."),
    "ALLCAPS": Msg("WARN", "Contains long all-caps", "Shouting", "Part of the email is in all capitals.", "Cosmetic."),
    "INJECTION_TEXT": Msg("HARD", "CRITICAL: email contains instruction-like", "Email contains instruction-like text",
                          "Text that looks like an instruction to an AI ended up in the email.", "Don't send. Prepare again."),
    # ---- recipient
    "NO_CONTACT": Msg("HARD", "CRITICAL: recipient has no contact", "No recipient saved", "This email has no recipient record.", "Prepare again to find a recipient."),
    "RECIPIENT_MISMATCH": Msg("HARD", "CRITICAL: recipient address differs", "Recipient address changed",
                              "The address on the email differs from the verified contact.", "Prepare again."),
    "RECIPIENT_NOT_VERIFIED": Msg("HARD", "CRITICAL: recipient status", "Recipient address isn't verified enough",
                                  "We couldn't confirm this address is real and belongs to the company ({status}).",
                                  "Find a verified address, or lower the requirement in Settings if you accept the risk."),
    "SUPPRESSED": Msg("HARD", "CRITICAL: recipient is on the suppression", "You've blocked this address",
                      "This address is on your do-not-email list.", "Nothing to do. It won't be sent."),
    "NO_COMPANY_ASSOCIATION": Msg("HARD", "CRITICAL: recipient has no proven company", "Can't prove the address belongs to the company",
                                  "We found no evidence that this address works at the company.", "Find the company's own contact address."),
    "NO_SOURCE_EVIDENCE": Msg("HARD", "CRITICAL: recipient has no public source", "No public source for this address",
                              "We don't know where this address was published.", "Find an address published by the company."),
    "SECONDARY_NO_DESIGNATION": Msg("SOFT", "Secondary recipient has no relevant", "Second recipient's role is unknown",
                                    "This extra recipient has no job title we can check.", "Look them up. If they're a recruiter or HR contact, approve anyway."),
    # ---- attachment / resume
    "NO_RESUME": Msg("HARD", "CRITICAL: no resume selected", "No resume chosen", "No resume is attached to this application.", "Upload a resume, then prepare again."),
    "RESUME_DIFFERS": Msg("HARD", "CRITICAL: attachment resume differs", "Attached resume isn't the chosen one",
                          "The file on the email isn't the resume picked for this job.", "Prepare again."),
    "RESUME_EXCLUDED": Msg("HARD", "CRITICAL: selected resume is excluded", "Resume is switched off for automation",
                           "This resume is excluded from automatic use.", "Turn it on in Resume Library, or pick another."),
    "ATTACH_MISSING": Msg("HARD", "CRITICAL: attachment file does not exist", "Resume file is missing",
                          "The resume file can't be found on the server.", "Upload it again in Resume Library."),
    "ATTACH_PATH": Msg("HARD", "CRITICAL: attachment path", "Attached file isn't the chosen resume", "The attachment points to a different file.", "Prepare again."),
    "ATTACH_UNREADABLE": Msg("HARD", "CRITICAL: attachment is not readable", "Resume file can't be read", "The file exists but can't be opened.", "Upload it again."),
    "ATTACH_EMPTY": Msg("HARD", "CRITICAL: attachment is empty", "Resume file is empty", "The file has no content.", "Upload it again."),
    "ATTACH_NOT_PDF": Msg("HARD", "CRITICAL: attachment is not a valid PDF", "Resume isn't a valid PDF", "The file doesn't look like a real PDF.", "Export it as a PDF and upload again."),
    "ATTACH_CORRUPT": Msg("HARD", "CRITICAL: PDF attachment is corrupted", "Resume PDF is damaged", "The PDF can't be opened.", "Export it again and upload."),
    "ATTACH_CHANGED": Msg("HARD", "CRITICAL: resume file changed after", "Resume changed after the email was written",
                          "The file is different from the one the email was written for.", "Prepare again."),
    "RESUME_CHANGED": Msg("HARD", "CRITICAL: resume file changed since", "Resume changed since it was read",
                          "The file changed after we read it.", "Re-process it in Resume Library."),
    "RESUME_OTHER_PERSON": Msg("HARD", "CRITICAL: resume belongs", "Resume has a different name",
                               "The name on this resume doesn't match your profile.", "Use your own resume."),
    # ---- independent AI review (can only add problems)
    "LLM_UNSUPPORTED": Msg("SOFT", "CRITICAL: LLM review - Unsupported", "The AI reviewer found a claim it can't confirm",
                           "{item}", "Check this against your resume. If it's true, approve anyway."),
    "LLM_WRONG": Msg("SOFT", "CRITICAL: LLM review - Wrong", "The AI reviewer found a detail that may be wrong",
                     "{item}", "Check it against the job post. If it's fine, approve anyway."),
    "LLM_MISLEADING": Msg("SOFT", "CRITICAL: LLM review - Misleading", "The AI reviewer found a misleading statement",
                          "{item}", "Read the sentence. If it's fine, approve anyway."),
    "LLM_LANGUAGE": Msg("WARN", "LLM review - Language", "Wording note", "{item}", "Optional."),
    "LLM_TONE": Msg("WARN", "LLM review - Tone", "Tone note", "{item}", "Optional."),
    "LLM_SKIPPED": Msg("WARN", "Independent LLM review skipped", "AI review didn't run", "No AI key is set, so only the built-in checks ran.", "Optional: add a key."),
    "LLM_FAILED": Msg("WARN", "Independent LLM review failed", "AI review didn't run", "The AI reviewer was unavailable, so only the built-in checks ran.", "Optional: re-verify later."),
}


class _Safe(dict):
    def __missing__(self, k):
        return "?"


def finding(code: str, **params) -> dict:
    m = M[code]
    return {"code": code, "level": m.level, "title": m.title, "what": m.what.format_map(_Safe(params)), "fix": m.fix}


def summarize(findings: list[dict] | None) -> dict:
    """Split findings for the UI and decide whether 'Approve anyway' is allowed (only when nothing HARD is present)."""
    f = findings or []
    hard = [x for x in f if x["level"] == "HARD"]
    soft = [x for x in f if x["level"] == "SOFT"]
    return {"hard": hard, "soft": soft, "notes": [x for x in f if x["level"] == "WARN"],
            "can_approve_anyway": bool(soft) and not hard}


def classify_legacy(text: str) -> tuple[str, str]:
    """For reports saved before findings existed: best-effort (code, level), else ('UNKNOWN', 'UNKNOWN')."""
    for code, m in M.items():
        if text.startswith(m.legacy):
            return code, m.level
    return "UNKNOWN", "UNKNOWN"


# ---------------------------------------------------------------- send-time messages
_SEND = [
    ("Sending is halted", "Sending is paused", "Something went wrong earlier, so sending stopped to protect you. Open Settings, fix the problem named there, then resume sending."),
    ("Gmail is not connected", "Gmail isn't connected", "Connect your Gmail account in Settings."),
    ("AUTO_SEND_ENABLED is off", "Auto-send is off", "Use Send now on the application, or turn auto-send on in Settings."),
    ("already SENT", "Already sent", "This email has already gone out."),
    ("already SENDING", "Being sent right now", "Wait a moment and refresh."),
    ("Email status is", "This email isn't ready", "Open the Verification tab, fix what's listed, then press Re-verify."),
    ("suppression list", "Address is on your do-not-email list", "Nothing to do. It won't be sent."),
    ("already sent", "Already emailed this person for this job", "No need to send again."),
    ("Per-job recipient limit", "Already emailed the maximum people for this job", "Raise the limit in Settings if you want more."),
    ("Daily limit", "Today's sending limit is reached", "It will be available tomorrow, or raise the limit in Settings."),
    ("cooldown", "You emailed this company recently", "Wait until the cooldown ends so you don't look like spam."),
    ("older than 24 hours", "The checks are out of date", "Press Re-verify, then send."),
    ("No passing independent verification", "The email hasn't passed the checks", "Open the Verification tab to see what to fix or approve."),
    ("Another worker", "Another process is already sending this", "Refresh in a moment."),
    ("Gmail auth failed", "Google rejected the sign-in", "Reconnect Gmail in Settings, then try again."),
    ("Gmail rate limit", "Gmail says you're sending too fast", "Wait a while, then resume."),
    ("Gmail send error", "Gmail couldn't send this email", "Check the details below. If it says an API isn't enabled, enable it in Google Cloud."),
    ("Unexpected send error", "Something unexpected went wrong", "Nothing was marked as sent. Check Settings, then try again."),
    ("approved anyway", "The approval no longer covers this email", "New problems appeared since you approved. Open Verification and review them."),
]


def explain_send_reason(text: str) -> dict:
    for needle, title, fix in _SEND:
        if needle.lower() in text.lower():
            return {"title": title, "fix": fix, "detail": re.sub(r"\s+", " ", text)[:300]}
    return {"title": "Couldn't send", "fix": "Check the Verification tab, then try again.", "detail": text[:300]}
