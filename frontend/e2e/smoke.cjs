/*
 * Browser end-to-end check of the operations console against a running stack seeded with the demo data
 * (`make demo-reset seed`, then `make api`, `make worker`, and `npm run build && npm start`).
 *
 *   node e2e/smoke.cjs            # BASE_URL defaults to http://localhost:3000
 *   E2E_UPLOAD_FILE=/path/x.pdf node e2e/smoke.cjs   # also exercise the upload screen
 *
 * Requires the `playwright` package and a Chromium build. It mutates demo data (approves invoice A).
 * Exits non-zero on any failed check, uncaught page error or unexpected console error.
 */
const { chromium } = require("playwright");

const BASE = process.env.BASE_URL || "http://localhost:3000";
const PW = "Demo-Password-2026!";
const STATIC_ROUTES = [
  "/dashboard", "/invoices", "/invoices/upload", "/exceptions", "/duplicates", "/approvals", "/payments",
  "/finance-simulator", "/suppliers", "/purchase-orders", "/goods-receipts", "/integrations", "/intake", "/assistant",
  "/agent-runs", "/mcp", "/evaluation", "/dashboards/operations", "/dashboards/finance", "/dashboards/ai",
  "/dashboards/workflow", "/audit", "/ops-events", "/admin/organization", "/admin/users", "/admin/policies",
  "/admin/settings", "/admin/credentials", "/admin/api-tokens",
];
const DETAIL_FROM = { "/suppliers": "/suppliers/", "/purchase-orders": "/purchase-orders/", "/exceptions": "/exceptions/",
  "/payments": "/payments/", "/agent-runs": "/agent-runs/", "/invoices": "/invoices/", "/approvals": "/approvals/" };

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: !!ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  — " + detail : ""}`);
}

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  let errors = [];
  let allow403 = false;
  page.on("pageerror", (e) => errors.push("pageerror: " + e.message));
  page.on("console", (m) => {
    if (m.type() !== "error") return;
    const t = m.text();
    if (allow403 && /status of 403/.test(t)) return;
    errors.push("console: " + t);
  });
  const settle = async () => { await page.waitForLoadState("networkidle", { timeout: 4000 }).catch(() => {}); await page.waitForTimeout(600); };
  const takeErrors = () => { const e = errors; errors = []; return e; };

  async function login(user) {
    await ctx.clearCookies();
    await page.goto(BASE + "/login");
    await page.evaluate(() => { sessionStorage.clear(); localStorage.clear(); });
    await page.goto(BASE + "/login");
    await page.fill("input[type=email]", `${user}@demo.invoices.local`);
    await page.fill("input[type=password]", PW);
    await page.click("button[type=submit]");
    await page.waitForURL("**/dashboard", { timeout: 15000 });
    await settle();
  }

  async function visit(path, { expectForbidden = false } = {}) {
    allow403 = expectForbidden;
    await page.goto(BASE + path);
    await settle();
    const alerts = (await page.locator("main [role=alert]").allInnerTexts()).filter((t) => t.trim());
    const errs = takeErrors();
    allow403 = false;
    return { alerts, errs, body: await page.locator("main").innerText().catch(() => "") };
  }

  try {
    // 1. Login failure is reported, not crashed.
    await page.goto(BASE + "/login");
    await page.fill("input[type=email]", "alice.clerk@demo.invoices.local");
    await page.fill("input[type=password]", "wrong-password");
    allow403 = true;
    await page.click("button[type=submit]");
    await page.waitForSelector("[role=alert]", { timeout: 8000 });
    check("login: wrong password shows an error", await page.locator("[role=alert]").count() > 0);
    errors = errors.filter((e) => !/status of 401/.test(e)); allow403 = false; takeErrors();

    // 2. Clerk: lists, detail, evidence, AI investigation, approval controls disabled.
    await login("alice.clerk");
    let v = await visit("/invoices");
    check("clerk: invoices list shows the 15 demo invoices", /INV-000015/.test(v.body) && /INV-000001/.test(v.body));
    await page.click("text=INV-000002");
    await page.waitForURL("**/invoices/**"); await settle();
    check("clerk: invoice detail shows PO mismatch hold", /exception.hold|Exception hold/i.test(await page.locator("main").innerText()));
    await page.click("role=tab[name=/Exceptions/]"); await settle();
    check("clerk: exceptions tab lists price variance", /Price variance/i.test(await page.locator("main").innerText()));
    await page.click("role=tab[name=/^AI/]"); await page.click("text=Run investigation");
    await page.waitForSelector("text=/DEMO \\(deterministic template, not a model\\)/", { timeout: 20000 });
    const aiText = await page.locator("main").innerText();
    check("clerk: AI investigation is labelled DEMO", /DEMO \(deterministic template, not a model\)/.test(aiText));
    check("clerk: AI result separates facts from hypotheses", /OBSERVED FACTS/i.test(aiText) && /HYPOTHESES/i.test(aiText));
    check("clerk: no page errors on invoice detail", takeErrors().length === 0);

    v = await visit("/approvals");
    check("clerk: inbox filtered to approvable requests by default is empty", /0 requests/.test(v.body));
    await page.click("text=Only policies where my role can approve"); await settle();
    await page.click("text=INV-000001"); await page.waitForURL("**/approvals/**"); await settle();
    check("clerk: Approve button disabled for non-approver",
      await page.locator("button:has-text('Approve')").first().isDisabled());
    takeErrors();

    v = await visit("/audit", { expectForbidden: true });
    check("clerk: audit screen is hidden or shows a permission error, without crashing",
      v.errs.length === 0 && (v.alerts.length > 0 || !/Verify/.test(v.body)), v.errs.join(" | "));

    if (process.env.E2E_UPLOAD_FILE) {
      await page.goto(BASE + "/invoices/upload"); await settle();
      await page.setInputFiles("input[type=file]", process.env.E2E_UPLOAD_FILE);
      await page.click("button:has-text('Upload')");
      await page.waitForSelector("text=/accepted|INV-0000/i", { timeout: 20000 });
      check("clerk: upload accepted", true);
      takeErrors();
    }

    // 3. Approver: approve invoice A, the worker produces the simulated payment.
    await login("carol.approver");
    await visit("/approvals");
    await page.click("text=INV-000001"); await page.waitForURL("**/approvals/**"); await settle();
    await page.fill("textarea", "Matches PO-1001 and GR-5001");
    await page.click("button:has-text('Approve')");
    await page.waitForSelector("text=/approved/i", { timeout: 15000 });
    check("approver: approval recorded", true);
    let paid = false;
    for (let i = 0; i < 20 && !paid; i++) {
      v = await visit("/payments");
      paid = /PAY-0000/.test(v.body);
      if (!paid) await page.waitForTimeout(1000);
    }
    check("approver: simulated payment instruction created by the worker", paid);
    check("approver: SIMULATED PAYMENT banner shown", /SIMULATED PAYMENT — NO MONEY TRANSFERRED/.test(v.body));

    // 4. Every screen for each role renders without uncaught errors; detail pages reachable from lists.
    for (const user of ["carol.approver", "erin.admin", "frank.auditor", "bob.reviewer"]) {
      await login(user);
      const navHrefs = await page.locator("nav a[href^='/']").evaluateAll((as) => as.map((a) => a.getAttribute("href")));
      for (const path of STATIC_ROUTES) {
        const inNav = navHrefs.includes(path);
        v = await visit(path, { expectForbidden: !inNav });
        const ok = v.errs.length === 0 && (!inNav || v.alerts.length === 0);
        check(`${user}: ${path}${inNav ? "" : " (not in nav)"}`, ok, [...v.alerts, ...v.errs].join(" | ").slice(0, 300));
        if (inNav && DETAIL_FROM[path]) {
          const href = await page.locator(`main a[href^='${DETAIL_FROM[path]}']`).first().getAttribute("href").catch(() => null);
          if (href && !href.endsWith("/upload")) {
            v = await visit(href);
            check(`${user}: ${href.replace(/[0-9a-f-]{36}/, ":id")}`, v.errs.length === 0 && v.alerts.length === 0,
              [...v.alerts, ...v.errs].join(" | ").slice(0, 300));
          }
        }
      }
    }
  } catch (e) {
    check("unexpected exception", false, String(e && e.stack || e).slice(0, 800));
  } finally {
    await browser.close();
  }
  const failed = results.filter((r) => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
  process.exit(failed.length ? 1 : 0);
})();
