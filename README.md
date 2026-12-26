# Master

A pull request check that reads a PR in the context of its ticket and of every other open PR.

On every pull request it answers five questions:

1. **Does this PR do what its ticket asks?** The ticket key comes from the PR title; an LLM compares the ticket with the diff.
2. **Does this PR undo another open PR's work?** Found with trial merges in git.
3. **Will this PR clash with another open PR later?** Found with trial merges in git.
4. **Should another PR be merged before this one?** Found from git history and trial merges in both orders.
5. **Does this PR bring back a fixed bug, or remove a feature, by accident?** git finds the original commit; an LLM judges whether the change was meant.

Anything that depends on someone else's PR only warns: a teammate's PR never blocks yours.

It runs as a [Chainguard Check](https://www.chainguard.dev/docs/chainguard/checks), uses only the Python standard library, and works with any OpenAI-compatible LLM. With no LLM configured, the git checks (2, 3 and 4) still run.

## Quick start

1. Copy `.chainguard/ci/crosscheck.yaml`, `.chainguard/ci/crosscheck.md` and `tools/crosscheck/` into your repository.
2. Edit the `vars` block in `crosscheck.yaml`: LLM URL and model, ticket source, ticket pattern.
3. Optional: add the LLM key and Jira token as stored secrets (`.chainguard/ci/identities.yaml`).
4. Open a pull request. Done.

With nothing configured, the git checks still run and the LLM parts say "skipped: no LLM configured".
Full steps, options and running it locally: [docs/setup.md](docs/setup.md).

The regression check works best when commits use prefixes (`fix:`, `feat:`, `patch:`) or carry a ticket key.

## License

MIT
