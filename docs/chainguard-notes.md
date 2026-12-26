# Chainguard Checks: what the docs say

Read on Dec 26, 2026, from the Markdown versions of the docs pages (add `.md` to a page URL).
Checks is in beta, so read these again before relying on them.

Pages read:

- Overview: https://www.chainguard.dev/docs/chainguard/checks
- Configuration reference: https://www.chainguard.dev/docs/chainguard/checks/configuration (last modified Dec 23, 2026)
- Stored secrets: https://www.chainguard.dev/docs/chainguard/checks/stored-secrets (Dec 22, 2026)
- Identities and trust: https://www.chainguard.dev/docs/chainguard/checks/identity-and-trust (Dec 23, 2026)
- Checks on GitHub: https://www.chainguard.dev/docs/chainguard/checks/github
- Troubleshooting: https://www.chainguard.dev/docs/chainguard/checks/troubleshooting
- FAQ: https://www.chainguard.dev/docs/chainguard/checks/faq (Dec 22, 2026)
- Getting started: https://www.chainguard.dev/docs/chainguard/checks/getting-started
- Run checks before you push: https://www.chainguard.dev/docs/chainguard/checks/run-checks
- Examples: https://www.chainguard.dev/docs/chainguard/checks/examples

All of our `.chainguard/ci/` files pass `chainctl checks validate .` (run offline), with the
optional parts both commented out and switched on.

## File layout

- Two layouts, never both: a single `.chainguard/ci.yaml`, or a `.chainguard/ci/` directory. *(configuration)*
- We use the directory layout. Each `.chainguard/ci/NAME.yaml` holds a group of checks, and `NAME` becomes
  part of the GitHub check name: `presubmit / crosscheck / ticket`. *(configuration, github)*
- Allowed in `.chainguard/ci/`: `NAME.yaml` check files, `env/NAME.yaml` (+ `.lock`), `resources/`,
  `services/NAME/`, `NAME.md` docs files, and `identities.yaml`. **Any other file there makes the whole
  configuration invalid.** Only the `.yaml` extension counts; `.yml` is refused. *(configuration)*
- Every file with checks needs `version: 1` and an `environment` key. In the directory layout a check
  can instead name a shared `env/NAME.yaml`. *(getting-started, configuration)*
- `NAME.md`: a check points to it with `docs: NAME.md`. It must sit directly in `.chainguard/ci/`, max
  1 MiB. Checks never reads it as configuration; the docs say the optional request agent reads it, not
  that it's shown on GitHub. `description` (max 1,024 characters) is the short text. Directory layout
  only. *(configuration, "Describe a check")*
- For PRs, Checks reads only files directly in `.chainguard/` and under `.chainguard/ci/`. *(run-checks)*

## Check file keys we use

| Key | What the docs say |
|-----|-------------------|
| `version` | Must be `1` |
| `environment.packages` | Wolfi package names. The VM starts with BusyBox and GNU tar only, so `bash` and `git` must be listed. Names often carry a version, such as `python-3.13` |
| `environment.vars` | Variables for every check. Quote numbers and `on`/`off` |
| `checks.NAME.cmd` | One command, no shell. A string is split on whitespace; `| & ; < > ( ) $ * ? [ ] { }` unquoted are refused |
| `checks.NAME.vars` | Variables for one check. Only here (not in `environment.vars`) can a value be a binding such as `"${{ context.github.pull_request.number }}"` |
| `checks.NAME.network.egress` | List of hostnames (lowercase, no scheme), `*.domain` wildcards, IPv4/CIDR, or `*`. Optional `:port`, one port per entry. No `network` key = no network |
| `checks.NAME.timeout` | Duration such as `10m`, `1h30m`. Default: none of its own; a whole run is capped at 2 hours |
| `checks.NAME.advisory` | `true` = reports its real result, never blocks the summary check |
| `checks.NAME.description`, `docs` | See above |
| `checks.NAME.identity` | Names one workload identity from `identities.yaml` |
| `checks.NAME.when` | `changed` (globs), `expr` (CEL), or `requested: true`. An empty `when` is invalid |
| `checks.NAME.workdir` | Defaults to the repository root, which is `/work` in the VM |

Package names: Wolfi's index has `python-3.13` and `python-3.14` (and `bash`, `git`, `gh`). There is no
package named `python-3`; it exists only as a name that the versioned packages provide. The docs only
show versioned names, so we use `python-3.13`.

## The VM and git

- Each check runs in a fresh microVM. Working directory is `/work`, the repository root. *(configuration)*
- For a PR, `HEAD` is a merge commit Checks creates and never pushes. **`HEAD^2` is the PR's own head**,
  and `CHAINGUARD_BASE_REVISION` is `HEAD^1`, the base. *(configuration, "Variables that Chainguard Checks sets")*
- `HEAD` is detached; no branches, no tags. **The `origin` remote points to the repository's URL on
  GitHub, without a credential.** *(configuration, "Git in a check's VM")*
- Checks does its own merge, stricter than git's: **if the PR and the base both changed the same file,
  even in different lines, the summary check fails with "Merge conflict with the base branch"** and
  nothing runs. *(troubleshooting)*
- Variables set: `PATH`, `HOME=/root`, `USER`, `TERM`, `CI=true`, the certificate variables,
  `CHAINGUARD_BASE_REVISION`, `CG_CPUS`, `CG_MEMORY_MIB`, `CG_DISK_MIB`, `CG_DEADLINE`. Not set: `TMPDIR`,
  `LANG`, `TZ`, any `GITHUB_*`. Our own variables must not start with `CHAINGUARD_` or `CG_`. *(configuration)*
- `/tmp` is in memory (about 2 GB by default). Default VM: 2 vCPUs, 8 GB, 14 GB disk. *(configuration)*
- Standard input is empty and there is no terminal. *(configuration, "How commands run")*
- HTTPS goes through a per-VM certificate authority; `SSL_CERT_FILE` points at the bundle, which
  Python's `urllib` reads. Never reachable: cloud metadata, loopback, private IP ranges. *(configuration)*

## Output

- `::error|warning|notice file=PATH,line=N::message`, also `endLine`, `col`, `endColumn`, `title`.
  `file` is relative to the repository root. Without `file`, the line shows in the output only. *(configuration)*
- `::sandbox-summary::` ... `::end-sandbox-summary::` adds Markdown. Cut at about 53 KiB. Links survive
  only if they point into the repository on GitHub. Only `<details>`, `<summary>`, `<br>` work as HTML. *(configuration)*
- These lines are read only when `::` starts the line, and only from the last 1 MiB of the log. Up to
  50 annotations per check. Annotations don't change pass or fail; the exit code does. *(configuration)*
- `::add-mask::value` hides a value in the log. *(configuration)*

## Stored secrets

- Declared in `.chainguard/ci/identities.yaml` under `secrets:`, with exactly one store (`gsm`, `asm` or
  `akv`) and `inject.http.host` + `inject.http.path`. *(stored-secrets)*
- A secret reaches a check only through an **identity**: the identity lists it under `secrets` and the
  store's audience under `audiences`, and the check names the identity with `identity:`. *(stored-secrets)*
- Google Secret Manager: `gsm.provider` (workload identity pool provider), `gsm.audience`
  (`https://iam.googleapis.com/` + provider), `gsm.secret` (`projects/P/secrets/NAME/versions/latest`).
  Store only the token: no `Bearer`, no JSON, no trailing newline. *(stored-secrets)*
- Sent only as `Authorization: Bearer <token>`, HTTPS, port 443, to one exact host and path. The path
  matches exactly, case included, ignoring the query string. No env var, no file, no Basic auth, no
  other header. The check sends no `Authorization` header itself. *(stored-secrets)*
- Path characters: letters, digits, `. _ ~ - /`. Token characters: letters, digits, `- . _ ~ + /`,
  optional trailing `=`. Max eight concurrent secret requests per check. *(stored-secrets)*
- The definition must be merged into the base branch before a check can use it. On the PR that adds
  it, the check can't get it. *(stored-secrets, identity-and-trust)*
- **By default a PR from a fork can use the secret**, before review. Limit it with `approval: required`,
  a `trust` section with a `ring`, or `allow` entries for `postsubmit`/`cron` only. *(stored-secrets)*

## Identities and trust

- Identity keys: `description`, `checks` (selectors `FILE.checks.CHECK`, here `crosscheck.checks.ticket`),
  `audiences`, `allow` (`run: presubmit` + `target_ref: refs/heads/main`), `secrets`, `approval`, `ring`,
  and provider blocks `gcp`, `aws`, `azure`, `chainguard`, `github`. Unknown keys are refused. *(identity-and-trust)*
- A `trust` section needs `groups`, `subrings` and `github_token`; then every identity needs a `ring`.
  PRs opened by accounts in the ring's groups get the identity without approval; others wait for an
  approval from someone with write access (not the author, not the last pusher). Pin user IDs. *(identity-and-trust)*
- GitHub identity: `github.sts.url: https://octo-sts.dev` and `github.sts.policy` (the name of
  `.github/chainguard/POLICY.sts.yaml` without `.sts.yaml`). The token is `GITHUB_TOKEN` (a sealed
  stand-in that works on requests to GitHub), lasts one hour, 100 write requests per check, PRs into the
  default branch only. Egress must list `api.github.com` (and `github.com` for git). **A check with a
  GitHub identity always waits for an approval of the latest commit, on every push.** An identity with
  `github` can't also have `gcp`, `aws` or `azure`. *(identity-and-trust)*
- Repository ID for the subject `chainguard:REPOSITORY_ID:IDENTITY`: `chainctl checks status OWNER/REPO#N -o json --parent ORG | jq -r .repository_id`. Assigned on the first run. *(identity-and-trust)*

## Other facts that matter to Master

- Runs on PR open, reopen and push. A new push cancels the previous run. *(github)*
- After a run passes, editing the PR title reruns it only if a `when.expr` skipped a check or the PR
  changes the Checks configuration. Editing the description never starts a run. So a ticket key added
  to the title later needs a push or **Re-run**. *(github)*
- A PR can't make its own existing checks advisory, or remove them. *(github)*
- A check that passes without printing annotations or a summary gets no GitHub check of its own. Ours
  always print a summary. *(github)*
- `chainctl checks validate .` checks the configuration offline; `chainctl checks explain` shows how
  it's read. *(run-checks)*

## The plan's open questions

| # | Question | Answer |
|---|----------|--------|
| 1 | Can a script read the PR title, body and number? | **Yes, through bindings in a check's `vars`:** `"${{ context.github.pull_request.number }}"`, and the same for `title`, `body`, `draft`, `labels` (JSON array), `head_ref`, `base_ref`, `html_url`, `author.login`. The binding must be the whole value. Body: as it was when the run started, max 65,536 bytes. Our checks bind `PR_NUMBER`. `config.py` has no setting for title or body yet. *(configuration, "Environment variables")* |
| 2 | Is `HEAD` always a two-parent merge, so `HEAD^2` is the PR head? | **Yes for PRs:** "Use `HEAD^2` for the pull request's own head commit, and `CHAINGUARD_BASE_REVISION`, which is `HEAD^1`." Runs after merging have no PR. The tree-match fallback stays harmless. *(configuration)* |
| 3 | Is `origin` set inside the VM? | **Yes:** "The `origin` remote points to your repository's URL on GitHub, without a credential." So `owner/repo` comes from `git remote get-url origin`, and `git fetch origin ...` works for a public repo with `github.com` in egress. *(configuration)* |
| 4 | Can a scripts folder live inside `.chainguard/`? | **Not inside `.chainguard/ci/`:** any file type not on the list makes the configuration invalid. A folder elsewhere in `.chainguard/` (such as `.chainguard/crosscheck/`) isn't covered clearly: PRs read only files directly in `.chainguard/` and under `.chainguard/ci/`, which suggests it would be ignored, but the docs don't say so. Kept in `tools/crosscheck/`. **Still open.** |
| 5 | Do judges add LLM / Jira secrets when they copy finalists into an unseen repo? | Not a docs question. **Still open.** Note: a check that names an identity fails on any PR until that identity is merged, so our `identity:` lines ship commented out. |
| 6 | Shared rate limit for unauthenticated `api.github.com` calls from the same runner IPs? | Not in the docs. The trust section has a `github_token` ring for a read-only GitHub token, but "during the beta, checks don't get this token". **Still open.** |
| 7 | A way to post a PR comment without per-push approval? | Not in the docs. Today a GitHub identity always waits for an approval. **Still open.** |

## Things the docs don't confirm

- Whether one identity can hold both `github` settings and `secrets`. The docs only rule out `github`
  with `gcp`/`aws`/`azure`. `chainctl checks validate` accepts the combination, but that doesn't prove
  it works at run time. It matters for `AGENT_GH: on`, because a check can name only one identity.
- Whether an advisory check that waits for an approval keeps the summary check pending.
- Whether several checks may point `docs:` at the same `.md` file. `validate` accepts it.
- Whether `python-3` (no version) resolves as a package. We use `python-3.13`.
