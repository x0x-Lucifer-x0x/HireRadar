export type Paged<T> = {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
};

export type Job = {
  id: number;
  company_name: string | null;
  job_title: string | null;
  job_category: string | null;
  city: string | null;
  location_raw: string | null;
  work_mode: string | null;
  experience_requirement: string | null;
  fresher_eligible: boolean | null;
  education_requirement: string | null;
  graduation_year: string | null;
  salary: string | null;
  employment_type: string | null;
  application_method: "EMAIL" | "LINK" | "UNKNOWN";
  application_email: string | null;
  application_url: string | null;
  supplementary_email: string | null;
  supplementary_url: string | null;
  original_post_url: string;
  source_name: string;
  post_author: string | null;
  official_company_domain: string | null;
  published_at: string | null;
  published_at_source: string | null;
  discovered_at: string;
  freshness: "24h" | "48h" | "7d" | "older" | "unknown";
  credibility_score: number | null;
  extraction_confidence: number | null;
  is_relevant: boolean;
  post_kind: string;
  needs_manual_content: boolean;
  review_reasons: string[];
  required_skills: string[];
  repost_of_id: number | null;
  company_website: string | null;
  job_description?: string;
  evidence?: Record<string, { url: string; snippet: string }>;
  history?: { step: string; at: string }[];
  raw_text?: string;
};

export type Recipient = {
  email: string;
  name: string | null;
  designation: string | null;
  verification_status: string | null;
  email_status: string;
};

export type Verification = {
  verification_status: string;
  job_details_valid: boolean;
  candidate_details_valid: boolean;
  email_content_valid: boolean;
  recipient_valid: boolean;
  attachment_valid: boolean;
  errors: string[];
  warnings: string[];
  confidence_score: number;
  approval_recommendation: string;
  llm_review: unknown;
  created_at: string;
  findings?: Finding[];
  hard?: Finding[];
  soft?: Finding[];
  notes?: Finding[];
  can_approve_anyway?: boolean;
};

export type Finding = {
  code: string;
  level: "HARD" | "SOFT" | "WARN";
  title: string;
  what: string;
  fix: string;
};
export type CheckLinks = {
  post: string | null;
  company: string | null;
  search: string | null;
};

export type AppEmail = {
  id: number;
  recipient_email: string;
  recipient_name: string | null;
  subject: string;
  body: string;
  status: string;
  generator: string;
  sent_at: string | null;
  attachment: string | null;
  verification: Verification | null;
  manually_approved?: boolean;
  approved_at?: string | null;
  attempts: {
    outcome: string;
    error: string | null;
    at: string;
    explained?: { title: string; fix: string } | null;
  }[];
};

export type MatchDetail = {
  score: number;
  breakdown: Record<string, number>;
  matching_skills: string[];
  missing_skills: string[];
  relevant_projects: { name: string; overlap: number; skills: string[] }[];
  relevant_experience: { name: string }[];
  eligibility_status: string;
  explanation: string;
};

export type Application = {
  id: number;
  method: "EMAIL" | "LINK" | "UNKNOWN";
  status: string;
  review_reasons: string[];
  notes: string | null;
  applied_at: string | null;
  sent_at: string | null;
  created_at: string;
  updated_at: string;
  found_at: string;
  job: Job;
  resume: { id: number; filename: string } | null;
  match_score: number | null;
  eligibility_status: string | null;
  recipients: Recipient[];
  email_status: string | null;
  verification: Verification | null;
  match?: MatchDetail | null;
  emails?: AppEmail[];
  check_links?: CheckLinks;
  events?: { type: string; detail: unknown; at: string }[];
};

export type TabCounts = {
  active: number;
  applied: number;
  needs_review: number;
  found_today: number;
};
export type AppCounts = TabCounts & { email: TabCounts; link: TabCounts };

export type Resume = {
  id: number;
  filename: string;
  file_type: string;
  size_bytes: number;
  enabled_for_automation: boolean;
  tags: string[];
  auto_tags: string[];
  manual_tags: string[] | null;
  index_status: string;
  last_error: string | null;
  processed_at: string | null;
  name: string | null;
  email: string | null;
  education: string[];
  graduation_year: number | null;
  core_skills: string[];
  projects: string[];
  embedding_sections: string[];
  suitability: Record<string, number>;
  raw_text?: string;
  internships?: { name: string; text: string }[];
  certifications?: string[];
  achievements?: string[];
};

export type Dashboard = {
  kpis: Record<string, number>;
  needs_attention: Application[];
  recent_sent: Application[];
  recent_replies: {
    id: number;
    from: string | null;
    subject: string | null;
    classification: string;
    snippet: string | null;
    received_at: string | null;
  }[];
  system: {
    auto_send_enabled: boolean;
    send_halted: boolean;
    send_halt_reason: string | null;
    scheduler_paused: boolean;
    gmail_connected: boolean;
    indexed_resumes: number;
  };
};

export type Provider = {
  name: string;
  configured: boolean;
  missing: string[];
  purpose?: string;
};
export type SettingsPayload = {
  settings: Record<string, any>;
  providers: Provider[];
  provider_usage: Record<
    string,
    {
      requests_used: number;
      cost_estimate_usd: number;
      monthly_quota: number | null;
      enabled: boolean;
    }
  >;
  sources: {
    id: number;
    adapter: string;
    label: string;
    url: string;
    enabled: boolean;
  }[];
  gmail: { connected: boolean; address: string | null };
  encryption_configured: boolean;
  candidate_profile: Record<string, any>;
};
