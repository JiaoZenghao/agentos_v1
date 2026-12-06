---
name: software-factory
description: Use pstack, Codex Cloud, GitHub Issues, Projects and Actions to design, implement, verify and release AgentOS changes.
---

# AgentOS software factory

1. Read the GitHub issue, its acceptance criteria and linked context. For a new change, record the user goal and an observable acceptance check in a repository issue. Use the configured GitHub Project for work status.
2. Run `./scripts/install-pstack.sh` from the repository and open `pstack/skills/poteto-mode/SKILL.md` from the printed path. Read the matching playbook and its required references. Use the current checkout and start a branch from the current remote main commit. For code, record the owned state and interface before adding logic.
3. Verify each work unit on the real entry point. Use the [runbook](../../../docs/software-factory.md) to select tests and integration checks. For a failed check, inspect the logs and correct the originating defect before retrying.
4. Open a ready PR using the repository template. Include `Closes #N`, the impact, and actual verification. Follow pstack's Babysit playbook to get the current PR commit to passing checks and resolve review findings. Apply the repository's merge settings.
5. Build a release candidate from `main` in GitHub Actions. Check the resulting version, source commit and checksums. Apply the release and rollback sections of the runbook for publishing or deploying to an approved environment.
