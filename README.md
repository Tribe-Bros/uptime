# uptime

Uptime checks for Tribe Brothers sites. It runs on GitHub Actions and needs no third-party account.

- **What:** every 10 minutes, each URL in [`urls.txt`](urls.txt) must return HTTP 200 within 10 s.
- **Alert:** a URL that fails **2 checks in a row**. A failure is rechecked 60 s later in the same run, so one run can confirm an outage. Then it:
  1. fails the workflow run. GitHub emails the person who owns the schedule, which is whoever last edited the workflow file.
  2. opens (or updates) one issue titled `DOWN: <url>`, assigned to the people in [`assignees.txt`](assignees.txt). Assignees and repo watchers get an email.
- **Recovery:** the next passing check comments on the issue and closes it.

## Get the alerts
Add your GitHub username to `assignees.txt`, and/or watch this repo (**Watch → All Activity**). Keep GitHub email notifications for Actions and for watched repos turned on (Settings → Notifications).

## Add or remove a URL
Edit `urls.txt` (one URL per line) and commit to `main`.

## Test the alert path
Actions → uptime → Run workflow → `test_url` = a URL that returns non-200. One run is enough: it fails, rechecks 60 s later, then fails the run and opens the issue. Easy test URL: `https://api.github.com/repos/Tribe-Bros/uptime/contents/test/canary.txt`. Delete `test/canary.txt` and it returns 404. Then make the URL return 200 (restore the file) and run again (or wait for the next scheduled run) to close the issue. Test runs check only `test_url` and leave the real sites' state alone.

## Error alerts (PostHog)
PostHog error tracking (EU project 411646) alerts on a **new issue** and on a **spiking issue**. The PostHog GitHub app opens an issue here titled `ERROR: ...`, and [`error-alert.yml`](.github/workflows/error-alert.yml) assigns it to the people in `assignees.txt` within seconds, so they get an email. The issue holds only the error name and a link to PostHog. Stack traces stay in PostHog, because this repo is public. Close the issue once it is handled.

## Notes
- The repo is public on purpose. On the free plan a private repo gets 2,000 Actions minutes a month, and this needs about 4,300. Public repos get unlimited free minutes. The repo contains only URLs that are already public, and no secrets.
- GitHub throttles scheduled runs hard. The schedule asks for every 10 minutes, but in the first week runs came every 4–7 hours. Expect detection to take that long. Use this as a backstop, not a pager.
- State (the consecutive-failure count) is carried between runs in the Actions cache.
- GitHub pauses scheduled workflows after 60 days with no activity in the repo. The keepalive step pushes an empty commit after 50 quiet days.
