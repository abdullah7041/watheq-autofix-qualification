"""Require the effective main rules, including an explicit bypass inventory."""
import json
import os
from datetime import datetime
from incident import gh

SANDBOX = "abdullah7041/watheq-autofix-qualification"
ADMIN = {"actor_type": "RepositoryRole", "actor_id": 5, "bypass_mode": "pull_request"}
# GitHub hides bypass lists from job tokens. These exact revisions were inspected
# with owner access. Any edit, including a bypass change, invalidates the pin.
REVIEWED = {
    28773268: ("2026-12-04T18:28:11.389Z", []),
    28836833: ("2026-12-12T01:08:54.853Z", [ADMIN]),
    28836827: ("2026-12-05T22:27:18.963Z", []),
}


def actors_for(item):
    if "bypass_actors" in item:
        return item["bypass_actors"]
    if item["id"] in REVIEWED and item.get("updated_at"):
        stamp, actors = REVIEWED[item["id"]]
        if datetime.fromisoformat(item["updated_at"]) == datetime.fromisoformat(stamp):
            return actors
    return None


def protected(effective, rulesets, sandbox=False):
    active = {rule.get("ruleset_id") for rule in effective}
    review = ci = False
    for item in rulesets:
        if item.get("enforcement") != "active" or item["id"] not in active:
            continue
        actors = actors_for(item)
        if not isinstance(actors, list):
            continue
        rules = {rule["type"]: rule.get("parameters", {}) for rule in item["rules"]}
        checks = rules.get("required_status_checks", {}).get("required_status_checks", [])
        if not actors and any(c.get("context") == "quality" and c.get("integration_id") == 15368 for c in checks):
            ci = True
        params = rules.get("pull_request", {})
        if params.get("required_approving_review_count", 0) < 1 or not params.get("dismiss_stale_reviews_on_push"):
            continue
        if sandbox:
            review |= not actors and params.get("require_last_push_approval") is True
        else:
            review |= "update" in rules and actors == [ADMIN]
    return review and (sandbox or ci)


def require_policy():
    repo = os.environ["GITHUB_REPOSITORY"]
    if repo not in (SANDBOX, "abdullah7041/resume-customizer"):
        raise ValueError("Unexpected repository")
    effective = json.loads(gh("api", f"repos/{repo}/rules/branches/main"))
    ids = {rule["ruleset_id"] for rule in effective if rule["type"] in ("pull_request", "required_status_checks")}
    rulesets = [json.loads(gh("api", f"repos/{repo}/rulesets/{int(identifier)}")) for identifier in ids]
    if not protected(effective, rulesets, repo == SANDBOX):
        raise SystemExit("policy_unverified: effective review, CI or bypass inventory unavailable")


if __name__ == "__main__":
    require_policy()
