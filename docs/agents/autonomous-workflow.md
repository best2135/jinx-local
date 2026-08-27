# Autonomous Coding Workflow

Use this workflow when the user starts a Codex Goal or explicitly asks for a
substantive coding objective to continue unattended. A goal is one coherent
outcome with a verifiable stopping condition, not an open-ended backlog.

## Goal contract

Before implementation, turn the request into a compact contract containing:

- **Outcome:** the observable product or engineering result.
- **Context:** the issue, specification, applicable instructions, and source files.
- **Scope:** behavior and files that may change.
- **Non-goals:** adjacent work intentionally left unchanged.
- **Acceptance:** independently testable conditions.
- **Verification:** commands, artifacts, and manual checks that prove completion.
- **Authority:** whether local commits are allowed; pushing, deployment, releases,
  external writes, destructive operations, purchases, and credential changes
  require explicit authorization.

Resolve facts from the repository before asking questions. Pause only when a
missing decision would materially change product behavior, data, security, cost,
or the authorized scope.

## Sol orchestration

The primary Sol agent owns requirements, task slicing, integration, final
verification, and the completion decision. Keep its context focused on contracts,
decisions, evidence summaries, and final diffs.

Choose the smallest useful delegation set, with at most four concurrent subagents:

- Use `luna_explorer` for independent code-path mapping, reproduction, logs, or
  documentation checks.
- Use `luna_worker` for one narrow implementation slice with disjoint ownership.
- Use `sol_reviewer` after each material slice for adversarial review.
- Use `mobile-qa` only when mobile behavior requires device or emulator evidence.

Parallelize independent read-heavy work. Serialize write-heavy work whenever two
agents could touch the same files, state, generated artifacts, database, or build
outputs. The parent integrates all results; subagents return concise evidence
instead of raw logs.

Every delegated contract names its goal, context, allowed scope, non-goals,
acceptance criteria, verification, and required report. A subagent that discovers
necessary work outside its contract reports the boundary instead of expanding it.

## Execution loop

1. Inspect repository status and preserve every pre-existing change as user-owned.
2. Establish a reproducible baseline or record why one cannot be obtained.
3. Select the smallest end-to-end slice that produces testable progress.
4. Delegate bounded investigation or implementation where it saves context or time.
5. Run the slice's focused checks and inspect the diff.
6. Have `sol_reviewer` review every material slice.
7. Give each accepted finding a new narrow remediation contract; rerun affected checks.
8. Record a concise checkpoint, then continue with the next slice without waiting
   for routine steering.
9. Run final integration checks and compare the result against every acceptance item.

Do not mark checkboxes complete from an implementation report alone. Completion
requires observed verification evidence.

## Unattended guardrails

- Work only inside the authorized repository and goal scope.
- Preserve dirty-tree changes. Never stash, reset, clean, restore, rewrite history,
  or delete user work to obtain a clean state.
- Keep the application, public APIs, stored data, and pairing compatibility intact
  unless the goal explicitly changes them.
- Run only one memory-intensive build, model process, emulator launch, or full test
  suite at a time. Check available RAM, swap, disk, and GPU memory before a heavy
  operation when recent work indicates resource pressure.
- After an OOM, system crash, or the same expensive failure twice, stop retrying.
  Preserve diagnostics, switch to a lighter verification path if valid, and report
  the unresolved blocker.
- Never weaken tests, assertions, type checking, linting, or error visibility to
  manufacture a passing result.
- Local commits are allowed only when the goal contract authorizes them and the
  intended paths can be isolated from pre-existing work. Pushes, releases, merges,
  deployments, and external messages always require explicit authorization.
- If blocked by unavailable credentials, hardware, external services, or a material
  product decision, leave the repository recoverable and report the exact next action.

## Completion gate

A goal is complete only when:

- every acceptance criterion has direct evidence;
- required focused and integration checks pass, or an explicitly accepted exception
  is documented;
- adversarial review has no unresolved critical or high-severity finding;
- documentation and provenance affected by the change are current;
- the final diff contains no unexplained or unrelated changes; and
- the final report states changes, verification, commits if any, residual risks,
  and any manual follow-up.

## Goal starter

Use this shape when beginning unattended work:

```text
/goal Complete [one coherent outcome] without stopping until [verifiable end state].
Read AGENTS.md, docs/agents/autonomous-workflow.md, and [relevant spec] first.
Preserve [compatibility and scope constraints]. Work in verified slices, use the
configured Luna agents only for independent bounded tasks, run adversarial Sol
review after material slices, and [do/do not] make local checkpoint commits.
Do not push, deploy, release, or perform destructive operations. Stop and report
only for a material decision or a blocker that cannot be resolved safely in scope.
```
