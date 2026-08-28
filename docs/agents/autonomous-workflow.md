# Autonomous Coding Workflow

Use this workflow when the user starts a Codex Goal or explicitly asks for a
substantive coding objective to continue unattended. A goal is one coherent
outcome with a verifiable stopping condition, not an open-ended backlog.

Optimize in this order: correctness and regression safety, token efficiency,
then elapsed time. Saving tokens never justifies skipping evidence required to
trust the result.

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

When a specification spans several independently verifiable outcomes, keep it as
a parent issue and create dependency-ordered milestone issues. Each milestone
should have one observable outcome, one dominant subsystem boundary, no more than
roughly eight acceptance criteria, a focused verification path, a clean rollback
point, and one to three cohesive commits. Split it again if it cannot meet those
constraints.

## Sol orchestration

The primary Sol agent owns requirements, task slicing, integration, final
verification, and the completion decision. Keep its context focused on contracts,
decisions, evidence summaries, and final diffs.

Choose the smallest useful delegation set, with at most three concurrent subagents.
Default to the Sol parent plus one Luna agent. Add a second Luna only for genuinely
independent work with disjoint file and state ownership; do not fill available
slots merely because they exist.

- Use `luna_explorer` for independent code-path mapping, reproduction, logs, or
  documentation checks.
- Use `luna_worker` for one narrow implementation slice with disjoint ownership.
- Use `sol_reviewer` after material slices and at every milestone gate for
  adversarial review.
- Use `mobile-qa` only when mobile behavior requires device or emulator evidence.

Use high reasoning for routine exploration and bounded implementation. Reserve
the dedicated `luna_worker_max` role for native packaging, concurrency,
migrations, security boundaries, or a persistent difficult failure. The Sol
parent and reviewer remain high reasoning.

Parallelize independent read-heavy work. Serialize write-heavy work whenever two
agents could touch the same files, state, generated artifacts, database, or build
outputs. The parent integrates all results; subagents return concise evidence
instead of raw logs.

Every delegated contract names its goal, context, allowed scope, non-goals,
acceptance criteria, verification, the exact source-of-truth documents and likely
files, and the required report. Agents read the named documentation plus directly
relevant code instead of rediscovering the whole repository. Reports contain
conclusions, evidence, and file references rather than raw logs. A subagent that
discovers necessary work outside its contract reports the boundary instead of
expanding it.

A material slice changes a process or trust boundary, storage schema, durable job,
authentication or credential path, installer or updater, public API contract,
model licensing or deletion behavior, or shared architecture used by multiple
milestones. Formatting, isolated copy, mechanical refactors, and behavior-neutral
test edits do not need a dedicated slice review. Critical and high findings block
completion. Medium findings block when they are in scope or plausibly user-facing;
low and style-only observations do not create remediation churn.

## Execution loop

1. Inspect repository status and preserve every pre-existing change as user-owned.
2. Establish a reproducible baseline or record why one cannot be obtained.
3. Select the smallest end-to-end walking skeleton that produces testable progress.
4. Delegate bounded investigation or implementation where it saves context or time.
5. Have the worker run the narrowest relevant checks; inspect the diff and rerun
   only the checks needed to validate integration.
6. Have `sol_reviewer` review each material slice.
7. Give each accepted finding a new narrow remediation contract; rerun affected checks.
8. Record a concise checkpoint, then continue with the next slice without waiting
   for routine steering.
9. Run area-wide checks once the milestone stabilizes, then run the full build or
   package checks once at the milestone gate.
10. Compare the result against every acceptance item and obtain target-platform
    evidence for platform-specific claims.

Do not mark checkboxes complete from an implementation report alone. Completion
requires observed verification evidence.

Use test-first development for stable behavioral boundaries such as manifests,
process lifecycle, authentication, durable recovery, migrations, rollback, and
typed cross-process contracts. For visual composition and packaging glue, build a
narrow version and verify it through the lightest meaningful component,
integration, or target-platform test. Do not create low-value unit tests for
declarative configuration.

## Token and reporting discipline

Treat a goal's token allowance as a soft planning budget, not a reason to stop in
the middle of an edit. When the goal exposes token usage or the contract includes
a numeric planning estimate, use that number as the denominator: around 60 percent
consumption, summarize durable decisions and discard stale exploration context;
around 80 percent, finish the current recoverable slice and re-evaluate whether
the remaining scope still fits. Without a numeric denominator, take the same
context checkpoints after exploration and after the first material slice instead
of inventing percentages. Never weaken verification to stay under budget.

Report only the accepted milestone contract, material decisions or risks,
completed checkpoints, genuine blockers, and final evidence. Suppress routine
search narration, repeated status messages, and raw command output. Track total
goal tokens, elapsed time, accepted commits, and reviewer findings that required
rework; judge efficiency per accepted milestone rather than by agent utilization.

For a tracked milestone, write to GitHub only when claiming it, when a material
decision or external blocker changes the contract, and when posting final evidence
and closing it. Keep routine progress in local commits instead of status comments.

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
- Diagnose an expensive failure once and make one evidence-based correction. If
  the same failure repeats, do not spend tokens on an unchanged attempt.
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
- adversarial review has no unresolved critical or high-severity finding and no
  unresolved medium finding that the material-slice policy defines as blocking;
- acceptance criteria that claim target-platform behavior are proven on that
  platform rather than inferred;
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
configured Luna agents only for independent bounded tasks, default to one Luna at
a time, run adversarial Sol review after material slices and at the milestone gate,
and [do/do not] make local checkpoint commits.
Do not push, deploy, release, or perform destructive operations. Stop and report
only for a material decision or a blocker that cannot be resolved safely in scope.
```
