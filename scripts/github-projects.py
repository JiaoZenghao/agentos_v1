#!/usr/bin/env python3
"""Link a GitHub Project to one repository and backfill its open issues and PRs."""

import argparse
import json
import re
import subprocess
import sys

PROJECT_FIELDS = (
    "id number title url closed owner { ... on User { login } ... on Organization { login } }"
)
REPOSITORY = """
query($owner:String!, $name:String!, $after:String) {
  repository(owner:$owner, name:$name) {
    id owner { id }
    projectsV2(first:100, after:$after) { nodes { FIELDS } pageInfo { hasNextPage endCursor } }
  }
}""".replace("FIELDS", PROJECT_FIELDS)
PROJECT = """
query($owner:ID!, $number:Int!) {
  node(id:$owner) { ... on ProjectV2Owner { projectV2(number:$number) { FIELDS } } }
}""".replace("FIELDS", PROJECT_FIELDS)
CREATE = """
mutation($owner:ID!, $repo:ID!, $title:String!) {
  createProjectV2(input:{ownerId:$owner, repositoryId:$repo, title:$title}) { projectV2 { FIELDS } }
}""".replace("FIELDS", PROJECT_FIELDS)
LINK = """
mutation($project:ID!, $repo:ID!) {
  linkProjectV2ToRepository(input:{projectId:$project, repositoryId:$repo}) { repository { id } }
}"""
ITEMS = """
query($project:ID!, $after:String) {
  node(id:$project) { ... on ProjectV2 { items(first:100, after:$after) {
    nodes { content { ... on Issue {id} ... on PullRequest {id} } } pageInfo {hasNextPage endCursor}
  } } }
}"""
ADD = """
mutation($project:ID!, $item:ID!) {
  addProjectV2ItemById(input:{projectId:$project, contentId:$item}) { item { id } }
}"""


def graphql(query, **variables):
    payload = json.dumps({"query": query, "variables": variables})
    result = subprocess.run(
        ["gh", "api", "--hostname", "github.com", "graphql", "--input", "-"],
        input=payload,
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    )
    response = json.loads(result.stdout)
    if response.get("errors"):
        raise ValueError("; ".join(e["message"] for e in response["errors"]))
    return response["data"]


def pages(fetch):
    after = None
    while True:
        connection = fetch(after)
        yield from connection["nodes"]
        if not connection["pageInfo"]["hasNextPage"]:
            return
        after = connection["pageInfo"]["endCursor"]


def repository_projects(repository):
    owner, name = repository.split("/")

    def fetch(after):
        return graphql(REPOSITORY, owner=owner, name=name, after=after)["repository"]

    repo = fetch(None)
    if not repo:
        raise ValueError("Repository is missing or inaccessible")
    linked = list(pages(lambda after: (fetch(after) if after else repo)["projectsV2"]))
    return repo, [p for p in linked if p["owner"]["login"].casefold() == owner.casefold()]


def setup(repo, linked, number, title):
    if title is not None:
        matches = [p for p in linked if p["title"] == title]
        if len(matches) > 1:
            raise ValueError("Multiple linked boards have this title; select one by --project")
        if matches:
            project = matches[0]
        else:
            return graphql(CREATE, owner=repo["owner"]["id"], repo=repo["id"], title=title)[
                "createProjectV2"
            ]["projectV2"]
    else:
        project = graphql(PROJECT, owner=repo["owner"]["id"], number=number)["node"]["projectV2"]
        if not project:
            raise ValueError("Project is missing or inaccessible under the repository owner")
    if project["closed"]:
        raise ValueError("The selected project is closed")
    if all(p["id"] != project["id"] for p in linked):
        graphql(LINK, project=project["id"], repo=repo["id"])
    return project


def sync(repository, linked, number, dry_run):
    project = next((p for p in linked if p["number"] == number), None)
    if not project or project["closed"]:
        raise ValueError("Select an open, linked board; use setup to link the intended project first")

    def fetch_items(after):
        return graphql(ITEMS, project=project["id"], after=after)["node"]["items"]

    present = {
        row["content"]["id"] for row in pages(fetch_items) if (row.get("content") or {}).get("id")
    }
    endpoint = f"repos/{repository}/issues?state=open&per_page=100"
    result = subprocess.run(
        ["gh", "api", "--hostname", "github.com", endpoint, "--paginate", "--jq", ".[].node_id"],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    )
    missing = set(result.stdout.splitlines()) - present
    if not dry_run:
        for item in sorted(missing):
            graphql(ADD, project=project["id"], item=item)
    print(
        f"{'Would add' if dry_run else 'Added'} {len(missing)} open issues and pull requests to {project['url']}"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup_parser = commands.add_parser(
        "setup", help="Link a numbered board or create a repository-linked board"
    )
    sync_parser = commands.add_parser(
        "sync", help="Add any open issues and PRs missing from the linked board"
    )
    for subparser in (setup_parser, sync_parser):
        subparser.add_argument("--repo", required=True, help="GitHub.com OWNER/REPO")
    target = setup_parser.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--create-title", help="Reuse the open linked board of this exact title, or create it"
    )
    target.add_argument("--project", type=int, help="Project number under the repository owner")
    sync_parser.add_argument("--project", type=int, required=True)
    sync_parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", args.repo):
        parser.error("--repo must be OWNER/REPO")
    if args.project is not None and args.project <= 0:
        parser.error("--project must be positive")
    if args.command == "setup" and args.create_title is not None and not args.create_title.strip():
        parser.error("Enter a nonempty project title")
    try:
        repo, linked = repository_projects(args.repo)
        if args.command == "setup":
            project = setup(repo, linked, args.project, args.create_title)
            print(f"Project {project['number']} linked to {args.repo}: {project['url']}")
        else:
            sync(args.repo, linked, args.project, args.dry_run)
    except (ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Project setup/sync failed: {exc}")


if __name__ == "__main__":
    main()
