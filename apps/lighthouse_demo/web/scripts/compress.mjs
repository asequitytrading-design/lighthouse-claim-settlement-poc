// PF6: brotli and gzip copies of the built text assets (JS, CSS, SVG), next to them in dist/assets, so the API serves
// the one a browser accepts without compressing on every request (api/app.py, ``CompressedAssets``). Fonts (woff2) are
// compressed already and are left alone. Node's own zlib; no dependency.
//   node scripts/compress.mjs [dist]
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { brotliCompressSync, constants, gzipSync } from "node:zlib";

const dist = process.argv[2] ?? "dist";
const assets = join(dist, "assets");
const TEXT = /\.(js|css|svg)$/;
let files = 0;
for (const name of readdirSync(assets)) {
  const path = join(assets, name);
  if (!TEXT.test(name) || !statSync(path).isFile()) continue;
  const body = readFileSync(path);
  writeFileSync(`${path}.br`, brotliCompressSync(body, { params: { [constants.BROTLI_PARAM_QUALITY]: 11 } }));
  writeFileSync(`${path}.gz`, gzipSync(body, { level: 9 }));
  files += 1;
}
console.log(`compressed ${files} assets (brotli and gzip)`);
