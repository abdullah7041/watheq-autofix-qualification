"""Require the effective main rules, including an explicit bypass inventory."""
import json
import os
from incident import gh

SANDBOX = "abdullah7041/watheq-autofix-qualification"


def protected(effective, rulesets, sandbox=False):
    active = {rule.get("ruleset_id") for rule in effective}
    review = ci = False
    for item in rulesets:
        if item.get("enforcement") != "active" or item["id"] not in active:
            continue
        actors = item.get("bypass_actors")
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
            review |= "update" in rules and actors == [
                {"actor_type": "RepositoryRole", "actor_id": 5, "bypass_mode": "pull_request"}]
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
