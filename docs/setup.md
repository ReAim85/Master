# Setting up Master in your repository

## The easy way: from your terminal

This is the recommended way to start. You need git and Python 3.10 or newer.

1. Get the code: `git clone https://github.com/ReAim85/Master ~/master`
2. Put the `master` command on your PATH: `~/master/master install`
3. Add your Gemini key: `master setup`. Paste it once. It stays on your computer, in
   `~/.config/master/config.json`, readable only by you.
4. Inside any repository: `master check 12` checks PR #12. `master check` checks your current branch,
   before you open a PR.

Your repository needs no copy of Master. Each check prints one line: **FAIL** is a real problem,
**WARN** is a heads-up, **PASS** means nothing was found. The command exits with 1 when something failed.

Good to know:

- `master setup --show` tells you where the settings are and whether a key is saved. Run `master setup`
  again to change the key.
- A key in `GEMINI_API_KEY` or `LLM_API_KEY` is used instead of the saved one.
- For a private repository, set `GITHUB_TOKEN` or log in with `gh`. Public repositories need nothing.
- `--raw` prints the full output of each check. `--allow-gh` lets the AI run read-only `gh` commands.
- Without a key, the git checks still run, and the AI parts say they're off.

## Run it on every PR (Chainguard Checks)

Master runs as a Chainguard Check. This page walks through adding it to a repository, step by step.
Only steps 1 to 3 are needed. Everything after that is optional.

What runs where:

| Check | Needs | Blocks merge? |
|-------|-------|---------------|
| `ticket` | ticket key in the PR title, a ticket source, an LLM | yes |
| `cross-pr` | git only | no (advisory) |
| `regression` | git; an LLM to judge intent | yes |
| `comment` (off by default) | a GitHub identity, an approval on every push | no (advisory) |

## Before you start

Chainguard Checks must be on for your GitHub account, with the Chainguard App installed on the repository.
Follow the [Checks quick start](https://www.chainguard.dev/docs/chainguard/checks/getting-started): install
`chainctl`, then run `chainctl develop init` in a clone of your repository.

Your repository must not have a `.chainguard/ci.yaml` file. Master uses the folder layout
(`.chainguard/ci/`), and a repository can't use both. If you have one, move its checks into a file
in `.chainguard/ci/` (for example `.chainguard/ci/ci.yaml`).

## 1. Copy the files

From this repository, copy into yours, keeping the paths:

```
.chainguard/ci/crosscheck.yaml     the checks
.chainguard/ci/crosscheck.md       what each check does
tools/crosscheck/                  the script (Python standard library only, nothing to install)
tickets/                           only if you use TICKET_SOURCE: file
```

Don't copy `.chainguard/ci/identities.yaml` yet. You only need it for step 4.

Only `.yaml`, `.lock` and `.md` files (and a few named folders) may sit in `.chainguard/ci/`. Any other
file there makes the whole configuration invalid. That's why the script lives in `tools/crosscheck/`.

## 2. Edit the vars

Open `.chainguard/ci/crosscheck.yaml` and edit the `vars` block:

| Setting | What to put there |
|---------|-------------------|
| `LLM_BASE_URL` | Your OpenAI-compatible endpoint, without `/chat/completions`. Default: Gemini, `https://generativelanguage.googleapis.com/v1beta/openai` |
| `LLM_MODEL` | The model name. Default: `gemini-3.6-flash` |
| `TICKET_SOURCE` | `file` (Markdown files in `tickets/`), `jira`, `github` (GitHub Issues) or `none` |
| `TICKET_PATTERN` | Regex for the ticket key in the PR title. Default `[A-Z][A-Z0-9]+-\d+` (matches `PROJ-45`) |
| `AGENT_MODE` | `tools` (the AI can look things up), `text` (for models weak at tool calling) or `off` (one fixed prompt) |
| `AGENT_MAX_STEPS` | Most lookups the AI may make per question. Default `10` |
| `AGENT_GH` | `off`. See step 7 |

Values that look like numbers or `on`/`off` must be in quotes, such as `AGENT_MAX_STEPS: "10"`.

With `TICKET_SOURCE: file`, each ticket is `tickets/<KEY>.md`, such as `tickets/PROJ-45.md`. Put the
summary, the description and the acceptance criteria in it as plain Markdown.

By default a PR title with no ticket key only warns. To make it fail the `ticket` check, add
`NO_TICKET_KEY_MODE: fail` to `vars` (or `skip` to say nothing).

Each check lists only the hosts it needs under `network.egress`. If you add a provider or Jira, add its
host to the checks that call it (`ticket` and `regression`).

## 3. Open a pull request

Commit the files on a branch and open a PR. Checks reads the configuration from the PR itself, so this
first PR already runs the checks. They show on GitHub as `presubmit / crosscheck / ticket`,
`presubmit / crosscheck / cross-pr` and `presubmit / crosscheck / regression`.

To catch mistakes before you push, run `chainctl checks validate .` in the repository. It needs no
network and no account.

Until you add the LLM key (step 4), the `cross-pr` check runs in full, and the LLM parts of `ticket` and
`regression` warn that the LLM call was refused. They don't fail. To run with no LLM at all, delete
`LLM_BASE_URL` and `LLM_MODEL`; the LLM parts then say "skipped: no LLM configured".

## 4. Add the LLM key (stored secret)

Inside Checks, the key never enters the check's VM. It stays in your own secret manager (Google Secret
Manager, AWS Secrets Manager or Azure Key Vault). Checks adds it as an `Authorization: Bearer <key>`
header to HTTPS requests for one exact host and path. The script sends no auth header itself.

For Gemini that's host `generativelanguage.googleapis.com`, path `/v1beta/openai/chat/completions`.

The steps below use Google Secret Manager. For AWS or Azure, use the `asm` or `akv` block from the
[stored secrets page](https://www.chainguard.dev/docs/chainguard/checks/stored-secrets) instead of `gsm`.
The rest is the same.

1. **Get a Gemini API key** in Google AI Studio.
2. **Store it** in Google Secret Manager. Save only the key: no `Bearer`, no JSON, no trailing newline.

   ```sh
   printf '%s' "$GEMINI_KEY" | gcloud secrets create gemini-api-key --project=PROJECT --data-file=-
   ```

3. **Find your repository ID.** Checks assigns it when it first runs on the repository (step 3 did that).

   ```sh
   chainctl checks status OWNER/REPO#PR_NUMBER -o json --parent ORGANIZATION | jq -r .repository_id
   ```

4. **Let Checks read the secret.** In a Google Cloud workload identity pool, add an OIDC provider with
   issuer `https://issuer.enforce.dev` and attribute mapping `google.subject=assertion.sub`. Add the
   attribute condition `assertion.sub.startsWith('chainguard:REPOSITORY_ID:')` so other repositories'
   tokens are refused. Use a pool just for secrets. Then grant access to this one identity only:

   ```sh
   gcloud secrets add-iam-policy-binding gemini-api-key \
     --project=PROJECT \
     --role=roles/secretmanager.secretAccessor \
     --member="principal://iam.googleapis.com/projects/PROJECT_NUMBER/locations/global/workloadIdentityPools/POOL/subject/chainguard:REPOSITORY_ID:crosscheck-llm"
   ```

5. **Copy and edit `.chainguard/ci/identities.yaml`.** Replace every example value:
   - `provider`: `projects/PROJECT_NUMBER/locations/global/workloadIdentityPools/POOL/providers/PROVIDER`
   - `audience` (and the same value under the identity's `audiences`): `https://iam.googleapis.com/` followed by the `provider` value
   - `secret`: `projects/PROJECT/secrets/gemini-api-key/versions/latest`
   - `target_ref`: your default branch, such as `refs/heads/main`
   - the `trust` group: your GitHub login and its numeric ID (`gh api /users/YOUR-LOGIN --jq .id`)

   The `trust` section decides who gets the key without an approval. With it, PRs you open use the key
   right away, and anyone else's PR waits until someone with write access approves the latest commit.
   Without it, any open PR, including one from a fork, could send requests to Gemini with your key.
   To trust a whole team, use a `team` or `org` group instead of `user`.

6. **Run `chainctl checks validate .`, then merge `identities.yaml`** into your default branch on its own.
   Checks reads identities from the base branch, so a check can't use one until it's merged.
7. **Turn it on.** In a new PR, uncomment `identity: crosscheck-llm` on the `ticket` and `regression`
   checks in `crosscheck.yaml`.

If the LLM answers as if no key was sent (401), check the host, path and port. If you get a 503 that
says `could not resolve a credential`, check the cloud permissions, subject, audience and secret name.

## 5. Optional: Jira

Jira's normal API tokens use Basic auth, which stored secrets can't send. Use a **service account**
instead. Its API token works as a Bearer token, but only through `api.atlassian.com`.

1. In `admin.atlassian.com`, create a service account with read access to the project, and an API
   token for it with the `read:jira-work` scope.
2. Find your cloud ID: in `admin.atlassian.com`, it's the string after `/s/` in the URL. Don't use the
   organization ID.
3. Store the token in your secret manager, as in step 4, and grant `crosscheck-llm` access to it.
4. In `identities.yaml`, uncomment the `jira-token` secret, put your cloud ID in its `path`
   (`/ex/jira/<cloudId>/rest/api/3/search/jql`), and add `jira-token` to the identity's `secrets`.
   Master always calls this one search path and puts the ticket key in the query string, because a
   stored secret matches one exact path.
5. In `crosscheck.yaml`, set `TICKET_SOURCE: jira` and `JIRA_CLOUD_ID`, and uncomment
   `api.atlassian.com:443` in the egress of `ticket` and `regression`. Optional: `JIRA_SITE`
   (such as `your-team.atlassian.net`, only for links) and `JIRA_AC_FIELD` (a custom field ID that holds
   acceptance criteria; the description is used if empty).

## 6. Optional: a fallback LLM

If the main provider can't be reached within `LLM_CONNECT_TIMEOUT` seconds (default 10), or answers with
a server error, the same request goes to the fallback. The summary says which one answered.

- **A second Gemini model:** set `LLM_FALLBACK_BASE_URL` to the same Gemini URL and
  `LLM_FALLBACK_MODEL` to the other model. Same key, same stored secret, nothing else to add.
- **DeepSeek:** set `LLM_FALLBACK_BASE_URL: https://api.deepseek.com` and `LLM_FALLBACK_MODEL: deepseek-chat`.
  Add a second secret for host `api.deepseek.com`, path `/chat/completions`, add it to the
  identity's `secrets`, and add `api.deepseek.com:443` to the egress of `ticket` and `regression`.
- **Qwen on a GPU machine, through ngrok:** run the model with Ollama (OpenAI-style API at
  `http://localhost:11434/v1`). Give it a fixed public address with an ngrok static domain:
  `ngrok http 11434 --url your-name.ngrok.app --traffic-policy-file policy.yml`. Ollama has no
  password, so the traffic policy must reject requests without your key:

  ```yaml
  on_http_request:
    - expressions:
        - "!('authorization' in req.headers) || req.headers['authorization'][0] != 'Bearer YOUR_LONG_RANDOM_KEY'"
      actions:
        - type: custom-response
          config:
            status_code: 401
            content: Unauthorized
  ```

  Store `YOUR_LONG_RANDOM_KEY` as a secret for host `your-name.ngrok.app`, path `/v1/chat/completions`,
  and add `your-name.ngrok.app:443` to egress. Use `LLM_BASE_URL: https://your-name.ngrok.app/v1` and your
  Qwen model's name. Checks can't reach `localhost` or private IPs, and a sleeping machine can't answer,
  so keep a hosted fallback configured.

Other LLM settings: `LLM_TIMEOUT` (seconds per call, default 60), `LLM_MAX_INPUT_CHARS` (diff size sent,
default 60000), `LLM_JSON_MODE` (`"true"` sends `response_format: json_object`; leave off unless your
provider supports it).

## 7. Optional: the read-only `gh` tool

The AI always has a `github` tool that works without a login. For more (review comments, linked
issues, check results, search), it can also get a `gh` tool that runs read-only GitHub CLI commands on
this repository only. It's off by default, and offered only when `gh` is logged in, you said yes, and
the repository is known.

On PRs (inside Checks):

1. Set `AGENT_GH: "on"` in `vars`, merged into the default branch. That's your yes.
2. Add `gh` to `packages`. `api.github.com:443` is already in the egress of `ticket` and `regression`.
3. Give those checks a GitHub identity with **read** permissions only (contents, pull requests, issues,
   checks), through Octo STS. A check can name only one identity, so the GitHub settings go on
   `crosscheck-llm` itself (see step 8 for the Octo STS parts).
4. **Caveat:** a check with a GitHub identity always waits until someone other than the author approves
   each push. Working alone, keep `AGENT_GH` off.

If `gh` isn't logged in at run time, the tool isn't offered and the summary says "gh skipped: not
logged in".

## 8. Optional: the PR comment

The main output is each check's summary and annotations. The `comment` check also posts all findings as
one PR comment and edits it on each push.

1. Install [Octo STS](https://www.chainguard.dev/docs/open-source/octo-sts/) on the repository.
2. Add the trust policy `.github/chainguard/crosscheck-comment.sts.yaml`, with your repository ID:

   ```yaml
   issuer: https://issuer.enforce.dev
   subject: chainguard:REPOSITORY_ID:crosscheck-comment
   permissions:
     pull_requests: write
   ```

3. Uncomment the `crosscheck-comment` identity in `identities.yaml`. Merge both files into the default
   branch.
4. In a new PR, uncomment the `comment` check in `crosscheck.yaml`.

The token reaches the check as `GITHUB_TOKEN`, lasts one hour, and allows up to 100 write requests. It
works only on PRs into the default branch. The comment check never runs the AI, because it holds a
GitHub token.

**Caveat:** the check waits until someone with write access, other than the PR's author and the last
pusher, approves the latest commit, and again after every push. Working alone, that means no comment
unless a second account approves.

## Running it locally

From a clone, check out a PR branch and run one check:

```sh
python3 tools/crosscheck/main.py cross-pr
python3 tools/crosscheck/main.py ticket
```

Commands: `ticket`, `cross-pr`, `undo`, `conflicts`, `order`, `regression`, `comment`, `facts`.
Results print the same way as in Checks: progress first, then annotations and the summary.

Outside Checks there's no stored secret, so pass keys and overrides as environment variables:

| Variable | Use |
|----------|-----|
| `LLM_API_KEY` | Sent as `Authorization: Bearer` to `LLM_BASE_URL` (and to the fallback when it's the same URL) |
| `LLM_FALLBACK_API_KEY` | Key for a fallback on another provider |
| `JIRA_API_TOKEN` | Jira service account token |
| `GITHUB_TOKEN` | Optional. Public repositories need none; a token raises GitHub's rate limit |
| `BASE_REVISION` | The base commit to compare against. Default: `origin/HEAD`, else `origin/main`, `origin/master`, `main`, `master` |
| `PR_HEAD` | The PR's own head commit. Default: `HEAD^2` if `HEAD` is a merge, else the open PR whose merge with the base matches `HEAD`, else `HEAD` |
| `PR_NUMBER` | The PR under test, when it can't be found from the open PR list |
| `GITHUB_REPO` | `OWNER/REPO`. Default: read from `git remote get-url origin` |

The LLM and ticket settings from step 2 are read from the environment too, such as
`LLM_BASE_URL=... LLM_MODEL=... TICKET_SOURCE=file`.

The `gh` tool, locally: if `gh` is logged in and you run in a terminal, Master asks once before the
first `gh` call: `Let the AI run read-only gh commands on OWNER/REPO for this run? [y/N]`. Only `y`
turns it on, for that run. `--allow-gh` skips the question, such as
`python3 tools/crosscheck/main.py ticket --allow-gh`. With no keyboard (a hook, piped input), it never
asks and uses `AGENT_GH` or `--allow-gh`, otherwise it stays off.

## With nothing configured

With no `LLM_BASE_URL`/`LLM_MODEL` and no secrets, Master still passes cleanly and does something useful:

- `cross-pr` (undo, future conflict, merge order) runs with plain git.
- The LLM parts of `ticket` and `regression` say "skipped: no LLM configured".
- Master never fails because of its own problems: an unreachable LLM, ticket source or GitHub API gives
  a warning and the check passes.

With the LLM settings left in but no key stored yet, it's the same, except the LLM parts warn that
the LLM call was refused.

Nothing fails on its own: a PR title with no ticket key only warns unless you set `NO_TICKET_KEY_MODE: fail`
(step 2).

## All settings

Every setting is an environment variable: a `vars` entry in Checks, or the shell locally.

| Setting | Default | Meaning |
|---------|---------|---------|
| `LLM_BASE_URL`, `LLM_MODEL` | empty | Main LLM. Both empty = no LLM |
| `LLM_API_KEY` | empty | Key, only outside Checks |
| `LLM_TIMEOUT` | `60` | Seconds per LLM call |
| `LLM_MAX_INPUT_CHARS` | `60000` | Most diff characters sent to the LLM |
| `LLM_JSON_MODE` | `false` | Send `response_format: json_object` |
| `LLM_FALLBACK_BASE_URL`, `LLM_FALLBACK_MODEL` | empty | Fallback LLM |
| `LLM_FALLBACK_API_KEY` | empty | Fallback key, only outside Checks |
| `LLM_CONNECT_TIMEOUT` | `10` | Seconds before switching to the fallback |
| `AGENT_MODE` | `tools` | `tools`, `text` or `off` |
| `AGENT_MAX_STEPS` | `10` | Most tool calls per question |
| `AGENT_MAX_SECONDS` | `180` | Time limit per question |
| `AGENT_MIN_CONFIDENCE` | `0.7` | Below this, a verdict only warns |
| `AGENT_LOG_CHARS` | `200000` | Most characters of AI log printed per run |
| `AGENT_GH` | `off` | `on` allows the read-only `gh` tool |
| `TOOL_OUTPUT_CHARS` | `8000` | Most characters per tool result |
| `TOOL_TIMEOUT` | `20` | Seconds per tool command |
| `TICKET_SOURCE` | `none` | `jira`, `github`, `file` or `none` |
| `TICKET_PATTERN` | `[A-Z][A-Z0-9]+-\d+` | Ticket key regex |
| `TICKET_DIR` | `tickets` | Folder for `TICKET_SOURCE: file` |
| `JIRA_CLOUD_ID` | empty | Jira cloud ID |
| `JIRA_SITE` | empty | Jira site, only for links |
| `JIRA_AC_FIELD` | empty | Custom field with acceptance criteria |
| `JIRA_API_TOKEN` | empty | Jira token, only outside Checks |
| `TICKET_CHECK_MODE` | `fail` | `fail` or `warn` when the ticket isn't done |
| `NO_TICKET_KEY_MODE` | `warn` | `fail`, `warn` or `skip` when the PR title has no ticket key |
| `REGRESSION_MODE` | `fail` | `fail` or `warn` when a regression wasn't meant |
| `MAX_OPEN_PRS` | `30` | Newest open PRs compared |
| `SKIP_DRAFTS` | `true` | Leave draft PRs out of the comparison |
| `TRIVIAL_LINES_EXTRA` | empty | More regexes for lines that never count, comma-separated |
| `DIFF_EXCLUDE` | lock files, minified and generated files, images | Files left out of diffs, comma-separated globs (replaces the default list) |
| `COMMIT_PREFIXES` | `fix`, `bugfix`, `feat`, `feature`, `patch`, `hotfix` | Extra prefixes, such as `chore=skip,perf=patch` |
| `MIN_BLOCK_LINES` | `2` | Smallest block of non-trivial lines the regression check counts |
| `GITHUB_REPO` | from `origin` | `OWNER/REPO` |
| `GITHUB_TOKEN` | empty | Optional GitHub token |
| `GITHUB_API_URL` | `https://api.github.com` | GitHub API base |
| `BASE_REVISION` | `$CHAINGUARD_BASE_REVISION` | Base commit |
| `PR_HEAD` | `HEAD^2`, else found by tree match | The PR's head commit |
| `PR_NUMBER` | `0` | The PR under test (set in `crosscheck.yaml` from the PR) |
| `MASTER_CACHE_DIR` | a temp folder | Where the open PR list is cached |
