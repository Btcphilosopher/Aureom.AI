import clsx from "clsx";

/** Text wordmark only — no logo artwork. Configurable via NEXT_PUBLIC_BRAND_NAME. */
export const BRAND = process.env.NEXT_PUBLIC_BRAND_NAME ?? "Barclays Nexus";

export function Wordmark({ size = "md" }: { size?: "md" | "lg" }) {
  const words = BRAND.split(" ");
  return (
    <span className={clsx("select-none font-semibold uppercase tracking-[0.2em] text-white", size === "lg" ? "text-[17px]" : "text-[13px]")}>
      {words.map((w, i) => (
        <span key={i} className={i === words.length - 1 && words.length > 1 ? "text-brand" : undefined}>
          {w}
          {i < words.length - 1 ? " " : ""}
        </span>
      ))}
    </span>
  );
}
