#!/usr/bin/env python3
"""Uptime check for Tribe Brothers sites.

Scheduled every 10 minutes from GitHub Actions (GitHub often runs it far
less often). For each URL:
  - up   = HTTP 200 (after redirects) within TIMEOUT seconds
  - down = anything else, two checks in a row. A failed URL is rechecked
           RECHECK_DELAY seconds later in the same run, so one run can confirm
           an outage without waiting for the next scheduled run. The failure
           count is also carried between runs in state/state.json via the
           Actions cache.

When a URL is confirmed down, this script opens (or updates) one issue
titled "DOWN: <url>" and exits 1 so the run fails and GitHub emails.
When the URL is up again, it comments and closes the issue.

Standard library only. Needs GITHUB_TOKEN and GITHUB_REPOSITORY.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

TIMEOUT = 10  # seconds; slower than this counts as a failure
FAILS_TO_ALERT = 2  # consecutive failed checks before alerting
RECHECK_DELAY = int(os.environ.get("RECHECK_DELAY", "60"))  # seconds before rechecking a failure in the same run
LABEL = "uptime"
TITLE_PREFIX = "DOWN: "
STATE_FILE = os.environ.get("STATE_FILE", "state/state.json")
URLS_FILE = os.environ.get("URLS_FILE", "urls.txt")
ASSIGNEES_FILE = os.environ.get("ASSIGNEES_FILE", "assignees.txt")
REPO = os.environ["GITHUB_REPOSITORY"]
TOKEN = os.environ["GITHUB_TOKEN"]
RUN_URL = "{}/{}/actions/runs/{}".format(
    os.environ.get("GITHUB_SERVER_URL", "https://github.com"),
    REPO,
    os.environ.get("GITHUB_RUN_ID", "0"),
)
TEST_URL = os.environ.get("TEST_URL", "").strip()


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def gh(method, path, body=None):
    req = urllib.request.Request(
        "https://api.github.com" + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": "Bearer " + TOKEN,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "tribe-uptime",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        if method == "POST" and path.endswith("/labels") and e.code == 422:
            return None  # label already exists
        raise


def check(url):
    """Return (ok, detail)."""
    start = time.monotonic()
    req = urllib.request.Request(url, headers={"User-Agent": "tribe-uptime/1.0 (+github actions)"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            r.read(256 * 1024)
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:  # timeout, DNS, TLS, connection reset ...
        return False, "error after {:.1f}s: {}".format(time.monotonic() - start, e)
    elapsed = time.monotonic() - start
    if code != 200:
        return False, "HTTP {} in {:.1f}s".format(code, elapsed)
    if elapsed > TIMEOUT:
        return False, "HTTP 200 but slow: {:.1f}s".format(elapsed)
    return True, "HTTP 200 in {:.2f}s".format(elapsed)


def read_list(path):
    try:
        with open(path) as f:
            return [l.strip() for l in f if l.strip() and not l.startswith("#")]
    except OSError:
        return []


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE) or ".", exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)


def open_issues():
    issues = gh("GET", "/repos/{}/issues?state=open&labels={}&per_page=100".format(REPO, LABEL)) or []
    return {
        i["title"][len(TITLE_PREFIX):]: i
        for i in issues
        if "pull_request" not in i and i["title"].startswith(TITLE_PREFIX)
    }


def main():
    gh("POST", "/repos/{}/labels".format(REPO), {"name": LABEL, "color": "d73a4a", "description": "Opened by the uptime check"})
    issues = open_issues()

    if TEST_URL:
        # Manual test run: only touch the test URL, leave production state alone.
        targets = [TEST_URL]
    else:
        targets = read_list(URLS_FILE)
        # Keep rechecking anything with an open DOWN issue so it can close itself.
        targets += [u for u in issues if u not in targets]

    state = load_state()

    def record(url, ok, detail):
        prev = state.get(url, {})
        fails = 0 if ok else prev.get("fails", 0) + 1
        since = prev.get("since") if (not ok and prev.get("since")) else (None if ok else now())
        state[url] = {"fails": fails, "since": since, "last": detail, "checked": now()}

    results = {}
    for url in targets:
        results[url] = check(url)
        record(url, *results[url])

    # Recheck anything that failed but is not yet confirmed down, after a short wait.
    retry = [u for u in targets if not results[u][0] and state[u]["fails"] < FAILS_TO_ALERT]
    if retry:
        print("Failed once, rechecking in {}s: {}".format(RECHECK_DELAY, ", ".join(retry)))
        time.sleep(RECHECK_DELAY)
        for url in retry:
            results[url] = check(url)
            record(url, *results[url])

    rows, down = [], []
    for url in targets:
        ok, detail = results[url]
        fails, since = state[url]["fails"], state[url]["since"]
        issue = issues.get(url)

        if ok:
            status = "up"
            if issue:
                gh("POST", "/repos/{}/issues/{}/comments".format(REPO, issue["number"]),
                   {"body": "✅ Recovered at {}: {}.\n\nRun: {}".format(now(), detail, RUN_URL)})
                gh("PATCH", "/repos/{}/issues/{}".format(REPO, issue["number"]),
                   {"state": "closed", "state_reason": "completed"})
                status = "up (recovered, closed #{})".format(issue["number"])
        elif fails >= FAILS_TO_ALERT:
            down.append(url)
            body = (
                "**{url}** is failing the uptime check.\n\n"
                "- Down since: {since} (first failed check)\n"
                "- Consecutive failed checks: {fails}\n"
                "- Last result: {detail} (checked {checked})\n"
                "- Rule: HTTP 200 within {t}s, {n} checks in a row\n"
                "- Latest run: {run}\n\n"
                "This issue closes itself when the URL passes again."
            ).format(url=url, since=since, fails=fails, detail=detail, checked=now(),
                     t=TIMEOUT, n=FAILS_TO_ALERT, run=RUN_URL)
            if issue:
                gh("PATCH", "/repos/{}/issues/{}".format(REPO, issue["number"]), {"body": body})
                status = "DOWN (updated #{})".format(issue["number"])
            else:
                new = gh("POST", "/repos/{}/issues".format(REPO),
                         {"title": TITLE_PREFIX + url, "body": body, "labels": [LABEL],
                          "assignees": read_list(ASSIGNEES_FILE)})
                status = "DOWN (opened #{})".format(new["number"])
        else:
            status = "failed once, will alert if the next check fails too"
        rows.append((url, status, detail))
        print("{} | {} | {}".format(url, status, detail))

    save_state(state)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write("| URL | Status | Result |\n|---|---|---|\n")
            for r in rows:
                f.write("| {} | {} | {} |\n".format(*r))

    if down:
        print("::error::DOWN: " + ", ".join(down))
        sys.exit(1)


if __name__ == "__main__":
    main()
