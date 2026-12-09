"""GitHub adapters for disposable onboarding pilots; no import-time requests.

The gh credential store owns authentication. No token enters project/state data.
New invitations require authenticated organization 2FA-policy readback. GitHub
enforces it at acceptance; invitation issuance is not accepted access evidence.
"""
import base64
import copy
from datetime import datetime, timezone
import json
import re
import subprocess
import time

from ci.config import validate_project
from readme.badges import invalidated


def identity(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise ValueError("Expected organization/repository identity")
    return value


class GithubError(ValueError):
    """A non-success HTTP status; the status lets callers retry only what is safe to retry."""

    def __init__(self, code):
        super().__init__("GitHub request failed (HTTP " + str(code) + "); state not advanced")
        self.code = code


class Gh:
    def request(self, method, endpoint, body=None):
        command = ["gh", "api", "--hostname", "github.com", "--include", "--method", method, endpoint]
        if body is not None:
            command += ["--input", "-"]
        try:
            result = subprocess.run(command, input=json.dumps(body) if body is not None else None,
                                    capture_output=True, text=True, timeout=90)
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError("GitHub request unavailable; no absence or success inferred") from None
        # gh --include emits the HTTP status and headers before the JSON body.
        match = re.search(r"HTTP/[^ ]+ (\d{3})[^\n]*\n", result.stdout)
        if not match:
            raise ValueError("GitHub response status unavailable; check gh authentication")
        code = int(match[1])
        payload = result.stdout[match.end():].replace("\r\n", "\n").split("\n\n", 1)
        text = payload[1].strip() if len(payload) == 2 else ""
        try:
            value = json.loads(text) if text else None
        except json.JSONDecodeError:
            raise ValueError("GitHub returned an unreadable response") from None
        if code not in (200, 201, 204, 404):
            raise GithubError(code)
        return code, value


class Settling:
    """Retries HTTP 409 while a freshly generated repository settles.

    GitHub answers 409 for a short while after template generation. Only requests
    after generation go through this wrapper; the generation POST itself is never retried.
    """

    DELAYS = (1, 2, 4, 8)

    def __init__(self, remote):
        self.remote = remote

    def request(self, method, endpoint, body=None):
        for delay in self.DELAYS:
            try:
                return self.remote.request(method, endpoint, body)
            except GithubError as error:
                if error.code != 409:
                    raise
            time.sleep(delay)
        try:
            return self.remote.request(method, endpoint, body)
        except GithubError as error:
            if error.code != 409:
                raise
            raise ValueError("GitHub still answers HTTP 409 after generation; wait a minute and rerun "
                             "--provision-pilot (the saved receipt resumes without creating another repository)") from None


def preflight(remote, owner, template):
    """Read-only check of the organization settings provisioning depends on.

    Reports every missing setting with its click path; it never changes a setting.
    The organization 2FA requirement is UI-only: GitHub accepts the REST PATCH and ignores it.
    """
    problems = []
    code, org = remote.request("GET", "orgs/" + owner)
    if code != 200 or org.get("two_factor_requirement_enabled") is not True:
        problems.append("Organization 2FA requirement is off or not visible to this account; set it in the web UI: "
                        "organization " + owner + " -> Settings -> Authentication security -> Require two-factor authentication")
    code, source = remote.request("GET", "repos/" + template)
    if code != 200:
        problems.append("Template repository " + template + " is not accessible to this account")
    elif source.get("is_template") is not True:
        problems.append("Template flag is off: " + template + " -> Settings -> General -> Template repository")
    return problems, source


def github_account(remote, expected_login=None):
    code, user = remote.request("GET", "user")
    if code != 200 or not isinstance(user, dict) or not user.get("login"):
        raise ValueError("Authenticated GitHub account unavailable")
    if expected_login and user["login"].lower() != expected_login.lower():
        raise ValueError("Authenticated GitHub account differs from saved student identifier")
    return {"login": user["login"], "id": user.get("id"),
            "two_factor": "verified" if user.get("two_factor_authentication") is True else
                          "disabled" if user.get("two_factor_authentication") is False else "unavailable",
            "method": "github_authenticated_user", "checked_at": datetime.now(timezone.utc).isoformat()}


def inspect_repository(remote, repository):
    repository = identity(repository)
    code, data = remote.request("GET", "repos/" + repository)
    if code == 404:
        return {"status": "pending", "reason": "missing_or_inaccessible", "repository": repository}
    if not isinstance(data, dict) or data.get("full_name", "").lower() != repository.lower():
        raise ValueError("Repository identity mismatch")
    return {"status": "observed", "repository": repository, "id": data.get("id"),
            "private": data.get("private") is True, "permissions": data.get("permissions", {}),
            "checked_at": datetime.now(timezone.utc).isoformat(), "method": "github_repository"}


def inspect_access(remote, repository, username):
    repository = identity(repository)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", username):
        raise ValueError("Invalid collaborator username")
    code, data = remote.request("GET", "repos/" + repository + "/collaborators/" + username + "/permission")
    if code == 200:
        login = data.get("user", {}).get("login", "")
        if login.lower() != username.lower():
            raise ValueError("Collaborator identity mismatch")
        role = data.get("role_name", data.get("permission"))
        return {"repository": repository, "user": username, "status": "observed",
                "role": role, "matches_student_write": role == "write",
                "outside_collaborator": "not_proven_by_effective_permission",
                "two_factor": "not_proven_by_permission", "method": "github_collaborator_permission"}
    return {"repository": repository, "user": username, "status": "pending",
            "reason": "access_missing_or_inaccessible", "invitation": "not_inferred"}


def invite_pilot(remote, repository, username, *, execute=False):
    repository = identity(repository)
    owner, name = repository.split("/")
    if owner != "FTSRG-BCLab-TDK" or not name.startswith("onboarding-pilot-"):
        raise ValueError("Invitations are pilot-only until disposable acceptance/access checks pass")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", username):
        raise ValueError("Invalid collaborator username")
    if not execute:
        return {"status": "planned", "repository": repository, "user": username,
                "permission": "write", "requires": "authenticated org-required-2FA readback"}
    actor = github_account(remote)
    code, membership = remote.request("GET", "orgs/" + owner + "/memberships/" + actor["login"])
    if code != 200 or membership.get("state") != "active" or membership.get("role") != "admin":
        raise ValueError("Pilot invitations require authenticated organization owner")
    code, org = remote.request("GET", "orgs/" + owner)
    if code != 200 or org.get("two_factor_requirement_enabled") is not True:
        raise ValueError("Organization 2FA enforcement is absent or unknown; invitation blocked")
    repo = inspect_repository(remote, repository)
    if repo.get("private") is not True or repo.get("permissions", {}).get("admin") is not True:
        raise ValueError("Private repository and advisor admin access must be observed before inviting")
    code, membership = remote.request("GET", "orgs/" + owner + "/memberships/" + username)
    if code != 404:
        raise ValueError("Invitee is an organization member or membership is unclear; outside-only grant requires review")
    access = inspect_access(remote, repository, username)
    if access["status"] == "observed" and access.get("role") not in (None, "none"):
        if not access.get("matches_student_write"):
            raise ValueError("Existing access differs from student write; refusing to change it")
        return {**access, "status": "accepted", "outside_collaborator": "verified_nonmember",
                "org_2fa_required": True, "actor": actor["login"]}
    # Resume without re-sending an already pending invitation.
    for page in range(1, 101):
        code, invitations = remote.request("GET", "repos/" + repository + "/invitations?per_page=100&page=" + str(page))
        if code != 200 or not isinstance(invitations, list):
            raise ValueError("Pending invitations unavailable; refusing duplicate invitation")
        for invitation in invitations:
            if invitation.get("invitee", {}).get("login", "").lower() == username.lower():
                if invitation.get("permissions") not in ("write", "push"):
                    raise ValueError("Existing invitation has a different permission")
                return {"status": "pending", "repository": repository, "user": username,
                        "invitation_id": invitation["id"], "org_2fa_required": True}
        if len(invitations) < 100:
            break
    else:
        raise ValueError("Invitation pagination limit reached; no mutation performed")
    code, invitation = remote.request("PUT", "repos/" + repository + "/collaborators/" + username, {"permission": "push"})
    if code not in (201, 204):
        raise ValueError("Invitation response is not successful; re-observe before retry")
    return {"status": "pending", "repository": repository, "user": username,
            "invitation_id": invitation.get("id") if isinstance(invitation, dict) else None,
            "org_2fa_required": True, "actor": actor["login"],
            "next_action": "Student accepts after enabling 2FA; rerun to verify accepted write access"}


def read_content(remote, repository, path, ref=None):
    endpoint = "repos/" + repository + "/contents/" + path
    code, data = remote.request("GET", endpoint + ("?ref=" + ref if ref else ""))
    if code != 200 or data.get("encoding") != "base64":
        raise ValueError("Repository content unavailable: " + path)
    return data, base64.b64decode(data["content"]).decode()


def tree(remote, repository, ref):
    code, data = remote.request("GET", "repos/" + repository + "/git/trees/" + ref + "?recursive=1")
    if code != 200 or data.get("truncated") is not False or not isinstance(data.get("tree"), list):
        raise ValueError("Complete generation tree unavailable")
    return {item["path"]: (item["mode"], item["sha"]) for item in data["tree"] if item["type"] != "tree"}


def provision_pilot(remote, config, template, root, *, execute=False, prior=None, persist=None):
    repository, template = identity(config["repository"]), identity(template)
    owner, name = repository.split("/")
    if owner != "FTSRG-BCLab-TDK" or not name.startswith("onboarding-pilot-") or repository == template:
        raise ValueError("Provisioning is pilot-only until a disposable pilot passes; use FTSRG-BCLab-TDK/onboarding-pilot-NAME")
    desired = copy.deepcopy(config)
    desired.update(repository=repository, role="project")
    validate_project(desired, root)
    if not execute:
        return {"status": "planned", "repository": repository, "template": template,
                "role": "project", "actions": ["verify advisor identity and owner role",
                    "preflight organization-required 2FA and the template flag",
                    "create private repository if absent",
                    "write project identity and both README status blocks in one commit",
                    "enable immutable releases", "read back and verify"]}
    actor = github_account(remote)
    code, member = remote.request("GET", "orgs/" + owner + "/memberships/" + actor["login"])
    if code != 200 or member.get("state") != "active" or member.get("role") != "admin":
        raise ValueError("Repository creation requires verified active organization owner")
    problems, source = preflight(remote, owner, template)
    if problems:
        raise ValueError("Provisioning preflight failed; nothing was changed:\n- " + "\n- ".join(problems))
    # Persist the immutable source before generation: GitHub generation has no ref
    # parameter, so the generated snapshot must independently match this tree.
    if prior:
        if prior.get("repository") != repository or prior.get("template") != template:
            raise ValueError("Provision receipt identity conflict")
        baseline = prior.get("template_baseline_sha")
        if not isinstance(baseline, str) or not re.fullmatch(r"[0-9a-f]{40}", baseline):
            raise ValueError("Prior receipt has no proven generation baseline")
    else:
        code, commit = remote.request("GET", "repos/" + template + "/commits/" + source.get("default_branch", "main"))
        baseline = commit.get("sha") if code == 200 else None
        if not isinstance(baseline, str) or not re.fullmatch(r"[0-9a-f]{40}", baseline):
            raise ValueError("Template baseline unavailable")
    _, source_text = read_content(remote, template, "project.json", baseline)
    source_config = json.loads(source_text)
    validate_project(source_config, root)
    for field in set(desired) - {"role", "repository", "metadata"}:
        if source_config[field] != desired[field]:
            raise ValueError("Template/component configuration drift; no repository created")
    if source_config["role"] != "template" or any(desired["metadata"].get(k) != v for k, v in source_config["metadata"].items()):
        raise ValueError("Source template metadata must be retained unchanged")
    # New expectations may describe unchanged source; existing template metadata
    # must remain identical. No paper text is changed by provisioning.
    for macro, item in desired["metadata"].items():
        if macro in source_config["metadata"]:
            if item != source_config["metadata"][macro]:
                raise ValueError("Template metadata replacement requires local review")
        else:
            _, paper = read_content(remote, template, desired["paper_main"], baseline)
            from setup import declaration
            start, end = declaration(paper, macro)
            if item != {"expected": paper[start:end], "value": paper[start:end]}:
                raise ValueError("Metadata expectation differs from template source")
    readmes = {}
    for path in ("README.md", "paper/README.md"):
        _, original = read_content(remote, template, path, baseline)
        readmes[path] = (original, invalidated(original))
    expected_tree = tree(remote, template, baseline)
    journal = {"status": "prepared", "repository": repository, "template": template,
               "template_baseline_sha": baseline}
    if persist is None:
        raise ValueError("Provisioning requires durable receipt persistence before creation")
    if not prior:
        persist(journal)
    code, target = remote.request("GET", "repos/" + repository)
    if code == 404:
        # Only a verified org owner reaches this absence/create path.
        remote.request("POST", "repos/" + template + "/generate",
                       {"owner": owner, "name": name, "private": True, "include_all_branches": False})
        code, target = Settling(remote).request("GET", "repos/" + repository)
    if (code != 200 or target.get("full_name", "").lower() != repository.lower()
            or target.get("private") is not True or target.get("archived")
            or target.get("owner", {}).get("login", "").lower() != owner.lower()
            or target.get("template_repository", {}).get("full_name", "").lower() != template.lower()):
        raise ValueError("Existing/generated repository conflicts with private owner/template requirements")
    remote = Settling(remote)
    branch = target.get("default_branch", "main")
    code, head = remote.request("GET", "repos/" + repository + "/commits/" + branch)
    observed_tree = tree(remote, repository, head["sha"])
    mutable = {"project.json", "README.md", "paper/README.md"}
    if {k: v for k, v in expected_tree.items() if k not in mutable} != {k: v for k, v in observed_tree.items() if k not in mutable}:
        raise ValueError("Generated contents do not match captured template baseline")
    for path in mutable:
        if path not in expected_tree or path not in observed_tree or expected_tree[path][0] != observed_tree[path][0]:
            raise ValueError("Generated mutable-file modes differ from baseline")
    # Preflight all mutable files before the single initialization commit.
    endpoint = "repos/" + repository + "/contents/project.json"
    code, content = remote.request("GET", endpoint)
    if code != 200 or content.get("encoding") != "base64":
        raise ValueError("Generated project config not ready; rerun without creating another repository")
    try:
        observed = json.loads(base64.b64decode(content["content"]))
    except (ValueError, KeyError):
        raise ValueError("Generated project config is unreadable") from None
    validate_project(observed, root)
    writes = {}
    if observed != desired:
        # Only untouched template initialization or exact desired retry is allowed.
        if observed != source_config:
            raise ValueError("Remote project config has independent edits; refusing to overwrite")
        writes["project.json"] = json.dumps(desired, indent=2) + "\n"
    for path in ("README.md", "paper/README.md"):
        original, replacement = readmes[path]
        content, observed_text = read_content(remote, repository, path)
        if observed_text not in (original, replacement):
            raise ValueError("Remote README has independent edits")
        if observed_text != replacement:
            writes[path] = replacement
    if writes:
        # One commit for all three files: separate commits each start CI runs that
        # later report "Producer is stale relative to default branch".
        code, written_tree = remote.request("POST", "repos/" + repository + "/git/trees", {
            "base_tree": head["commit"]["tree"]["sha"],
            "tree": [{"path": path, "mode": observed_tree[path][0], "type": "blob", "content": text}
                     for path, text in sorted(writes.items())]})
        code, commit = remote.request("POST", "repos/" + repository + "/git/commits", {
            "message": "Initialize private student project identity and status",
            "tree": written_tree["sha"], "parents": [head["sha"]]})
        # Fast-forward only: a concurrent push to the branch fails instead of being overwritten.
        remote.request("PATCH", "repos/" + repository + "/git/refs/heads/" + branch,
                       {"sha": commit["sha"], "force": False})
    for path in ("README.md", "paper/README.md"):
        _, verified_text = read_content(remote, repository, path)
        if verified_text != readmes[path][1]:
            raise ValueError("README initialization was not verified; retry with saved receipt")
    code, verified = remote.request("GET", endpoint)
    if code != 200 or json.loads(base64.b64decode(verified["content"])) != desired:
        raise ValueError("Project configuration write was not verified; retry by observing current state")
    # Zenodo releases need immutable releases; template generation does not copy the setting.
    releases = "repos/" + repository + "/immutable-releases"
    code, setting = remote.request("GET", releases)
    if code != 200 or not isinstance(setting, dict) or setting.get("enabled") is not True:
        remote.request("PUT", releases)
        code, setting = remote.request("GET", releases)
        if code != 200 or not isinstance(setting, dict) or setting.get("enabled") is not True:
            raise ValueError("Immutable releases were not verified as enabled; rerun to observe current state")
    return {"status": "verified", "repository": repository, "repository_id": target["id"],
            "template_baseline_sha": baseline, "generation_tree_verified": True,
            "role": "project", "config_blob": verified["sha"], "actor": actor["login"],
            "immutable_releases": True,
            "checked_at": datetime.now(timezone.utc).isoformat(), "template": template,
            "access": "pending_2fa_and_invitation", "method": "github_api_readback"}
