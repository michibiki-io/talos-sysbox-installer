#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request


CC_SUBJECT_RE = re.compile(r"^(?P<type>[a-zA-Z][\w-]*)(?:\([^)]+\))?(?P<breaking>!)?:\s+(?P<summary>.+)$")
BREAKING_RE = re.compile(r"(^|\n)BREAKING CHANGES?:", re.IGNORECASE)
ISSUE_RE = re.compile(r"(?<!\w)#\d+\b")
STABLE_TAG = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
SHA_RE = re.compile(r"[0-9a-f]{40}")


def run_git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git command failed")
    return result.stdout


def api_get_json(url: str, token: str) -> object:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "repository-release-workflow",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def api_get_json_with_headers(url: str, token: str) -> tuple[object, dict[str, str]]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "repository-release-workflow",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        headers = {key.lower(): value for key, value in response.headers.items()}
        return json.load(response), headers


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate release notes from commit history.")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--base-ref", required=True)
    parser.add_argument("--pr-number")
    parser.add_argument("--output", required=True)
    return parser.parse_args()


def git_log_entries(revision_range: str, *options: str) -> list[dict[str, str]]:
    raw = run_git("log", "--reverse", "--no-merges", "--format=%H%x1f%s%x1f%b%x1e", *options, revision_range)
    entries: list[dict[str, str]] = []
    for record in raw.split("\x1e"):
        if not record.strip():
            continue
        parts = record.strip("\n").split("\x1f")
        if len(parts) < 3:
            continue
        sha, subject, body = parts[0].strip(), parts[1].strip(), parts[2].strip()
        entries.append({"sha": sha, "subject": subject, "body": body})
    return entries


def next_link(header_value: str) -> str:
    for part in header_value.split(","):
        section = part.strip()
        if 'rel="next"' in section:
            start = section.find("<")
            end = section.find(">", start + 1)
            if start != -1 and end != -1:
                return section[start + 1 : end]
    return ""


def api_items(repo: str, path: str, token: str):
    url = f"https://api.github.com/repos/{repo}/{path}?per_page=100"
    while url:
        payload, headers = api_get_json_with_headers(url, token)
        if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload):
            raise RuntimeError(f"unexpected GitHub API response for {path}")
        yield from payload
        url = next_link(headers.get("link", ""))


def completed_release_base(repo: str, target: str, token: str) -> str:
    """Use publication evidence and first-parent order, never a bare tag."""
    local_tags = set(run_git("tag", "--list").splitlines())
    lineage = run_git("rev-list", "--first-parent", target).splitlines()[1:]
    candidates = {}
    for release in api_items(repo, "releases", token):
        tag = release["tag_name"]
        if (not STABLE_TAG.fullmatch(tag) or tag not in local_tags
                or release["draft"] is not False or release["prerelease"] is not False):
            continue
        if not any(asset["name"] == "release-images.json" and asset["state"] == "uploaded"
                   for asset in release["assets"]):
            continue
        commit = run_git("rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}").strip()
        previous = candidates.get(commit)
        if previous is None or tuple(map(int, tag[1:].split("."))) > tuple(map(int, previous[1:].split("."))):
            candidates[commit] = tag
    return next((candidates[sha] for sha in lineage if sha in candidates), "")


def matches_merge(pr: dict, repo: str, base_ref: str, sha: str) -> bool:
    base = pr.get("base") or {}
    return (bool(pr.get("merged_at")) and pr.get("merge_commit_sha") == sha
            and base.get("ref") == base_ref and (base.get("repo") or {}).get("full_name") == repo)


def original_pr_entries(repo: str, base_ref: str, sha: str, token: str, known_pr: str | None):
    if known_pr is None:
        matches = [pr["number"] for pr in api_items(repo, f"commits/{sha}/pulls", token)
                   if matches_merge(pr, repo, base_ref, sha)]
        if not matches:
            return None
        if len(set(matches)) != 1:
            raise RuntimeError(f"ambiguous merged PR for {sha}")
        known_pr = str(matches[0])
    if not re.fullmatch(r"[1-9]\d*", known_pr):
        raise RuntimeError("invalid merged PR number")
    url = f"https://api.github.com/repos/{repo}/pulls/{known_pr}"
    pr = api_get_json(url, token)
    if not isinstance(pr, dict) or pr.get("merged") is not True or not matches_merge(pr, repo, base_ref, sha):
        raise RuntimeError(f"PR #{known_pr} does not match merged commit {sha}")
    entries = []
    for item in api_items(repo, f"pulls/{known_pr}/commits", token):
        commit_sha = item["sha"]
        message = item["commit"]["message"].strip()
        subject, _, body = message.partition("\n")
        if not SHA_RE.fullmatch(commit_sha) or not subject:
            raise RuntimeError(f"invalid original commit for PR #{known_pr}")
        # A merge commit within a PR's branch is not a release-note entry.
        entries.append({"sha": commit_sha, "subject": subject.strip(), "body": body.strip(),
                        "merge": len(item["parents"]) > 1, "pr": {"number": known_pr, "url": pr["html_url"]}})
    if len(entries) != pr["commits"] or not entries or len({entry["sha"] for entry in entries}) != len(entries):
        raise RuntimeError(f"incomplete original commits for PR #{known_pr}")
    return entries


def interval_entries(repo: str, base_ref: str, previous_tag: str, target: str, token: str, current_pr: str | None):
    revision_range = f"{previous_tag}..{target}" if previous_tag else target
    entries = []
    direct = []
    for line in run_git("rev-list", "--reverse", "--first-parent", "--parents", revision_range).splitlines():
        sha, *parents = line.split()
        if len(parents) > 1:
            # For a normal merge these are the real commits, not its generated subject.
            entries.extend(git_log_entries(f"{parents[0]}..{sha}"))
            direct = []
            continue
        single, = git_log_entries(sha, "-1")
        original = original_pr_entries(repo, base_ref, sha, token, current_pr if sha == target else None)
        if original is None:
            entries.append(single)
            direct.append(single)
            continue
        # A rebase PR can already have materialized its original messages as
        # consecutive first-parent commits immediately before the PR's tip.
        count = len(original) - 1
        message = lambda entry: (entry["subject"], entry["body"])
        if (count and len(direct) >= count
                and [message(entry) for entry in direct[-count:] + [single]]
                == [message(entry) for entry in original]):
            del entries[-count:]
        entries.extend(entry for entry in original if not entry["merge"])
        direct = []
    return list({entry["sha"]: entry for entry in entries}.values())


def associated_pr(repo: str, sha: str, token: str, cache: dict[str, dict[str, str] | None]) -> dict[str, str] | None:
    if sha in cache:
        return cache[sha]
    if not token:
        cache[sha] = None
        return None
    url = f"https://api.github.com/repos/{repo}/commits/{sha}/pulls"
    try:
        payload = api_get_json(url, token)
    except (urllib.error.URLError, urllib.error.HTTPError):
        cache[sha] = None
        return None
    if not isinstance(payload, list) or not payload:
        cache[sha] = None
        return None
    item = payload[0]
    if not isinstance(item, dict):
        cache[sha] = None
        return None
    number = item.get("number")
    html_url = item.get("html_url")
    if not isinstance(number, int) or not isinstance(html_url, str):
        cache[sha] = None
        return None
    cache[sha] = {"number": str(number), "url": html_url}
    return cache[sha]


def normalize_subject(subject: str) -> tuple[str, str | None, bool]:
    parsed = CC_SUBJECT_RE.match(subject)
    if not parsed:
        return subject, None, False
    commit_type = parsed.group("type").lower()
    summary = parsed.group("summary").strip()
    breaking = bool(parsed.group("breaking"))
    return summary, commit_type, breaking


def release_group(subject: str, body: str) -> str | None:
    summary, commit_type, breaking = normalize_subject(subject)
    if breaking or BREAKING_RE.search(body):
        return "Breaking Changes"
    if commit_type == "feat":
        return "Features"
    if commit_type == "hotfix":
        return "Hot Fixes"
    if commit_type == "fix":
        return "Bug Fixes"
    return None


def build_entry(repo: str, entry: dict[str, str], token: str, cache: dict[str, dict[str, str] | None]) -> tuple[str, str] | None:
    subject = entry["subject"]
    body = entry["body"]
    group = release_group(subject, body)
    if not group:
        return None
    summary, _, _ = normalize_subject(subject)
    issue_refs = sorted(set(ISSUE_RE.findall(subject + "\n" + body)))
    pr = entry.get("pr") or associated_pr(repo, entry["sha"], token, cache)
    metadata: list[str] = []
    if pr:
        metadata.append(f"PR [#{pr['number']}]({pr['url']})")
    missing_issue_refs = [ref for ref in issue_refs if ref not in summary]
    if missing_issue_refs:
        metadata.append("Issues " + ", ".join(missing_issue_refs))
    suffix = f" ({'; '.join(metadata)})" if metadata else ""
    return group, f"- {summary}{suffix}"


def render_markdown(previous_tag: str, target: str, grouped_entries: dict[str, list[str]]) -> str:
    lines = ["## Release Notes", ""]
    if previous_tag:
        lines.append(f"Range: `{previous_tag}..{target}`")
    else:
        lines.append(f"Target: `{target}`")
    lines.append("")
    order = ["Breaking Changes", "Features", "Hot Fixes", "Bug Fixes"]
    wrote_section = False
    for section in order:
        entries = grouped_entries.get(section, [])
        if not entries:
            continue
        wrote_section = True
        lines.append(f"### {section}")
        lines.extend(entries)
        lines.append("")
    if not wrote_section:
        lines.append("No releasable commit subjects were found in the selected range.")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    args = parse_args()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise RuntimeError("GITHUB_TOKEN is required to resolve completed releases and merged history")
    if not SHA_RE.fullmatch(args.target):
        raise RuntimeError("target must be a full commit SHA")
    previous_tag = completed_release_base(args.repo, args.target, token)
    entries = interval_entries(args.repo, args.base_ref, previous_tag, args.target, token, args.pr_number)
    pr_cache: dict[str, dict[str, str] | None] = {}
    grouped: dict[str, list[str]] = {}
    for entry in entries:
        built = build_entry(args.repo, entry, token, pr_cache)
        if not built:
            continue
        group, line = built
        grouped.setdefault(group, []).append(line)
    output_path = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as handle:
        handle.write(render_markdown(previous_tag, args.target, grouped))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # pragma: no cover - workflow entry point
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
