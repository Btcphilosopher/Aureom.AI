import { AppShell } from "@/components/shell/AppShell";

// Every workspace is per-user and per-request; nothing is statically prerendered.
export const dynamic = "force-dynamic";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return <AppShell>{children}</AppShell>;
}
