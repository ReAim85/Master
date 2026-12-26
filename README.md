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

**Status:** in development. Setup steps will be added here.

## License

MIT
