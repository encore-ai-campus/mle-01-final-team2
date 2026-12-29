"use client";
import AlertHistory from "@/components/AlertHistory";
import AlertSettings from "@/components/AlertSettings";

export default function MyAlertsPage() {
  return (
    <>
      <h2>메일 알림</h2>
      <AlertSettings />
      <AlertHistory />
    </>
  );
}
