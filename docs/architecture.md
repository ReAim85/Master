# Master: architecture

How the code is split, and the interface each module offers. Every module is Python standard library only
(`urllib`, `json`, `subprocess`, `re`, `dataclasses`, `fnmatch`, `tempfile`), Python 3.10+.

Run as: `python3 tools/crosscheck/main.py <command>`. `main.py` puts its own folder on `sys.path`, so modules import
each other by plain name (`import gitfacts`, `from tickets import find_key`).

```
tools/crosscheck/
  main.py          commands: ticket | cross-pr | undo | conflicts | order | regression | comment | facts
  config.py        Config + load(): every setting, from env vars                      (done)
  report.py        Reporter: progress now, annotations + summary printed last           (done)
  gitfacts.py      git helpers, open PR list, trial merges, diffs, Facts
  crosspr.py       checks 2-4: undo, future conflict, merge order
  llm.py           OpenAI-compatible chat client, fallback provider, JSON parsing
  tools.py         the agent's read-only tools + safety layer
  agent.py         the tool loop, limits, verdict checks, text mode, off mode
  tickets/         __init__.py (find_key, fetch, Ticket), jira.py, github.py, file.py
  ticketcheck.py   check 1
  regression.py    check 5
  comment.py       optional PR comment
  prompts/         agent_system.txt, ticket.txt, intent.txt, text_mode.txt
tests/             unittest; `python3 -m unittest discover -s tests -t .`
```

## Shared rules

- **Never fail on our own errors.** An exception inside a check, an LLM that is down, a ticket that can't be
  fetched: report a `warning` and exit 0. Only a real finding (`reporter.error`) fails a check.
- **Anything about someone else's PR only warns** (`reporter.warning`), never `error`.
- All git calls go through `gitfacts.git()`: a list of arguments, `shell=False`, a clean environment
  (`PATH`, `HOME`, `LANG`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_TERMINAL_PROMPT=0`),
  and `--no-ext-diff --no-textconv --no-color` on every diff/log/show.
- File paths in annotations are relative to the repo root.

## `config.py` (done)

`config.load() -> Config`. Fields are documented in the file. `cfg.has_llm()` is true when `LLM_BASE_URL` and
`LLM_MODEL` are set. `cfg.trivial_res()` gives the compiled trivial-line patterns.

## `report.py` (done)

```python
r = Reporter("cross-pr")
r.log("progress line")                   # printed now
r.agent_log(text, cfg.agent_log_chars)   # printed now, capped for the whole run
r.error/warning/notice(msg, file="", line=0, end_line=0)   # held back
r.section(markdown); r.set_verdict("one line")              # held back
code = r.finish()                        # prints annotations (max 50, errors first) then the summary; 1 if any error
```

## `gitfacts.py`

```python
def git(args: list[str], check: bool = True, input: str | None = None, timeout: int = 120) -> str
def git_ok(args: list[str]) -> bool                     # exit code 0?
def rev(ref: str) -> str | None                          # full SHA of a commit, or None
def repo_root() -> str
def repo_slug(cfg) -> str | None                         # "OWNER/REPO": cfg.github_repo, else parsed from origin URL

@dataclass
class PullRequest:
    number: int; title: str; body: str; draft: bool; base_ref: str; head_sha: str
    head_ref: str; author: str; labels: list[str]; url: str
    @property
    def ref(self) -> str: return f"refs/pr/{self.number}"   # local ref after fetch_pr_refs()

def fetch_pr_refs(reporter) -> bool                      # git fetch origin '+refs/pull/*/head:refs/pr/*'
def open_prs(cfg, reporter) -> list[PullRequest] | None  # ONE GitHub API call per run, cached on disk; None = unavailable

def merge_base(a: str, b: str) -> str | None
def is_ancestor(a: str, b: str) -> bool

@dataclass
class MergeResult:
    tree: str                 # tree OID (contains conflict markers when not clean)
    clean: bool
    conflict_files: list[str]

def merge_tree(a: str, b: str) -> MergeResult            # git merge-tree --write-tree; nothing touches the work tree
def commit_tree(tree: str, parents: list[str], message: str = "master trial merge") -> str

@dataclass
class Hunk:
    path: str                 # new path ("" if the file was deleted: then old_path is set)
    old_path: str
    old_start: int; old_count: int
    new_start: int; new_count: int
    removed: list[str]        # lines without the leading "-"
    added: list[str]          # lines without the leading "+"

def diff_hunks(a: str, b: str, paths: list[str] | None = None, exclude: list[str] | None = None) -> list[Hunk]  # -U0
def diff_text(a: str, b: str, exclude: list[str], max_chars: int) -> tuple[str, list[str]]  # unified diff for the LLM, skipped files
def changed_files(a: str, b: str) -> list[str]
def is_trivial(line: str, patterns) -> bool
def excluded(path: str, exclude: list[str]) -> bool       # fnmatch against the path and its basename

@dataclass
class Facts:
    cfg: Config
    root: str
    slug: str | None
    base: str                 # latest base commit ($CHAINGUARD_BASE_REVISION, or cfg.base_revision, or origin default branch locally)
    head: str                 # the code under test (HEAD: the PR merged onto base inside Checks)
    pr_head: str              # the PR's own head commit
    merge_base: str           # merge-base(base, pr_head): what "this PR changed" is measured from
    this_pr: PullRequest | None
    others: list[PullRequest] # other open PRs into the same base branch, newest first, drafts skipped, max cfg.max_open_prs
    pr_list_available: bool
    in_checks: bool           # running inside Chainguard Checks

def gather(cfg, reporter) -> Facts
```

`pr_head`: `HEAD^2` when `HEAD` has two parents; else, when the PR list is available, the open PR whose
`merge_tree(base, head_sha).tree == rev("HEAD^{tree}")`; else `HEAD` itself (local runs on a branch).

## `crosspr.py`

`run(facts, reporter, parts={"undo", "conflicts", "order"}) -> None`: checks 2-4 from the plan, sharing trial
merges. Every finding is a `warning`. Summary: one section per part.

## `llm.py`

```python
class LLMError(Exception): ...
class LLM:
    def __init__(self, cfg, reporter): ...
    def available(self) -> bool
    def chat(self, messages: list[dict], tools: list[dict] | None = None, json_mode: bool = False) -> dict
        # returns the assistant message dict: {"role": "assistant", "content": str | None, "tool_calls": [...]}
        # main provider first; fallback on connection failure within cfg.llm_connect_timeout, timeout, or 5xx
        # self.last_provider = "main" | "fallback"; raises LLMError when both fail
    def ask_json(self, messages: list[dict]) -> dict | None   # chat + parse_json, one retry with "reply with JSON only"
def parse_json(text: str) -> dict | None                  # tolerates ```json fences and prose around one object
```

`Authorization: Bearer <key>` only when a key is configured (outside Checks). Inside Checks the stored secret adds it.

## `tools.py`

```python
class ToolBox:
    def __init__(self, cfg, reporter, facts, allow_gh: bool = False): ...
    def specs(self) -> list[dict]          # OpenAI function definitions, incl. submit_verdict (and gh only when allowed)
    def call(self, name: str, args: dict) -> str   # runs one tool; never raises; refusals explain why
    def text_mode_help(self) -> str        # the same tools described for AGENT_MODE=text
```

Tools: `git_log`, `git_show`, `git_diff`, `git_blame`, `grep`, `read_file`, `list_files`, `change_dir`, `github`,
optional `gh`, and `submit_verdict` (handled by the agent, not run). Safety rules: plan section 5.

## `agent.py`

```python
@dataclass
class Verdict:
    verdict: str              # done | partly_done | not_done | intended | not_intended | unclear
    reason: str
    missing: list[str]
    evidence: list[dict]      # {"claim", "file", "line"}: only items that passed the evidence check
    injection_seen: bool
    confidence: float
    provider: str             # main | fallback | ""
    notes: list[str]          # why the script changed the model's answer (dropped evidence, low confidence...)
    low_confidence: bool

def investigate(cfg, reporter, llm, toolbox, question: str, git_facts: str, untrusted: dict[str, str],
                allowed: list[str], evidence_ok) -> Verdict
    # evidence_ok(file: str, line: int) -> bool
    # AGENT_MODE tools | text | off. Never raises: any failure gives verdict "unclear" with the reason.
```

## `tickets/`

```python
@dataclass
class Ticket:
    key: str; summary: str; description: str; acceptance: str; type: str; status: str; url: str
class TicketError(Exception): ...
def find_key(title: str, cfg) -> str | None
def fetch(key: str, cfg, reporter) -> Ticket       # dispatches on cfg.ticket_source; raises TicketError
def ticket_type(key: str, cfg, reporter) -> str | None   # "Bug" / "Story" / ... or None (used by regression)
```

## `ticketcheck.py`, `regression.py`, `comment.py`

`run(facts, reporter, llm, cfg) -> None` each. Plan sections 3B, 3F, 3G.
