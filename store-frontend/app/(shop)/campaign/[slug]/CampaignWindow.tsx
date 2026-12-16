"use client";

import { useEffect, useState, type ReactNode } from "react";

import { toFaDigits } from "@/lib/format";

export function CampaignWindow({ endAt, children }: { endAt: string; children: ReactNode }) {
  const [now, setNow] = useState<number>();
  const end = Date.parse(endAt);
  useEffect(() => {
    const update = () => setNow(Date.now());
    const timer = window.setInterval(update, 1000);
    return () => window.clearInterval(timer);
  }, []);

  const seconds = now === undefined ? undefined : Math.max(0, Math.ceil((end - now) / 1000));
  if (seconds === 0) return <p role="status">این کمپین به پایان رسیده است.</p>;

  const time = seconds === undefined ? null : [
    Math.floor(seconds / 86400),
    Math.floor(seconds / 3600) % 24,
    Math.floor(seconds / 60) % 60,
    seconds % 60,
  ];
  return (
    <>
      {time && (
        <p className="mb-4 text-sm">
          زمان باقی‌مانده: {toFaDigits(time[0])} روز{" "}
          <span dir="ltr" className="tabular-nums">
            {toFaDigits(time.slice(1).map((part) => String(part).padStart(2, "0")).join(":"))}
          </span>
        </p>
      )}
      {children}
    </>
  );
}
