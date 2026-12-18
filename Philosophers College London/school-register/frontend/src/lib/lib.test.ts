import { describe, expect, it } from "vitest";
import { qs } from "../api/client";
import { NAV, navAllowed } from "../components/Layout";
import { visibleTab } from "../components/ui";
import { cls, fmtDate, fmtPct, humanise } from "./format";

describe("formatting", () => {
  it("formats ISO dates in British style and leaves blanks as a dash", () => {
    expect(fmtDate("2019-03-14")).toBe("14 Mar 2019");
    expect(fmtDate(null)).toBe("—");
    expect(fmtDate("not a date")).toBe("not a date");
  });

  it("humanises enum codes", () => {
    expect(humanise("COMPLETED_SIXTH_FORM")).toBe("Completed sixth form");
    expect(humanise(undefined)).toBe("—");
  });

  it("formats percentages and joins class names", () => {
    expect(fmtPct(93.94)).toBe("93.9%");
    expect(fmtPct(null)).toBe("—");
    expect(cls("a", false, null, "b")).toBe("a b");
  });
});

describe("query strings", () => {
  it("drops empty values and encodes the rest", () => {
    expect(qs({ q: "Okafor & Co", page: 2, inst: "", year: undefined, former: false })).toBe("?q=Okafor+%26+Co&page=2&former=false");
    expect(qs({})).toBe("");
  });
});

describe("permission gating", () => {
  const only = (...perms: string[]) => (p: string) => perms.includes(p);

  it("shows only the sections a role covers", () => {
    const teacher = NAV.filter((n) => navAllowed(n, only("stats.read", "register.read", "student.read", "attendance.read", "academic.read"))).map((n) => n.to);
    expect(teacher).toContain("/attendance");
    expect(teacher).not.toContain("/admissions");
    expect(teacher).not.toContain("/admin");
  });

  it("opens Administration for any one of its permissions", () => {
    const admin = NAV.find((n) => n.to === "/admin")!;
    expect(navAllowed(admin, only("identity.reconcile"))).toBe(true);
    expect(navAllowed(admin, only("register.read"))).toBe(false);
  });

  it("never selects a hidden tab, whatever the URL asks for", () => {
    const tabs = [
      { id: "account", hidden: false },
      { id: "audit", hidden: true },
      { id: "dsr", hidden: false },
    ];
    expect(visibleTab("audit", tabs)).toBe("account");
    expect(visibleTab("dsr", tabs)).toBe("dsr");
    expect(visibleTab(null, tabs)).toBe("account");
    expect(visibleTab("nonsense", tabs)).toBe("account");
  });
});
