// PF6: fail the build when the first load's JavaScript is over its budget (bundle-budget.json). The first load is what
// dist/index.html loads before anything else: its module scripts and modulepreload links. Pages loaded later do not
// count. Runs in `npm run build`, so CI (`test`) and scripts/check_before_pr.py both apply it.
//   node scripts/bundle-budget.mjs [dist] [budget.json]
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { gzipSync } from "node:zlib";

const dist = process.argv[2] ?? "dist";
const budget = JSON.parse(readFileSync(process.argv[3] ?? "bundle-budget.json", "utf8"));
const html = readFileSync(join(dist, "index.html"), "utf8");
const urls = [
  ...[...html.matchAll(/<script\b[^>]*\btype="module"[^>]*\bsrc="([^"]+)"/g)].map((m) => m[1]),
  ...[...html.matchAll(/<link\b[^>]*\brel="modulepreload"[^>]*\bhref="([^"]+)"/g)].map((m) => m[1]),
];
if (urls.length === 0) {
  console.error("bundle budget: dist/index.html loads no module script; is this a Vite build?");
  process.exit(1);
}
let raw = 0;
let gzip = 0;
for (const url of new Set(urls)) {
  const body = readFileSync(join(dist, url.replace(/^\//, "")));
  raw += body.length;
  gzip += gzipSync(body, { level: 9 }).length;
}
const kb = (n) => `${(n / 1024).toFixed(1)} KB`;
const line = `initial JavaScript ${kb(raw)} (gzip ${kb(gzip)}) in ${new Set(urls).size} file(s); budget ${kb(budget.initial_js_bytes)} (gzip ${kb(budget.initial_js_gzip_bytes)})`;
if (raw > budget.initial_js_bytes || gzip > budget.initial_js_gzip_bytes) {
  console.error(
    `bundle budget exceeded: ${line}. Load the new code with lazyPage() (src/components/LazyPage.tsx) or ask the Lead to raise bundle-budget.json.`,
  );
  process.exit(1);
}
console.log(`bundle budget ok: ${line}`);
