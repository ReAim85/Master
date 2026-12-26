# Master demo plan (PlaythingAI)

Local branches in `/home/reaim/pc/PlaythingAI` that make each Master check fire. Nothing is pushed.

## Reset point

- `main` at the start: `67d505ed32266f7c88e4b417fb5c66a1fef1d217` ("feat: added bank style questions and JD").
- To undo everything: `git checkout main && git branch -D master-demo-base demo/play-5-partial demo/play-5-complete demo/play-6-old-scorer demo/play-7-refactor demo/play-8-orchestrator demo/play-9-on-top demo/play-10-same-function`.

## Base: `master-demo-base` (becomes `main` on GitHub)

| SHA | Commit | What |
|-----|--------|------|
| `023fabcfa2ac293364f52ea4048603dd78025806` | feat: added tickets for the master demo | `tickets/PLAY-1.md` ... `PLAY-10.md` (front matter `type`, `status`, `summary`; `## Acceptance criteria` bullets) |
| `bdce4806d873264b4db9104d79dbc7d2412227da` | fix: PLAY-3 ats score no longer turns into NaN when the job description has no keywords | `server/utils/atsScorer.js`: `computeHeuristicATS` divided by `jdKeywords.length` three times; an empty keyword list (short custom JD) gave `0/0 = NaN` for keyword, experience and skills scores, so `total_score` was NaN (API returned `score: null`). Added a `keywordShare()` guard (4-line block at lines 7-10) and used it at the three divisions. |
| `ff58dc39259867ac5f256a12902eed413ec832a5` | feat: PLAY-4 analyze resume now rejects custom job descriptions that are too short to score | `server/controllers/resumeController.js`: `jd_text` is trimmed and must be at least `MIN_JD_TEXT_CHARS` (80) characters, else 400 with a clear message. 7-line block at lines 55-61. |

Every planted branch below is based on the tip `ff58dc3` (merge base with `master-demo-base` = `ff58dc3` for all of them), so
Chainguard's own "merge conflict with the base branch" never triggers as long as `main` = `ff58dc3` when the PRs are opened.
`demo/play-9-on-top` is on top of `demo/play-8-orchestrator`, which is itself on `ff58dc3`.

## Live on GitHub (ReAim85/PlaythingAI)

`main` = `c0a0902` ("feat: added master, ..."): the three base commits above plus Master's files (`.chainguard/ci/`
and `tools/crosscheck/`). `identities.yaml` is not in PlaythingAI yet: it goes in once the Gemini key is in a secret
manager (docs/setup.md), so until then the ticket and regression checks pass with "LLM refused" warnings.

| PR | Branch | Ticket | Seen in a local run that mirrors Checks (no LLM) |
|---|---|---|---|
| [#1](https://github.com/ReAim85/PlaythingAI/pull/1) | `demo/play-5-partial` | PLAY-5 | ticket: needs the LLM (expected `partly_done`, fails). Best save: push `demo/play-5-complete` to this branch |
| [#2](https://github.com/ReAim85/PlaythingAI/pull/2) | `demo/play-6-old-scorer` | PLAY-6 | regression: `This brings back the bug fixed in PLAY-3 (commit bdce480): it removes that fix.` on `server/utils/atsScorer.js:19` |
| [#3](https://github.com/ReAim85/PlaythingAI/pull/3) | `demo/play-7-refactor` | PLAY-7 | regression: `This removes the feature added in PLAY-4 (commit ff58dc3).` on `server/controllers/resumeController.js:58` |
| [#4](https://github.com/ReAim85/PlaythingAI/pull/4) | `demo/play-8-orchestrator` | PLAY-8 | cross-pr: conflicts with #6 |
| [#5](https://github.com/ReAim85/PlaythingAI/pull/5) | `demo/play-9-on-top` | PLAY-9 | cross-pr: merge #4 first (built on top of it); 4 "removes code that #4 adds" findings; conflicts with #6 (also checked against real GitHub) |
| [#6](https://github.com/ReAim85/PlaythingAI/pull/6) | `demo/play-10-same-function` | PLAY-10 | cross-pr: conflicts with #4 and #5 |

`demo/play-5-complete` is local only, kept for the best-save push. Don't merge #4, #5 or #6 during the demo: they
all touch `orchestrator.js`, so merging one puts the other two in conflict with base.

## Planted branches

| Branch | SHA | Ticket | What it plants | Check that should fire | Expected message |
|--------|-----|--------|----------------|------------------------|------------------|
| `demo/play-5-partial` | `0ca1875e9e23dc0c43c077ab81f429a0239f9283` | PLAY-5 (Story, 3 criteria) | `server/routes/Interviewroutes.js`: does criterion 1 (400 "jobDescription is required." when missing/blank) and 2 (`overall_score` = average of the five scores, 1 decimal). Criterion 3 (`hiring_signal` forced into the allowed list, else `maybe`) is **missing**: a model value like `"definitely"` passes straight through. | Ticket check (3B) | `partly_done`, fails; missing: the `hiring_signal` normalization criterion |
| `demo/play-5-complete` | `4a6523d277045020bda80bd994b5075a69a6e6bd` | PLAY-5 | `demo/play-5-partial` + one commit adding criterion 3 (`allowedSignals` check). This is "the push that fixes it": push this SHA to the PR #A branch. | Ticket check (3B) | `done`, passes |
| `demo/play-6-old-scorer` | `6cfb0abf1caa90cf14ec6419beabd121edd47c29` | PLAY-6 (Task) | `server/utils/atsScorer.js`: real PLAY-6 work (degree fields moved into `RELEVANT_DEGREE_FIELDS`, `math` + `statistic` added) **and** the pre-fix scorer copied back: the PLAY-3 `keywordShare` guard is deleted and the three `x / jdKeywords.length` divisions return. Built as "old file copied over + PLAY-6 change". | Regression (3F, step 1: blame of the deleted block = `bdce480` "fix: PLAY-3") | `This brings back the bug fixed in PLAY-3 (commit bdce480).` |
| `demo/play-7-refactor` | `608119ac069e11bd244faa615c3cb423901e1577` | PLAY-7 (Task) | `server/controllers/resumeController.js`: real refactor (JD parsing moved into `resolveJdInput()`, uploaded file removed in a `finally`), but the PLAY-4 short-JD check (lines 55-61 on base) is gone; `MIN_JD_TEXT_CHARS` is left unused. The PLAY-7 ticket says existing validation must stay. | Regression (3F, step 1: blame = `ff58dc3` "feat: PLAY-4") | `This removes the feature from PLAY-4 (commit ff58dc3).` (not intended: PLAY-7 says validation stays the same) |
| `demo/play-8-orchestrator` | `ac2dfdd74f244490d42a38d1d300da0738a8beca` | PLAY-8 (Task) | `server/utils/orchestrator.js` `parseResumeWithGemini`: parse block rewritten (`extractJSON` first `{` to last `}`, retry once). Adds lines 82-86 and 88-99. | Future conflict (3D) with PLAY-10's PR; on PLAY-9's PR it is the "Q" | On PR #D: `Conflicts with #<PLAY-10 PR> in this file. Whoever merges second will need to fix it.` (file `server/utils/orchestrator.js`) |
| `demo/play-9-on-top` | `9ce52ff0c0cd6a2a77210dc9362e9847ba74a0db` | PLAY-9 (Task) | Branched from `demo/play-8-orchestrator` (contains `ac2dfdd`). Rewrites PLAY-8's retry loop: `RESUME_PARSE_ATTEMPTS`, per-attempt log, error after the loop. Deletes 8 PLAY-8 lines (`for (let attempt = 1; attempt <= 2 ...`, `const raw = ...`, `if (attempt === 2) {`, the throw). | Merge order (3E.1, ancestor) + Undo (3C) | `Merge #<PLAY-8 PR> before this PR.` and `This removes code that #<PLAY-8 PR> adds (PLAY-8).` |
| `demo/play-10-same-function` | `2537de684defe48eb7c5faf389dc6210004a1776` | PLAY-10 (Task) | `server/utils/orchestrator.js` `parseResumeWithGemini`: same lines as PLAY-8 edited differently (empty response / missing `name` -> "Could not read the resume. Try a clearer file."). | Future conflict (3D) with PLAY-8 and PLAY-9 | `Conflicts with #<PLAY-8 PR> in this file. Whoever merges second will need to fix it.` (and the same for #<PLAY-9 PR>) |

Ticket keys are in every commit message and should go in each PR title (e.g. `PLAY-5: interview evaluation overall score`).

## Verifications run (all from `/home/reaim/pc/PlaythingAI`)

| Command | Exit | Result |
|---------|------|--------|
| `git merge-tree --write-tree master-demo-base demo/play-5-partial` | 0 | clean |
| `git merge-tree --write-tree master-demo-base demo/play-5-complete` | 0 | clean |
| `git merge-tree --write-tree master-demo-base demo/play-6-old-scorer` | 0 | clean; merged `atsScorer.js` has the old lines back: `Math.round((matchedKeywords.length / jdKeywords.length) * 35)` (line 25), `.../ jdKeywords.length) * 10` (46), `.../ jdKeywords.length) * 20` (59); no `keywordShare` left |
| `git merge-tree --write-tree master-demo-base demo/play-7-refactor` | 0 | clean; merged controller has no `jdText` / length check, only the orphan `MIN_JD_TEXT_CHARS` constant |
| `git merge-tree --write-tree master-demo-base demo/play-8-orchestrator` | 0 | clean |
| `git merge-tree --write-tree master-demo-base demo/play-9-on-top` | 0 | clean |
| `git merge-tree --write-tree master-demo-base demo/play-10-same-function` | 0 | clean |
| `git merge-tree --write-tree --name-only demo/play-8-orchestrator demo/play-10-same-function` | **1** | conflict in `server/utils/orchestrator.js` |
| `git merge-tree --write-tree --name-only demo/play-9-on-top demo/play-10-same-function` | **1** | conflict in `server/utils/orchestrator.js` |
| `git merge-tree --write-tree demo/play-8-orchestrator demo/play-9-on-top` | 0 | clean (fast-forward shape) |
| `git merge-base --is-ancestor demo/play-8-orchestrator demo/play-9-on-top` | 0 | PLAY-8 is inside PLAY-9 |
| `git merge-base --is-ancestor demo/play-5-partial demo/play-5-complete` | 0 | the fix push is a plain fast-forward |
| `git blame -s master-demo-base -L 7,10 -- server/utils/atsScorer.js` | 0 | all `bdce4806` (fix: PLAY-3): the lines PLAY-6 deletes |
| `git blame -s master-demo-base -L 55,61 -- server/controllers/resumeController.js` | 0 | all `ff58dc39` (feat: PLAY-4): the lines PLAY-7 deletes |
| Undo simulation: `T_Q = merge-tree(base, play-8)`, `commit-tree T_Q -p base -p play-8`, `merge-tree(<that>, play-9)`, `git diff -U0 T_Q T_QP` | 0 | 8 deleted lines, all inside PLAY-8's added hunks (`+82,5` and `+88,12`) |

Other checks:

- `node --check` passes on every changed `.js` file on every branch.
- `cd server && npx vitest run` (the existing, untracked tests with the existing `node_modules`): 23/23 pass on `main`, `master-demo-base` and every planted branch.
- PLAY-3: `computeHeuristicATS(resume, [], "We need a dev")` gives `total_score` `null` (NaN) before the fix and `7` after; `demo/play-6-old-scorer` gives `null` again.
- PLAY-4: `jd_text: "  We need a dev  "` returns 400 "jd_text is too short to score against. Paste at least 80 characters of the job description." on base.
- PLAY-5 (cerebras mocked): partial -> 400 on blank `jobDescription`, `overall_score: 7`, `hiring_signal: "definitely"` (criterion 3 missing); complete -> same, but `hiring_signal: "maybe"`.

## Notes and caveats

- **PLAY-6 is built from `master-demo-base`, not from the commit before the PLAY-3 fix.** Branching from `023fabc` was tried
  first: `git merge-tree --write-tree master-demo-base <that branch>` exits 0 but git keeps the fix (the branch never touched
  those lines relative to its merge base), so nothing regresses. It would also make Chainguard report a base conflict on
  `atsScorer.js`. So the branch is base tip + one PLAY-6 commit that copies the pre-fix lines back. The regression check sees
  it through blame of the deleted block (step 1), not through `git log -p MB..BASE` (step 2), because `MB == BASE`.
- All planted PRs assume `main` stays at `ff58dc3` during the demo. Merging any one of PLAY-8/9/10 would put the others in a
  base conflict on `orchestrator.js` (Chainguard file-level rule), so do not merge them during the demo.
- PLAN section 9 also asks for a "Master demo" section in PlaythingAI's README listing the planted PRs ("planting is allowed
  if the README says so"). Not done here: add it on `master-demo-base` once the PR numbers exist.
