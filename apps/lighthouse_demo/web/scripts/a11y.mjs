// WCAG 2.1 AA check of the running local app: axe-core on every page in both themes and at 320 px, plus the keyboard basics.
//   npm run a11y                       app on http://127.0.0.1:8787, signs in as the local Platform Team Admin
//   A11Y_URL=... A11Y_PERSONA=... A11Y_DIST=dist npm run a11y      A11Y_DIST: show this build instead of the served one
// Needs Google Chrome. Reads only. Exit code 1 when something is found.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { chromium } from "playwright-core";

const url = process.env.A11Y_URL ?? "http://127.0.0.1:8787",
  persona = process.env.A11Y_PERSONA ?? "Platform Team Admin",
  dist = process.env.A11Y_DIST;
const axe = readFileSync(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8");
const PAGES = [
  "home",
  "activity",
  "marketplace",
  "usecases",
  "usecases/~new",
  "playground",
  "registry",
  "review",
  "evals",
  "datasets",
  "scorers",
  "scorers/~new",
  "models",
  "models/council",
  "gateway",
  "gateway/connection",
  "observability",
  "cli",
  "access",
  "organizations",
  "doctor",
  "environments",
  "agents/claims_copilot",
];
const found = [];
const note = (where, what, detail = "") => {
  found.push(where);
  console.log(`${where}: ${what} ${detail}`);
};

const browser = await chromium.launch({ channel: "chrome" });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
if (dist)
  await context.route(`${url}/**`, (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.startsWith("/assets/")) return route.fulfill({ path: `${dist}${path}` });
    return ["/", "/signin"].includes(path) ? route.fulfill({ path: `${dist}/index.html`, contentType: "text/html" }) : route.continue();
  });
const page = await context.newPage();
page.on("pageerror", (e) => note("script error", e.message));
const scan = async (where) => {
  await page.evaluate(axe);
  const { violations } = await page.evaluate(() =>
    globalThis.axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "best-practice"] }),
  );
  for (const v of violations) note(where, v.id, `${v.nodes.length}x ${v.nodes[0].html.slice(0, 160)}`);
};
const theme = (dark) => page.evaluate((d) => document.documentElement.classList.toggle("dark", d), dark);
const focused = () =>
  page.evaluate(() => document.activeElement?.textContent?.trim() || document.activeElement?.id || document.activeElement?.tagName);

await page.goto(`${url}/signin`);
await page.waitForTimeout(1500);
await scan("sign-in");
await page.getByRole("button", { name: new RegExp(`(^|\\s)${persona}$`) }).click();
await page.waitForURL(`${url}/`);
const titles = new Set();
for (const p of PAGES) {
  await page.goto(`${url}/#${p}`);
  await page.waitForTimeout(1800);
  titles.add(await page.title());
  for (const dark of [false, true]) {
    await theme(dark);
    await page.waitForTimeout(150);
    await scan(dark ? `${p} (dark)` : p);
  }
  await theme(false);
}
if (titles.size < PAGES.length - 2) note("page titles", `only ${titles.size} different titles for ${PAGES.length} pages`);

// 320 px is what remains of 1280 px at 400 % zoom: the page itself must not scroll sideways (1.4.10)
await page.setViewportSize({ width: 320, height: 640 });
for (const p of ["home", "scorers", "evals", "usecases/~new", "observability"]) {
  await page.goto(`${url}/#${p}`);
  await page.waitForTimeout(1500);
  const over = await page.evaluate(() =>
    Math.max(
      ...[document.documentElement, document.getElementById("main"), ...document.querySelectorAll("#main > div")].map(
        (e) => e.scrollWidth - e.clientWidth,
      ),
    ),
  );
  if (over > 1) note(`${p} at 320 px`, `${over} px too wide`);
}
await page.setViewportSize({ width: 1440, height: 900 });

// Keyboard: skip link first, focus visible, a list opens, an overlay keeps and returns the focus
await page.goto(`${url}/#scorers`);
await page.reload();
await page.waitForTimeout(2000);
await page.keyboard.press("Tab");
if (!(await focused()).startsWith("Skip")) note("keyboard", "the first stop is not the skip link", await focused());
await page.keyboard.press("Enter");
if ((await page.evaluate(() => document.activeElement?.id)) !== "main") note("keyboard", "the skip link does not reach the content");
await page.keyboard.press("Tab");
if ((await page.evaluate(() => getComputedStyle(document.activeElement).outlineStyle)) !== "solid") note("keyboard", "no visible focus");
await page.locator("tbody tr button").first().focus();
await page.keyboard.press("Enter");
await page.waitForTimeout(800);
if ((await page.evaluate(() => location.hash)) === "#scorers") note("keyboard", "Enter does not open a row");
await page.goto(`${url}/#evals`);
await page.waitForTimeout(1500);
const opener = page.getByRole("button", { name: "Run evaluation" }).first();
await opener.focus();
await page.keyboard.press("Enter");
await page.waitForTimeout(800);
if (!(await page.getByRole("dialog").count())) note("keyboard", "the dialog does not open");
else {
  await scan("dialog");
  for (let i = 0; i < 40; i++) await page.keyboard.press("Tab");
  if (!(await page.evaluate(() => !!document.activeElement.closest("[role=dialog]")))) note("keyboard", "the focus leaves the dialog");
  await page.keyboard.press("Escape");
  await page.waitForTimeout(300);
  if (!(await focused()).includes("Run evaluation")) note("keyboard", "the focus does not return", await focused());
}
// Activity tray (Q5): opens from the header by keyboard, closes on Escape and gives the focus back
await page.goto(`${url}/#home`);
await page.waitForTimeout(1500);
const tray = page.getByRole("button", { name: /^Activity/ }).first();
if (!(await tray.count())) note("keyboard", "no Activity tray in the header");
else {
  await tray.focus();
  await page.keyboard.press("Enter");
  await page.waitForTimeout(400);
  if (!(await page.getByRole("dialog", { name: "Activity" }).count())) note("keyboard", "the Activity tray does not open");
  else {
    for (const dark of [false, true]) {
      await theme(dark);
      await page.waitForTimeout(150);
      await scan(dark ? "activity tray (dark)" : "activity tray");
    }
    await theme(false);
    await page.keyboard.press("Escape");
    await page.waitForTimeout(200);
    const back = await page.evaluate(() => document.activeElement?.getAttribute("aria-label") ?? "");
    if (!back.startsWith("Activity")) note("keyboard", "the focus does not return to the tray", back);
  }
}
// People (UM2): the Add person dialog by keyboard, with its labels, role checkboxes and hint; nothing is saved
await page.goto(`${url}/#access`);
await page.waitForTimeout(1800);
const add = page.getByRole("button", { name: "Add person" }).first();
if (await add.count()) {
  await add.focus();
  await page.keyboard.press("Enter");
  await page.waitForTimeout(800);
  if (!(await page.getByRole("dialog").count())) note("keyboard", "the Add person dialog does not open");
  else {
    await page.keyboard.type("not-an-address");
    await page.waitForTimeout(200); // the hint turns into the error
    for (const dark of [false, true]) {
      await theme(dark);
      await page.waitForTimeout(150);
      await scan(dark ? "add person (dark)" : "add person");
    }
    await theme(false);
    await page.keyboard.press("Escape");
    await page.waitForTimeout(300);
  }
}
// People from a file (UM3): step 1 (template and file) and step 2 (the preview of an in-memory file; it writes nothing)
const fromFile = page.getByRole("button", { name: "Add people from a file" }).first();
if (await fromFile.count()) {
  await fromFile.focus();
  await page.keyboard.press("Enter");
  await page.waitForTimeout(800);
  if (!(await page.getByRole("dialog").count())) note("keyboard", "the Add people from a file dialog does not open");
  else {
    for (const dark of [false, true]) {
      await theme(dark);
      await page.waitForTimeout(150);
      await scan(dark ? "people file step 1 (dark)" : "people file step 1");
    }
    await theme(false);
    const csv = "email,display_name,roles\r\na11y.one@example.com,Test One,viewer\r\nnot-an-address,Test Two,viewer\r\n";
    await page.locator("input[type=file]").setInputFiles({ name: "people.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });
    await page
      .getByRole("table")
      .first()
      .waitFor({ timeout: 5000 })
      .catch(() => note("people file", "no preview table after choosing a file"));
    for (const dark of [false, true]) {
      await theme(dark);
      await page.waitForTimeout(150);
      await scan(dark ? "people file step 2 (dark)" : "people file step 2");
    }
    await theme(false);
    if (!(await page.getByRole("status").filter({ hasText: "to add" }).count()))
      note("people file", "the preview has no text summary of its rows");
    await page.keyboard.press("Escape");
    await page.waitForTimeout(300);
  }
} else note("people file", "no Add people from a file button for the org admin");
// Move a person (UM4): superadmins only (A11Y_PERSONA="Platform Admin"); the form, then the confirmation. Nothing is moved.
const move = page.getByRole("button", { name: /^Move .+ to another organization$/ }).first();
if (await move.count()) {
  await move.focus();
  await page.keyboard.press("Enter");
  await page.waitForTimeout(1000);
  if (!(await page.getByRole("dialog").count())) note("keyboard", "the Move dialog does not open");
  else {
    for (const dark of [false, true]) {
      await theme(dark);
      await page.waitForTimeout(150);
      await scan(dark ? "move person (dark)" : "move person");
    }
    await theme(false);
    const target = page.getByLabel("Organization");
    if (await target.count()) {
      const options = await target.locator("option").evaluateAll((os) => os.map((o) => o.value).filter(Boolean));
      if (options.length) {
        await target.selectOption(options[0]);
        await page.getByRole("checkbox").first().check();
        const owner = page.getByLabel("New owner of what they own");
        if (await owner.count()) {
          const owners = await owner.locator("option").evaluateAll((os) => os.map((o) => o.value).filter(Boolean));
          if (owners.length) await owner.selectOption(owners[0]);
        }
        const review = page.getByRole("button", { name: "Review move" });
        if (await review.isEnabled()) {
          await review.click();
          await page.waitForTimeout(1200);
          for (const dark of [false, true]) {
            await theme(dark);
            await page.waitForTimeout(150);
            await scan(dark ? "move confirmation (dark)" : "move confirmation");
          }
          await theme(false);
        }
      }
    }
    await page.keyboard.press("Escape");
    await page.waitForTimeout(300);
  }
} else if (/Platform Admin$/.test(persona)) note("move", "no Move icon for the superadmin");
await browser.close();
console.log(found.length ? `${found.length} findings` : `No findings on ${PAGES.length + 3} pages.`);
process.exit(found.length ? 1 : 0);
