"use client";
import { ApplicationList } from "@/components/application-list";
import { PageHeader } from "@/components/ui/primitives";

export default function History() {
  return (
    <>
      <PageHeader title="Application history" description="Everything that has been sent, applied to, answered or closed." />
      <ApplicationList history statuses={["SENT", "REPLIED", "APPLIED", "SEND_FAILED", "CLOSED", "NOT_INTERESTED"]}
        empty={{ title: "Nothing sent yet", body: "Applications appear here once an email is sent or you mark a link application as applied." }} />
    </>
  );
}
