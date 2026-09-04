import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const siteDirectory = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repositoryRoot = path.resolve(siteDirectory, "..");
const outputDirectory = path.join(siteDirectory, "dist");
const outputHtmlPath = path.join(outputDirectory, "index.html");

assert(existsSync(outputHtmlPath), "site/dist/index.html is missing. Run npm run site:build first.");

const read = (filePath) => readFileSync(filePath, "utf8");
const sourceHtml = read(path.join(siteDirectory, "index.html"));
const sourceCss = read(path.join(siteDirectory, "styles.css"));
const sourceJs = read(path.join(siteDirectory, "main.js"));
const sourceConfig = read(path.join(siteDirectory, "vite.config.ts"));
const provenance = read(path.join(siteDirectory, "ASSET_PROVENANCE.md"));

function filesUnder(directory) {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const entryPath = path.join(directory, entry.name);
    return entry.isDirectory() ? filesUnder(entryPath) : [entryPath];
  });
}

function normalizeUrl(value) {
  return value
    .replace(/&#x3a;|&#58;|&colon;/gi, ":")
    .replace(/&#x2f;|&#47;|&sol;/gi, "/")
    .replace(/[\u0000-\u0020]+/g, "")
    .toLowerCase();
}

function assertSafeUrl(value, label, allowGitHubNavigation = false) {
  const url = normalizeUrl(value);
  assert(!/^(?:javascript|vbscript|data):/.test(url), `${label} uses an unsafe URL.`);
  if (!/^(?:https?:|\/\/)/.test(url)) return;
  assert(
    allowGitHubNavigation && /^https:\/\/github\.com\/best2135\/jinx-local(?:[\/#?]|$)/.test(url),
    `${label} can make an unexpected remote request: ${value}`
  );
}

function assertNoEgressCss(css, label) {
  const withoutComments = css.replace(/\/\*[\s\S]*?\*\//g, "");
  assert(!/@import\b/i.test(withoutComments), `${label} contains CSS @import.`);
  for (const match of withoutComments.matchAll(/url\(\s*(?:"([^"]*)"|'([^']*)'|([^)]*))\s*\)/gi)) {
    assertSafeUrl(match[1] ?? match[2] ?? match[3] ?? "", `${label} CSS url()`);
  }
}

function assertNoEgressJs(javascript, label) {
  assert(
    !/\b(?:fetch|XMLHttpRequest|WebSocket|WebTransport|EventSource|sendBeacon|importScripts)\b|\bserviceWorker\s*\.\s*register\s*\(|\bwindow\s*\.\s*open\s*\(/i.test(javascript),
    `${label} contains a browser network API.`
  );
  assert(!/(?:https?:\/\/|\/\/[a-z0-9])/i.test(javascript), `${label} contains a remote endpoint.`);
  assert(
    !/\bnew\s+(?:Image|Audio)\b|createElement\s*\(\s*["'](?:img|script|iframe|link|object|embed|audio|video|source)["']/i.test(javascript),
    `${label} creates a request-capable resource.`
  );
}

function assertNoEgressHtml(html, label) {
  assert(!/<\s*(?:base|form|iframe|frame|object|embed|img|image|audio|video|source|track|use)\b/i.test(html), `${label} contains a request-capable element.`);
  assert(!/<meta\b[^>]*http-equiv\s*=\s*["']?refresh\b/i.test(html), `${label} contains a meta refresh.`);
  assert(!/\bon[a-z]+\s*=/i.test(html), `${label} contains an inline event handler.`);
  assert(!/\b(?:srcset|imagesrcset|ping)\s*=/i.test(html), `${label} contains a request-capable attribute.`);

  for (const match of html.matchAll(/\b(src|href|data|action|formaction|poster|background|manifest)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/gi)) {
    const attribute = match[1].toLowerCase();
    assertSafeUrl(match[2] ?? match[3] ?? match[4] ?? "", `${label} ${attribute}`, attribute === "href");
  }
  for (const match of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script\s*>/gi)) assertNoEgressJs(match[1], `${label} inline script`);
  for (const match of html.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style\s*>/gi)) assertNoEgressCss(match[1], `${label} inline style`);
}

for (const filePath of filesUnder(outputDirectory)) {
  const contents = read(filePath);
  if (filePath.endsWith(".html")) assertNoEgressHtml(contents, filePath);
  if (filePath.endsWith(".css")) assertNoEgressCss(contents, filePath);
  if (filePath.endsWith(".js")) assertNoEgressJs(contents, filePath);
}
assertNoEgressHtml(sourceHtml, "site/index.html");
assertNoEgressCss(sourceCss, "site/styles.css");
assertNoEgressJs(sourceJs, "site/main.js");

for (const fixture of [
  '<script>fetch("https://example.invalid")</script>',
  '<style>@import "https://example.invalid/theme.css";</style>',
  '<img srcset="local.png 1x, https://example.invalid/remote.png 2x">',
  '<object data="https://example.invalid/file.svg"></object>',
  '<form action="https://example.invalid/collect"></form>',
  '<link rel="stylesheet" href="https://example.invalid/theme.css">',
  '<meta http-equiv="refresh" content="0;url=https://example.invalid">',
]) {
  assert.throws(() => assertNoEgressHtml(fixture, "no-egress fixture"));
}

const builtHtml = read(outputHtmlPath);
assert(!builtHtml.includes("__NEXT_DATA__"), "The public site must remain standalone HTML.");
assert(!builtHtml.includes("/landing/"), "The public site must not reference app-owned landing assets.");
assert.equal((builtHtml.match(/<img\b/gi) ?? []).length, 0, "Media requires verified provenance first.");
assert(sourceConfig.includes('publicDir: path.join(siteDirectory, "public")'), "Keep public-site assets inside site/public.");
assert(!existsSync(path.join(repositoryRoot, "public", "landing")), "Remove app-owned acquisition assets.");
assert(!existsSync(path.join(outputDirectory, "landing")), "Do not copy app-owned acquisition assets into the site.");
assert(provenance.includes("ships no product screenshots, generated media"), "Document the current no-media state.");
assert(provenance.includes("site/public/"), "Document the public-site asset boundary.");

console.log("site check passed: static, local-only acquisition build with no unverified media or copied app assets");
