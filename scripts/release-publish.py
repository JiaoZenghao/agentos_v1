"""Create a recoverable GitHub Release draft and publish its verified assets."""
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPOSITORY = os.environ["GITHUB_REPOSITORY"]
COMMIT = os.environ["GITHUB_SHA"]
VERSION = os.environ["VERSION"]
TAG = f"v{VERSION}"
FILES = {"agentos-platform.tar.gz", "agentos-web.tar.gz", "manifest.json", "SHA256SUMS"}


def api(path, *args):
    result = subprocess.run(
        ["gh", "api", f"repos/{REPOSITORY}/{path}", *args], check=True,
        stdout=subprocess.PIPE, text=True,
    )
    return json.loads(result.stdout) if result.stdout.strip() else None


def pages(path):
    page = 1
    while True:
        records = api(f"{path}?per_page=100&page={page}")
        yield from records
        if len(records) < 100:
            return
        page += 1


def check_ref():
    refs = api(f"git/matching-refs/tags/{TAG}")
    ref = next((ref for ref in refs if ref["ref"] == f"refs/tags/{TAG}"), None)
    if ref and (ref["object"]["type"] != "commit" or ref["object"]["sha"] != COMMIT):
        raise SystemExit(f"{TAG} is reserved by another Git object")
    return ref is not None


def draft_source(release):
    if not release["draft"] or release["target_commitish"] != COMMIT:
        raise SystemExit(f"{TAG} already has a published release or a conflicting draft")
    pattern = rf"<!-- agentos-release {COMMIT} run=(\d+) artifact=(\d+) -->"
    match = re.search(pattern, release.get("body") or "")
    if not match:
        raise SystemExit("Existing draft has no matching AgentOS candidate record")
    return match.groups()


def prepare():
    check_ref()
    matches = [release for release in pages("releases") if release["tag_name"] == TAG]
    if len(matches) > 1:
        raise SystemExit(f"Multiple releases reserve {TAG}")
    if matches:
        release = matches[0]
    else:
        run = os.environ["GITHUB_RUN_ID"]
        artifact = os.environ["CANDIDATE_ID"]
        if not run.isdigit() or not artifact.isdigit():
            raise SystemExit("Invalid candidate identity")
        url = f"{os.environ['GITHUB_SERVER_URL']}/{REPOSITORY}/actions/runs/{run}"
        body = f"Images from commit `{COMMIT}`. [CI verification]({url}).\n\n<!-- agentos-release {COMMIT} run={run} artifact={artifact} -->"
        release = api("releases", "-X", "POST", "-f", f"tag_name={TAG}", "-f", f"name=AgentOS {TAG}",
                      "-f", f"target_commitish={COMMIT}", "-f", f"body={body}", "-F", "draft=true")
    run, artifact = draft_source(release)
    source = api(f"actions/artifacts/{artifact}")
    if (source["expired"] or source["workflow_run"]["head_sha"] != COMMIT
            or str(source["workflow_run"]["id"]) != run):
        raise SystemExit("The draft's original verified Actions artifact is unavailable or conflicts")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"artifact_id={artifact}\nrun_id={run}\nrelease_id={release['id']}", file=output)


def remote_digest(asset):
    if asset.get("digest"):
        return asset["digest"]
    # Older releases can lack GitHub's computed digest. Stream the actual asset.
    with subprocess.Popen(
        ["gh", "api", f"repos/{REPOSITORY}/releases/assets/{asset['id']}",
         "-H", "Accept: application/octet-stream"],
        stdout=subprocess.PIPE,
    ) as child:
        digest = hashlib.file_digest(child.stdout, "sha256").hexdigest()
        if child.wait():
            raise SystemExit(f"Failed to verify existing asset {asset['name']}")
    return f"sha256:{digest}"


def assets(release_id):
    found = {asset["name"]: asset for asset in pages(f"releases/{release_id}/assets")}
    if unexpected := found.keys() - FILES:
        raise SystemExit(f"Draft contains unexpected assets: {sorted(unexpected)}")
    return found


def publish():
    release_id = int(os.environ["RELEASE_ID"])
    release = api(f"releases/{release_id}")
    run, artifact = draft_source(release)
    if (release["tag_name"], run, artifact) != (TAG, os.environ["SOURCE_RUN"], os.environ["SOURCE_ARTIFACT"]):
        raise SystemExit("Draft identity changed")
    check_ref()
    manifest = json.loads(Path("manifest.json").read_text())
    if (manifest["commit"], manifest["version"], manifest["repository"]) != (COMMIT, VERSION, REPOSITORY):
        raise SystemExit("Manifest does not match the release candidate")
    expected = {}
    for name in FILES:
        with open(name, "rb") as f:
            expected[name] = "sha256:" + hashlib.file_digest(f, "sha256").hexdigest()
    found = assets(release_id)
    for name in sorted(FILES):
        asset = found.get(name)
        if asset and asset["state"] == "starter" and asset["size"] == 0:
            # GitHub leaves an empty reservation after some failed uploads.
            api(f"releases/assets/{asset['id']}", "-X", "DELETE")
            asset = None
        if asset:
            if asset["state"] != "uploaded" or remote_digest(asset) != expected[name]:
                raise SystemExit(f"Existing draft asset conflicts: {name}")
        else:
            subprocess.run(["gh", "release", "upload", TAG, name, "--repo", REPOSITORY], check=True)
    # Read back all uploaded assets, including the ones created in this attempt.
    got = {name: remote_digest(asset) for name, asset in assets(release_id).items()
           if asset["state"] == "uploaded"}
    if got != expected:
        raise SystemExit("GitHub asset digests do not match this candidate")
    if not check_ref():
        api("git/refs", "-X", "POST", "-f", f"ref=refs/tags/{TAG}", "-f", f"sha={COMMIT}")
    if not check_ref():
        raise SystemExit("The verified tag disappeared")
    published = api(f"releases/{release_id}", "-X", "PATCH", "-F", "draft=false")
    if published["draft"]:
        raise SystemExit("GitHub still reports a draft")
    print(published["html_url"])


if __name__ == "__main__":
    {"prepare": prepare, "publish": publish}[sys.argv[1]]()
