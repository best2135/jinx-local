#!/usr/bin/env node
// PostToolUse hook: after Edit/Write/MultiEdit, if the touched file is under
// jinx-mobile, run `npx tsc --noEmit` there and block (exit 2) on failure so
// the failure is guaranteed to reach Claude's context rather than depending
// on it remembering to check. Silent/no-op for anything outside jinx-mobile.
const { execSync } = require("child_process");

let raw = "";
process.stdin.on("data", (chunk) => (raw += chunk));
process.stdin.on("end", () => {
  let payload;
  try {
    payload = JSON.parse(raw);
  } catch {
    process.exit(0); // malformed input isn't this hook's problem to block on
  }

  const filePath = payload?.tool_input?.file_path || "";
  if (!/jinx-mobile/i.test(filePath)) {
    process.exit(0);
  }

  try {
    execSync("npx tsc --noEmit", {
      cwd: "C:\\jinx-mobile",
      stdio: ["ignore", "pipe", "pipe"],
      timeout: 60_000,
      // Node's default shell lookup (process.env.ComSpec) is unreliable
      // under Git Bash on this machine — pin it explicitly.
      shell: process.env.COMSPEC || process.env.ComSpec || "C:\\Windows\\System32\\cmd.exe",
    });
    process.exit(0);
  } catch (err) {
    const output = (err.stdout?.toString() || "") + (err.stderr?.toString() || "");
    process.stderr.write(
      `jinx-mobile TypeScript check failed after editing ${filePath}:\n\n${output}\n`,
    );
    process.exit(2); // blocking — fed back to Claude as an error
  }
});
