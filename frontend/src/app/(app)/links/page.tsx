"use client";
import { ApplicationList } from "@/components/application-list";
import { PageHeader } from "@/components/ui/primitives";

export default function ApplyThroughLink() {
  return (
    <>
      <PageHeader title="Apply through link"
        description="Jobs that use an application form or portal. You complete these yourself; nothing here is submitted for you." />
      <ApplicationList method="LINK" statuses={["NEW", "MATCHED", "REVIEW_REQUIRED", "SAVED", "APPLIED", "NOT_INTERESTED"]}
        empty={{ title: "No link applications yet", body: "When a hiring post points to a form or careers portal, it shows up here with the matched resume and the original post." }} />
    </>
  );
}
