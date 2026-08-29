import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const siteDirectory = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repositoryRoot = path.resolve(siteDirectory, "..");
const outputDirectory = path.join(siteDirectory, "dist");
const outputHtmlPath = path.join(outputDirectory, "index.html");

assert(existsSync(outputHtmlPath), "site/dist/index.html is missing. Run npm run site:build first.");

const html = readFileSync(outputHtmlPath, "utf8");
const imagePattern = /<img\b[^>]*>/g;
const images = html.match(imagePattern) ?? [];
assert.equal(images.length, 2, "The landing page should contain exactly two product images.");

for (const image of images) {
  const width = Number(image.match(/\bwidth="(\d+)"/)?.[1] ?? 0);
  const height = Number(image.match(/\bheight="(\d+)"/)?.[1] ?? 0);
  assert(width > 0 && height > 0, `Image dimensions must be nonzero: ${image}`);
}

const expectedAssets = [
  ["landing/jinx-workstation.png", 1536, 1024],
  ["landing/jinx-studio-materials.png", 1122, 1402],
];

for (const [relativePath, expectedWidth, expectedHeight] of expectedAssets) {
  const assetPath = path.join(outputDirectory, relativePath);
  assert(existsSync(assetPath), `Built asset is missing: ${relativePath}`);
  const png = readFileSync(assetPath);
  assert.equal(png.readUInt32BE(16), expectedWidth, `Unexpected width for ${relativePath}`);
  assert.equal(png.readUInt32BE(20), expectedHeight, `Unexpected height for ${relativePath}`);
}

const sharedStyles = readFileSync(path.join(repositoryRoot, "src/app/globals.css"), "utf8");
const landingGridBlock = sharedStyles.match(/\.landing-grid\s*\{([\s\S]*?)\n\}/)?.[1] ?? "";
assert(!/gradient/i.test(landingGridBlock), "The shared landing grid must not use gradients.");

assert(!html.includes("__NEXT_DATA__"), "The public site must remain a standalone static document.");
console.log(`site check passed: ${images.length} images with nonzero dimensions and ${expectedAssets.length} copied assets`);
