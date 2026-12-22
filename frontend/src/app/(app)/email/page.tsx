"use client";
import { ApplicationList } from "@/components/application-list";
import { PageHeader } from "@/components/ui/primitives";

export default function EmailApplications() {
  return (
    <>
      <PageHeader title="Email applications"
        description="Jobs that ask you to apply by email. Each email is written for one recipient and checked independently before it can be sent." />
      <ApplicationList method="EMAIL"
        statuses={["NEW", "MATCHED", "CONTACT_DISCOVERED", "READY_TO_SEND", "VERIFICATION_FAILED", "REVIEW_REQUIRED", "SENT", "SEND_FAILED", "REPLIED", "CLOSED"]}
        empty={{ title: "No email applications yet", body: "Run discovery from Discovery History, or paste a hiring post link in Settings → Import a post. Jobs that accept email will appear here." }} />
    </>
  );
}
