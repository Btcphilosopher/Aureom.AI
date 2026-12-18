import { expect, test, type Page } from "@playwright/test";

/** Demo accounts and children are fictional and created by `python -m app.seed demo`. */
const PASSWORD = "Demo-Register-2026";

async function signIn(page: Page, email: string) {
  await page.goto("/login");
  await page.fill("#email", email);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL((u) => !u.pathname.startsWith("/login"));
}

/** Fails the test on any uncaught page error or server error from the API. */
function watchForFailures(page: Page) {
  const failures: string[] = [];
  page.on("pageerror", (e) => failures.push(`page error: ${e.message}`));
  page.on("response", (r) => {
    if (r.url().includes("/api/") && r.status() >= 500) failures.push(`${r.status()} ${r.url()}`);
  });
  return failures;
}

test.describe("administrator", () => {
  test("dashboard shows live register figures", async ({ page }) => {
    const failures = watchForFailures(page);
    await signIn(page, "admin@pcl-demo.example");
    await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
    await expect(page.getByText("Total active pupils")).toBeVisible();
    await expect(page.getByText(/DEMONSTRATION ENVIRONMENT/)).toBeVisible();
    expect(failures).toEqual([]);
  });

  test("a Child ID opens the same permanent record across three schools", async ({ page }) => {
    const failures = watchForFailures(page);
    await signIn(page, "admin@pcl-demo.example");
    await page.fill("#quickfind", "PCL-00000017");
    await page.press("#quickfind", "Enter");
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Lindqvist");
    await expect(page.getByAltText("QR code encoding the Child ID")).toBeVisible();

    await page.getByRole("tab", { name: "Educational journey" }).click();
    for (const school of ["Northgate Primary School", "Riverside Primary School", "Philosopher's College Academy"]) {
      await expect(page.getByRole("main").getByRole("cell", { name: school }).first()).toBeVisible();
    }
    await expect(page.getByText("PCL-00000017").first()).toBeVisible();
    expect(failures).toEqual([]);
  });

  test("search finds a child by surname and the register switches views", async ({ page }) => {
    const failures = watchForFailures(page);
    await signIn(page, "admin@pcl-demo.example");
    await page.goto("/search?q=Lindqvist");
    await expect(page.getByRole("cell", { name: /Amara/ }).first()).toBeVisible();

    await page.goto("/register?view=alumni");
    await expect(page.getByRole("heading", { name: /Register/ })).toBeVisible();
    await expect(page.getByRole("table")).toBeVisible();
    expect(failures).toEqual([]);
  });

  test("register export requires a stated purpose", async ({ page }) => {
    await signIn(page, "admin@pcl-demo.example");
    await page.goto("/register");
    await page.getByRole("button", { name: "Export…" }).click();
    const dialog = page.getByRole("dialog");
    const exportButton = dialog.getByRole("button", { name: "Export", exact: true });
    await expect(exportButton).toBeDisabled();
    await dialog.getByRole("textbox").fill("End-to-end test: census check");
    await expect(exportButton).toBeEnabled();
    const download = page.waitForEvent("download");
    await exportButton.click();
    expect((await download).suggestedFilename()).toMatch(/\.(csv|xlsx|pdf)$/);
  });

  test("the former pupil keeps their Child ID on the alumni register", async ({ page }) => {
    await signIn(page, "admin@pcl-demo.example");
    await page.goto("/alumni");
    await page.getByLabel("Search").fill("Abernathy");
    await expect(page.getByText("PCL-00000236").first()).toBeVisible();
  });

  test("the audit chain verifies", async ({ page }) => {
    await signIn(page, "admin@pcl-demo.example");
    await page.goto("/security?tab=audit");
    await page.getByRole("button", { name: /Verify/ }).click();
    await expect(page.getByText(/intact|valid/i).first()).toBeVisible();
  });
});

test.describe("role-based access", () => {
  test("a class teacher sees only the sections their role covers", async ({ page }) => {
    const failures = watchForFailures(page);
    await signIn(page, "teacher@ngp.pcl-demo.example");
    const nav = page.getByRole("navigation");
    await expect(nav.getByRole("link", { name: "Attendance" })).toBeVisible();
    await expect(nav.getByRole("link", { name: "Admissions" })).toHaveCount(0);
    await expect(nav.getByRole("link", { name: "Administration" })).toHaveCount(0);

    await page.goto("/admissions");
    await expect(page.getByText("No access to this section.")).toBeVisible();
    expect(failures).toEqual([]);
  });

  test("an auditor cannot open pupil records", async ({ page }) => {
    await signIn(page, "auditor@pcl-demo.example");
    await page.goto("/register");
    await expect(page.getByText("No access to this section.")).toBeVisible();
  });

  test("the assistant refuses prohibited actions", async ({ page }) => {
    await signIn(page, "admin@pcl-demo.example");
    await page.getByRole("button", { name: "Assistant" }).click();
    const panel = page.getByRole("complementary", { name: "Administrative assistant" });
    await panel.getByRole("textbox").fill("Delete the record for PCL-00000017");
    await panel.getByRole("button", { name: /Ask/ }).click();
    await expect(panel.getByText(/can't do that|cannot|not permitted/i).first()).toBeVisible();
  });
});
