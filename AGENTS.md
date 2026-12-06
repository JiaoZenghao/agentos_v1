# AgentOS delivery

Use the selected Codex Cloud checkout. Read [the software factory runbook](docs/software-factory.md) and the [software-factory skill](.agents/skills/software-factory/SKILL.md) for changes that go through GitHub.

For feature, bug, or operations work, first read the linked repository issue and its acceptance criteria. If a requested change has no issue and repository write access is available, open one. Use GitHub Issues for the delivery record and a short-lived branch from current `main`. Keep unrelated edits out of the branch. Include `Closes #N` on its own line in the PR description.

Use the pinned pstack playbook in Cloud. Start with `./scripts/install-pstack.sh`, then read `pstack/skills/poteto-mode/SKILL.md` under the printed path. Apply the playbook that matches the work and read its referenced principles. Use the Codex tools available in this task for equivalent operations. Record real test results and the GitHub checks for the reviewed commit. Keep the repository private and store credentials only in GitHub or Cloud settings.

For this application the repeatable checks are `uv run --locked pytest -q`, `npm --prefix web run typecheck` and `uv run --locked python scripts/smoke.py` against a running demo. Compose covers migrations, PostgreSQL row-level access and the web-to-worker path. Read `web/AGENTS.md` before editing the Next.js workspace.
