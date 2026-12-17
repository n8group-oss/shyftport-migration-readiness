"""Summarize GitLab inventories without emitting project identifiers."""

import argparse
import json
import re
from base64 import b64encode
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
import csv
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path


def summarize(path):
    counts = Counter()
    with open(path, encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        deep = "repo_MB" in fields
        size, lfs = (
            ("repo_MB", "lfs_MB")
            if deep
            else ("repo_size_bytes", "lfs_objects_size_bytes")
        )
        if len(set(fields)) != len(fields) or not {
            "archived",
            "empty_repo",
            size,
        } <= set(fields):
            raise ValueError
        unit = 1 if deep else 1048576
        for row in reader:
            if None in row or None in row.values():
                raise ValueError
            counts["Projects"] += 1
            archived, empty = (
                row[k].strip().lower() for k in ("archived", "empty_repo")
            )
            if archived in ("true", "yes", "1"):
                counts["Archived"] += 1
            elif empty in ("true", "yes", "1"):
                counts["Empty (excluding archived)"] += 1
            elif archived in ("false", "no", "0") and empty in ("false", "no", "0"):
                counts["Active scope (nonempty, unarchived)"] += 1
            else:
                counts["Unconfirmed scope"] += 1
            for key, label, threshold in (
                (size, "Repository", 1024 * unit),
                (lfs, "LFS", 1),
            ):
                value = row.get(key, "").strip()
                if (
                    not value.isascii()
                    or not value.isdecimal()
                    or (deep and int(value) == 0)
                ):
                    counts[label + " size unconfirmed"] += 1
                elif int(value) >= threshold:
                    counts[
                        label + (" at least 1 GiB" if key == size else " data reported")
                    ] += 1
            if row.get("has_ci_file", "").lower() in ("yes", "true", "external"):
                counts["CI configuration reported"] += 1
            if row.get("has_submodules", "").lower() in ("yes", "true", "1"):
                counts["Submodules reported"] += 1
            if row.get("mrs_open", "").isdigit() and int(row["mrs_open"]) > 0:
                counts["Projects with open merge requests"] += 1
    if not counts:
        raise ValueError
    return counts


def report(counts):
    lines = [
        "## GitLab to GitHub migration readiness",
        "",
        "| Check | Projects |",
        "|---|---:|",
    ]
    lines.extend(f"| {k} | {v} |" for k, v in counts.items())
    lines += [
        "",
        "Checks cover all rows and can overlap. Only observed counts are shown.",
        "Missing fields do not prove absence. Confirm unknown sizes before batching.",
        "",
        "1. Agree on the archive policy and verify empty projects.",
        "2. Test a representative repository and a large or LFS-heavy one.",
        "3. Compare branches, tags and LFS objects. Check CI dependencies and open reviews before cutover.",
    ]
    return "\n".join(lines) + "\n"


PROVIDERS = {
    "gitlab": "GitLab",
    "azure-devops": "Azure DevOps",
    "bitbucket": "Bitbucket",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url, auth):
    request = Request(url, headers={"Accept": "application/json", **auth})
    with build_opener(NoRedirect()).open(request, timeout=30) as response:
        payload = response.read(16 * 1024 * 1024 + 1)
        if len(payload) > 16 * 1024 * 1024:
            raise ValueError
        return json.loads(payload), response.headers


def basic(user, token):
    return {"Authorization": "Basic " + b64encode(f"{user}:{token}".encode()).decode()}


def identifier(value):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", value):
        raise ValueError
    return value


def discover(provider, scope):
    if provider == "gitlab":
        group = quote("/".join(identifier(v) for v in scope.split("/")), safe="")
        auth = {"PRIVATE-TOKEN": os.environ["GITLAB_TOKEN"]}
        base = f"https://gitlab.com/api/v4/groups/{group}/projects"
        for page in range(1, 1002):
            rows, headers = fetch(
                f"{base}?include_subgroups=true&with_shared=false&per_page=100&page={page}",
                auth,
            )
            if not isinstance(rows, list):
                raise ValueError
            for row in rows:
                pid = row["id"]
                if type(pid) is not int or pid < 1:
                    raise ValueError
                detail, _ = fetch(
                    f"https://gitlab.com/api/v4/projects/{pid}?statistics=true", auth
                )
                if detail["id"] != pid:
                    raise ValueError
                stats = detail.get("statistics") or {}
                yield (
                    pid,
                    stats.get("repository_size"),
                    stats.get("lfs_objects_size"),
                    detail,
                )
            if not rows or headers.get("X-Next-Page") == "":
                return
            if headers.get("X-Next-Page") is None and len(rows) < 100:
                return
    elif provider == "azure-devops":
        org, sep, project = scope.partition("/")
        path = identifier(org)
        if sep:
            if project.strip() in ("", ".", "..") or "/" in project or "\\" in project:
                raise ValueError
            path += "/" + quote(project, safe="")
        url = f"https://dev.azure.com/{path}/_apis/git/repositories?api-version=7.1"
        auth = basic("", os.environ["AZURE_DEVOPS_PAT"])
        params = {}
        for _ in range(1000):
            data, headers = fetch(
                url + ("&" + urlencode(params) if params else ""), auth
            )
            if not isinstance(data["value"], list):
                raise ValueError
            for repo in data["value"]:
                yield repo["id"], repo.get("size"), None, repo
            token = headers.get("x-ms-continuationtoken")
            if not token:
                return
            params = {"continuationToken": token}
    else:
        workspace = identifier(scope)
        base = f"https://api.bitbucket.org/2.0/repositories/{workspace}"
        url = base + "?pagelen=100"
        email = os.getenv("BITBUCKET_EMAIL")
        token = os.environ["BITBUCKET_TOKEN"]
        auth = basic(email, token) if email else {"Authorization": "Bearer " + token}
        for _ in range(1000):
            data, _ = fetch(url, auth)
            if not isinstance(data["values"], list):
                raise ValueError
            for repo in data["values"]:
                yield repo["uuid"], repo.get("size"), None, repo
            url = data.get("next")
            if not url:
                return
            if not isinstance(url, str) or not url.startswith(base + "?") or "#" in url:
                raise ValueError
    raise ValueError


def scan(provider, scope, limit):
    key = {
        "gitlab": "GITLAB_TOKEN",
        "azure-devops": "AZURE_DEVOPS_PAT",
        "bitbucket": "BITBUCKET_TOKEN",
    }[provider]
    if not os.getenv(key, "").strip():
        raise SystemExit(f"Set {key} in the environment.")
    counts = Counter({"Repositories": 0})
    seen = set()
    for uid, size, lfs, repo in discover(provider, scope):
        if not uid or uid in seen:
            raise ValueError
        if len(seen) >= limit:
            raise SystemExit(
                "Inventory exceeds the limit. Narrow the scope or increase --limit."
            )
        seen.add(uid)
        counts["Repositories"] += 1
        if type(size) is not int or size < 0:
            counts["Repository size unconfirmed"] += 1
        elif size >= 1073741824:
            counts["Repository at least 1 GiB"] += 1
        else:
            counts["Repository below 1 GiB"] += 1
        if provider == "gitlab":
            if type(lfs) is not int or lfs < 0:
                counts["LFS size unconfirmed"] += 1
            elif lfs:
                counts["LFS data reported"] += 1
            if repo.get("archived") is True:
                counts["Archived"] += 1
            if repo.get("empty_repo") is True:
                counts["Empty"] += 1
        elif provider == "azure-devops" and repo.get("isDisabled") is True:
            counts["Disabled"] += 1
        elif provider == "bitbucket" and repo.get("has_wiki") is True:
            counts["Wiki enabled"] += 1
    if not seen:
        raise SystemExit("No visible repositories. Check scope and permissions.")
    result = report(counts).replace(
        "GitLab to GitHub", PROVIDERS[provider] + " to GitHub"
    )
    result += "\nOnly repositories visible to this credential are counted. Sizes use provider metadata.\n"
    if provider != "gitlab":
        result += "Git LFS usage is unknown from this repository listing. Check it separately.\n"
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Assess cloud repositories or a GitLab CSV."
    )
    parser.add_argument("source", help="gitlab, azure-devops, bitbucket or a CSV path")
    parser.add_argument(
        "scope", nargs="?", help="group, organization[/project] or workspace"
    )
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--output", type=Path, help="Create a new Markdown report")
    args = parser.parse_args()
    if not 1 <= args.limit <= 10000:
        parser.error("Use a limit between 1 and 10000.")
    try:
        if args.source in PROVIDERS:
            if not args.scope:
                parser.error("A scope is required for discovery.")
            result = scan(args.source, args.scope, args.limit)
        else:
            if args.scope:
                parser.error("Unknown provider or conflicting CSV and scope.")
            path = Path(args.source).resolve(strict=True)
            if os.getenv("GITHUB_ACTIONS") == "true":
                path.relative_to(Path(os.environ["GITHUB_WORKSPACE"]).resolve())
            if not path.is_file() or path.suffix.lower() != ".csv":
                raise ValueError
            result = report(summarize(path))
        if args.output:
            with os.fdopen(
                os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                "w",
                encoding="utf-8",
            ) as out:
                out.write(result)
    except HTTPError as exc:
        sys.exit(
            f"Provider returned HTTP {exc.code}. Check permissions, scope and rate limits."
        )
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        csv.Error,
        HTTPException,
        RecursionError,
    ):
        sys.exit(
            "Assessment failed. Check scope, response format, connectivity and file paths."
        )
    print(result)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(result)
    if os.getenv("GITHUB_OUTPUT"):
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=os.environ["RUNNER_TEMP"],
            suffix=".md",
            delete=False,
            encoding="utf-8",
        ) as output:
            output.write(result)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as outputs:
            print(f"report={output.name}", file=outputs)


if __name__ == "__main__":
    main()
