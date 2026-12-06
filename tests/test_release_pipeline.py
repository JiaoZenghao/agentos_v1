"""Publish only verified, complete drafts and resume an interrupted upload."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


@pytest.fixture
def publisher(monkeypatch, tmp_path):
    filename = Path(__file__).resolve().parents[1] / "scripts/release-publish.py"
    for key, value in {"GITHUB_REPOSITORY": "acme/os", "GITHUB_SHA": "a" * 40, "VERSION": "1.2.3",
                       "RELEASE_ID": "9", "SOURCE_RUN": "123", "SOURCE_ARTIFACT": "45",
                       "GITHUB_OUTPUT": str(tmp_path / "output")}.items():
        monkeypatch.setenv(key, value)
    spec = importlib.util.spec_from_file_location("agentos_release", filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.chdir(tmp_path)
    return module


def draft(publisher):
    return {"id": 9, "tag_name": publisher.TAG, "draft": True, "target_commitish": publisher.COMMIT,
            "body": f"<!-- agentos-release {publisher.COMMIT} run=123 artifact=45 -->"}


def test_prepare_recovers_original_artifact_even_after_new_build(publisher, monkeypatch):
    monkeypatch.setenv("CANDIDATE_ID", "999")
    responses = {
        f"git/matching-refs/tags/{publisher.TAG}": [],
        "releases?per_page=100&page=1": [draft(publisher)],
        "actions/artifacts/45": {"expired": False, "workflow_run": {"id": 123, "head_sha": publisher.COMMIT}},
    }
    monkeypatch.setattr(publisher, "api", responses.__getitem__)
    publisher.prepare()
    assert Path("output").read_text().splitlines() == ["artifact_id=45", "run_id=123", "release_id=9"]


@pytest.mark.parametrize("changes", [{"draft": False}, {"target_commitish": "main"}, {"body": "Hand-made draft"}])
def test_refuses_reserved_versions(publisher, changes):
    with pytest.raises(SystemExit):
        publisher.draft_source(draft(publisher) | changes)


def test_refuses_to_move_tag(publisher, monkeypatch):
    monkeypatch.setattr(publisher, "api", lambda path: [
        {"ref": "refs/tags/v1.2.3", "object": {"type": "commit", "sha": "b" * 40}}
    ])
    with pytest.raises(SystemExit, match="another Git object"):
        publisher.check_ref()


def test_resumes_uploads_as_one_release(publisher, monkeypatch):
    for name in publisher.FILES:
        Path(name).write_text(name)
    Path("manifest.json").write_text(json.dumps({"repository": publisher.REPOSITORY,
                                                 "version": publisher.VERSION, "commit": publisher.COMMIT}))
    staged = draft(publisher)
    uploaded = {}
    tag = []

    def upload(args, check):
        name = args[4]
        assert name not in uploaded
        uploaded[name] = {"name": name, "state": "uploaded", "size": Path(name).stat().st_size,
                          "digest": "sha256:" + hashlib.sha256(Path(name).read_bytes()).hexdigest()}

    def github(path, *args):
        if path.startswith("git/matching-refs/"):
            return tag
        if path.startswith("releases/9/assets?"):
            return list(uploaded.values())
        if path == "git/refs":
            assert len(uploaded) == len(publisher.FILES)
            tag.append({"ref": f"refs/tags/{publisher.TAG}", "object": {"type": "commit", "sha": publisher.COMMIT}})
            return tag[0]
        assert path == "releases/9"
        if args:
            assert args == ("-X", "PATCH", "-F", "draft=false")
            staged.update(draft=False, html_url="https://example.test/releases/v1.2.3")
        return staged

    monkeypatch.setattr(publisher, "api", github)
    monkeypatch.setattr(publisher.subprocess, "run", upload)
    upload(["gh", "release", "upload", publisher.TAG, "agentos-web.tar.gz"], check=True)
    publisher.publish()
    assert set(uploaded) == publisher.FILES
    assert not staged["draft"]
    with pytest.raises(SystemExit, match="published release"):
        publisher.publish()
