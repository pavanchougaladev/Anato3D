import type { ReactNode } from "react";

/** Status badge: text + color, never color alone (accessibility, brief s8). */
export function Badge({
  status,
  children,
}: {
  status: string;
  children?: ReactNode;
}) {
  const cls = ["badge", status].join(" ");
  const icon =
    status === "pass" || status === "succeeded" || status === "accepted"
      ? "✓"
      : status === "blocked" || status === "failed" || status === "cancelled"
        ? "✕"
        : status === "warning" || status === "needs_review"
          ? "⚠"
          : status === "running"
            ? "◌"
            : "•";
  return (
    <span className={cls}>
      <span aria-hidden="true">{icon}</span>
      {children ?? status.replace("_", " ")}
    </span>
  );
}

export function fmtNum(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined) return "—";
  if (!Number.isFinite(value)) return "—";
  return value.toFixed(digits);
}

export function fmtBytes(bytes: number | null | undefined): string {
  if (!bytes && bytes !== 0) return "—";
  const units = ["B", "KiB", "MiB", "GiB"];
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}
