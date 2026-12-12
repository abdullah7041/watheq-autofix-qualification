"""Trusted workflow steps. Only allowlisted incident metadata crosses the Sentry boundary."""
import hashlib
import math
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
SIGNALS = json.loads((ROOT / "src/types/autofix-signals.json").read_text())
KINDS = {"Error", "TypeError", "ReferenceError", "RangeError", "SyntaxError", "AbortError", "TimeoutError"}


def incident():
    issue, release, signal, kind = (os.environ[k] for k in ("ISSUE", "RELEASE", "SIGNAL", "KIND"))
    if not (re.fullmatch(r"\d{1,20}", issue) and re.fullmatch(r"[0-9a-f]{40}|unknown", release)
            and signal in ["refresh-assessment", *SIGNALS["browser"], *SIGNALS["functions"], *SIGNALS["outcomes"]] and kind in KINDS):
        raise ValueError("Invalid incident metadata")
    return issue, release, signal, kind


def output(name, value):
    if "\n" in str(value) or "\r" in str(value):
        raise ValueError("Invalid step output")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        print(f"{name}={value}", file=stream)


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True).strip()


def source_location():
    _, release, _, _ = incident()
    value = os.getenv("LOCATION", "")
    if re.fullmatch(r"[0-9a-f]{64}:[1-9]\d{0,5}", value):
        digest, line = value.split(":")
        paths = subprocess.check_output(["git", "ls-tree", "-rz", "--name-only", release, "src", "netlify"])
        for path in paths.split(b"\0"):
            if hashlib.sha256(path).hexdigest() == digest:
                return print(f"{path.decode()}:{line}")
    print("No mapped application frame")


def refs(repo, path):
    return json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo}/git/matching-refs/tags/{path}?per_page=100"))


def write_ref(repo, tag):
    gh("api", "--method", "POST", f"repos/{repo}/git/refs", "-f", "ref=refs/tags/" + tag,
       "-f", "sha=" + os.environ["GITHUB_SHA"])


def decision(reason, accepted=False):
    issue, _, _, _ = incident()
    print(json.dumps({"issue": issue, "outcome": reason, "pr": None}))
    output("new", "true" if accepted else "false")


def consecutive_failures(pages, reset_after):
    results = []
    for page in pages:
        for ref in page:
            match = re.fullmatch(r"refs/tags/autofix-result/(\d+)-(\d+)-(failed|success)", ref["ref"])
            if match:
                run, attempt = map(int, match.group(1, 2))
                if run > reset_after:
                    results.append((run, attempt, match[3]))
    failures = 0
    for _, _, outcome in sorted(results, reverse=True):
        if outcome == "success":
            break
        failures += 1
    return failures


def reserve_month(repo):
    # An interrupted/ambiguous run retains its full allowance until the monthly reset.
    prefix = "autofix-reserve/" + datetime.now(timezone.utc).strftime("%Y-%m") + "/"
    prior = {item["ref"] for page in refs(repo, prefix) for item in page}
    if len(prior) >= 10:
        return False
    write_ref(repo, prefix + os.environ["GITHUB_RUN_ID"])
    return True


def claim(preview=False):
    from contracts import family
    issue, release, signal, _ = incident()
    repo = os.environ["GITHUB_REPOSITORY"]
    prefix = f"codex/autofix-{issue}-"
    if os.getenv("AUTOFIX_ENABLED") != "true":
        return decision("disabled")
    if not family(signal):
        return decision("diagnosis_only")
    if release == "unknown":
        return decision("unknown_release")
    results = refs(repo, "autofix-result/")
    if consecutive_failures(results, int(os.getenv("AUTOFIX_RESET_AFTER_RUN") or "0")) >= 3:
        return decision("circuit_open")
    # One workflow queue serializes the PR cap, claims and publication.
    pulls = json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo}/pulls?state=open&per_page=100"))
    heads = [p["head"]["ref"] for page in pulls for p in page
             if (p["head"]["repo"] or {}).get("full_name") == repo and re.match(r"^codex/autofix-[0-9]+-", p["head"]["ref"])]
    if any(head.startswith(prefix) for head in heads):
        return decision("existing_pr")
    if len(heads) >= 3:
        return decision("pr_cap")
    run_id = os.environ["GITHUB_RUN_ID"]
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"])
    # Sentry issue ID identifies the fingerprint group inside the configured project.
    project = os.environ["AUTOFIX_SENTRY_PROJECT"]
    if not re.fullmatch(r"\d{1,20}", project):
        raise ValueError("Invalid Sentry project configuration")
    key = f"autofix-claim/{project}/{issue}/"
    previous = {item["ref"].removeprefix("refs/tags/" + key)
                for page in refs(repo, key) for item in page}
    if attempt != 1 or previous:
        return decision("duplicate_or_attempt_limit")
    if preview:
        return decision("eligible", True)
    if repo == "abdullah7041/resume-customizer" and not reserve_month(repo):
        return decision("budget_exhausted")
    write_ref(repo, f"{key}{run_id}-{attempt}")
    return decision("claimed", True)


def budget_status(data):
    cap, remaining = data.get("limit"), data.get("limit_remaining")
    if (data.get("limit_reset") != "monthly" or type(cap) not in (float, int) or not 0 < cap <= 5
            or data.get("include_byok_in_limit") is not True or type(remaining) not in (float, int)):
        return "budget_unconfirmed"
    if not math.isfinite(remaining) or remaining > cap:
        return "budget_unconfirmed"
    return "ready" if remaining >= 0.50 else "budget_exhausted"


def budget():
    try:
        request = Request("https://openrouter.ai/api/v1/key",
                          headers={"Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"]})
        with urlopen(request, timeout=10) as response:
            status = budget_status(json.load(response)["data"])
    except (OSError, KeyError, ValueError):
        status = "budget_unconfirmed"
    output("status", status)
    print(status)


def telegram(message):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    data = json.dumps({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": message,
                       "link_preview_options": {"is_disabled": True}}).encode()
    request = Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data,
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=15) as response:
            if json.load(response).get("ok") is not True:
                raise ValueError("Telegram rejected the report")
    except (OSError, ValueError) as error:
        raise RuntimeError("Telegram delivery failed; see the Actions summary") from None


STATUS = {
    "budget_exhausted": "The monthly repair budget is exhausted or cannot cover the next reservation.",
    "budget_unconfirmed": "Could not confirm a dedicated OpenRouter key capped at $5 monthly. Investigation paused.",
    "policy_unverified": "Main has no verified pull request rule. Configure a ruleset with no repair identity bypass.",
    "unknown_release": "The event did not identify a deployed commit on main. Investigation needs a release SHA.",
    "unreproduced": "A regression could not be reproduced and fixed with sample data.",
    "upstream": "Investigation points to an external service. The application fix is unverified.",
    "unverified": "The isolated repair or its independent checks did not complete successfully.",
    "verification_failed": "The candidate failed independent verification. No pull request was opened. The run contains the failed check.",
    "stale": "The verified change no longer applies to the reviewed main revision. Re-run the investigation.",
    "publication_failed": "The repair passed its checks but GitHub publication failed.",
}

OUTCOMES = {
    "feed_load_failed": "The job feed could not load.",
    "feed_verification_failed": "Job verification failed while the user was checking matches.",
    "job_handoff_missing": "The selected job description did not reach tailoring.",
    "job_handoff_mismatch": "Tailoring received a different job description.",
    "pdf_corrupt": "The CV export returned an empty or unreadable file.",
    "pdf_blank": "The exported CV appeared blank.",
    "pdf_raster_only": "The CV exported as an image without extractable text.",
    "pdf_text_mismatch": "The exported text did not match the CV preview.",
    "pdf_verification_failed": "Watheq could not verify the exported CV.",
    "pdf_export_failed": "The CV export failed.",
}


def report():
    issue, release, signal, kind = incident()
    repo = os.environ["GITHUB_REPOSITORY"]
    run = f"https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    pr = os.environ.get("PR_URL", "")
    has_pr = bool(re.fullmatch(r"https://github\.com/" + re.escape(repo) + r"/pull/\d+", pr))
    if has_pr and os.getenv("STATUS") == "draft_unconfirmed":
        status = "GitHub acknowledged the pull request. Confirm its draft state before review.\n" + pr
    elif has_pr:
        status = "Synthetic regression failed before the fix and passed afterward. Lint, types and tests passed on the PR base. Review the draft, mark it ready and obtain the required approval before merging:\n" + pr
    else:
        status = STATUS.get(os.getenv("STATUS"), STATUS["unverified"])
    description = OUTCOMES.get(signal, f"The {signal} workflow reported {kind}.")
    message = f"Watheq · Sentry issue {issue}\n{description}\nRelease: {release[:12]}\n{status}\nEvidence: {run}"
    outcome = os.getenv("STATUS", "")
    result = "failed"
    if has_pr and outcome == "ready":
        result = "success"
    elif not has_pr and outcome in {"upstream", "unreproduced", "budget_exhausted", "budget_unconfirmed",
                                    "unknown_release", "policy_unverified", "stale", "paused"}:
        result = "neutral"
    print(json.dumps({"issue": issue, "outcome": result, "pr": pr if has_pr else None, "reason": status}))
    if os.getenv("GH_TOKEN"):
        write_ref(repo, f"autofix-result/{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}-{result}")
    failures = []
    if not has_pr and os.getenv("SENTRY_COMMENT_TOKEN"):
        try:
            sentry_comment(issue, message)
        except (OSError, ValueError):
            failures.append("Sentry diagnosis delivery failed")
    try:
        send_report(message)
    except (OSError, RuntimeError, ValueError):
        failures.append("Telegram delivery failed")
    if failures:
        raise RuntimeError("; ".join(failures))


def sentry_comment(issue, message):
    url = f"https://sentry.io/api/0/issues/{issue}/comments/"
    headers = {"Authorization": "Bearer " + os.environ["SENTRY_COMMENT_TOKEN"], "Content-Type": "application/json"}
    # Deterministic run URL allows a retry to reconcile a lost acknowledgement.
    evidence = message.rsplit("Evidence: ", 1)[-1]
    with urlopen(Request(url, headers=headers), timeout=12) as result:
        activity = json.load(result)
    if any(evidence in (entry.get("data", {}).get("text") or "") for entry in activity):
        return
    with urlopen(Request(url, headers=headers, data=json.dumps({"text": message}).encode()), timeout=12):
        pass


def send_report(message):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        print(message, file=stream)
    if os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
        telegram(message)


if __name__ == "__main__":
    {"claim": claim, "preview": lambda: claim(True), "budget": budget,
     "report": report, "location": source_location}[sys.argv[1]]()
