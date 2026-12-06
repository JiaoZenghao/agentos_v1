"""Exercise the deploy entry point with a candidate, registry, and Helm command log."""
import json
import os
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "deploy-agentos.sh"
DIGEST = "sha256:" + "a" * 64


@pytest.fixture
def dispatch(tmp_path):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()

    def executable(name, body):
        path = fake_bin / name
        path.write_text("#!/usr/bin/env bash\nset -eu\n" + body)
        path.chmod(0o755)

    (tmp_path / "release").symlink_to(ROOT, target_is_directory=True)
    commit = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip()
    manifest = {
        "repository": "acme/test", "version": "1.2.3", "commit": commit, "platform": "linux/amd64",
        "images": [
            {"tag": f"agentos-{part}:git-{commit}", "archive": f"agentos-{part}.tar.gz", "image_id": DIGEST}
            for part in ("platform", "web")
        ],
    }
    (tmp_path / "candidate.json").write_text(json.dumps(manifest))
    executable("gh", """
case "$2" in
  */releases/tags/v1.2.3) echo '{"tag_name":"v1.2.3","draft":false,"prerelease":false,"assets":[{"name":"manifest.json","state":"uploaded","id":7}]}' ;;
  */releases/assets/7) cat candidate.json ;;
  *) exit 1 ;;
esac
""")
    executable("docker", """
[[ "$1 $2 $3 $4" == "buildx imagetools inspect --raw" ]]
printf '{"schemaVersion":2,"config":{"digest":"%s"}}' "$REGISTRY_CONFIG_DIGEST"
""")
    executable("helm", """
echo "$*" >> helm.log
case "$1" in
  version) echo v3.19.0 ;;
  history) echo '[{"revision":1,"status":"failed"},{"revision":2,"status":"superseded"},{"revision":3,"status":"deployed"}]' ;;
  upgrade|rollback) exit "${HELM_EXIT:-0}" ;;
  lint|template) ;;
  *) exit 1 ;;
esac
""")
    env = {
        **os.environ, "PATH": str(fake_bin) + ":" + os.environ["PATH"], "ACTION": "deploy",
        "NAMESPACE": "staging", "GITHUB_REPOSITORY": "acme/test", "VERSION": "1.2.3",
        "SITE_VALUES_FILE": str(tmp_path / "site.yaml"), "REGISTRY_CONFIG_DIGEST": DIGEST,
        "PLATFORM_IMAGE": "registry.test/platform@" + DIGEST, "WEB_IMAGE": "registry.test/web@" + DIGEST,
    }

    def run(**updates):
        output = subprocess.run([SCRIPT], cwd=tmp_path, env=env | updates, text=True, capture_output=True)
        return output, (tmp_path / "helm.log").read_text()

    return run


def test_deploy_validates_candidate_before_atomic_upgrade(dispatch):
    result, log = dispatch()
    assert result.returncode == 0, result.stderr
    assert "lint release/deploy/helm/agentos" in log
    assert "template agentos release/deploy/helm/agentos" in log
    assert "upgrade --install agentos release/deploy/helm/agentos -n staging" in log
    assert "--atomic --wait --wait-for-jobs" in log


@pytest.mark.parametrize("updates", [
    {"REGISTRY_CONFIG_DIGEST": "sha256:" + "b" * 64},
    {"WEB_IMAGE": "registry.test/web:latest"},
    {"GITHUB_REPOSITORY": "acme/unrelated"},
])
def test_bad_release_or_image_stops_before_upgrade(dispatch, updates):
    result, log = dispatch(**updates)
    assert result.returncode != 0
    assert "upgrade --install" not in log


@pytest.mark.parametrize("revision", ["0", "1", "3", "99", "-1"])
def test_rollback_refuses_unusable_revision(dispatch, revision):
    result, log = dispatch(ACTION="rollback", REVISION=revision)
    assert result.returncode != 0
    assert "rollback agentos" not in log


def test_rollback_uses_specific_revision_and_propagates_failure(dispatch):
    result, log = dispatch(ACTION="rollback", REVISION="2", HELM_EXIT="42")
    assert result.returncode == 42
    assert "rollback agentos 2 -n staging --cleanup-on-fail --wait --wait-for-jobs" in log
