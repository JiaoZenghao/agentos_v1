import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location(
    "github_projects", Path(__file__).parents[1] / "scripts/github-projects.py"
)
projects = importlib.util.module_from_spec(spec)
spec.loader.exec_module(projects)

REPO = {"id": "repo-id", "owner": {"id": "owner-id", "login": "company"}}
BOARD = {"id": "board-id", "title": "Delivery", "number": 9, "url": "board-url", "closed": False}


def test_create_links_atomically_and_retry_reuses_linked_project(monkeypatch):
    def create(query, **variables):
        assert query == projects.CREATE
        assert variables == {"title": "Delivery", "owner": "owner-id", "repo": "repo-id"}
        return {"createProjectV2": {"projectV2": BOARD}}

    monkeypatch.setattr(projects, "graphql", create)
    assert projects.setup(REPO, [], None, "Delivery") == BOARD
    monkeypatch.setattr(projects, "graphql", lambda *_a, **_k: pytest.fail("unnecessary request"))
    assert projects.setup(REPO, [BOARD], None, "Delivery") == BOARD
    with pytest.raises(ValueError, match="Multiple linked"):
        projects.setup(REPO, [BOARD, dict(BOARD, number=11)], None, "Delivery")
    with pytest.raises(ValueError, match="closed"):
        projects.setup(REPO, [dict(BOARD, closed=True)], None, "Delivery")


def test_sync_paginates_and_adds_only_missing_repo_items(monkeypatch):
    present = [{"content": {"id": "issue-1"}}, {"content": None}]
    added = []

    def api(query, **args):
        assert args["project"] == "board-id"
        if query == projects.ADD:
            added.append(args["item"])
            present.append({"content": {"id": args["item"]}})
            return {"addProjectV2ItemById": {"item": {"id": "entry"}}}
        assert query == projects.ITEMS
        connection = (
            {"nodes": present[:1], "pageInfo": {"hasNextPage": True, "endCursor": "page2"}}
            if not args["after"]
            else {"nodes": present[1:], "pageInfo": {"hasNextPage": False}}
        )
        return {"node": {"items": connection}}

    def rest(cmd, **kwargs):
        assert "repos/company/service/issues?state=open&per_page=100" in cmd
        assert "--paginate" in cmd
        return SimpleNamespace(stdout="issue-1\npr-2\n")

    monkeypatch.setattr(projects, "graphql", api)
    monkeypatch.setattr(projects.subprocess, "run", rest)
    projects.sync("company/service", [BOARD], 9, True)
    assert added == []
    with pytest.raises(ValueError, match="linked board"):
        projects.sync("company/service", [BOARD], 10, False)
    projects.sync("company/service", [BOARD], 9, False)
    projects.sync("company/service", [BOARD], 9, False)
    assert added == ["pr-2"]


def test_numbered_board_binds_once_under_its_repository_owner(monkeypatch):
    writes = []

    def api(query, **variables):
        if query == projects.PROJECT:
            assert variables == {"owner": "owner-id", "number": 9}
            return {"node": {"projectV2": BOARD}}
        assert query == projects.LINK
        writes.append(variables)
        return {"linkProjectV2ToRepository": {"repository": {"id": REPO["id"]}}}

    monkeypatch.setattr(projects, "graphql", api)
    assert projects.setup(REPO, [], 9, None) == BOARD
    assert projects.setup(REPO, [BOARD], 9, None) == BOARD
    assert writes == [{"project": "board-id", "repo": "repo-id"}]
