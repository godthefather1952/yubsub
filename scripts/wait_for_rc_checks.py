"""Wait for successful CI builds for *this exact* YUBSUB RC commit.

This is run by a GitHub Actions prerelease publisher. It refuses to package
stale or failed artifacts from a prior SHA.
"""
import json
import os
from pathlib import Path
import sys
import time
from urllib.request import Request, urlopen

REQUIRED = {
    "YUBSUB checks": "checks",
    "Yubsub tests": "tests",
    "Build standalone YUBSUB for macOS": "mac",
    "Build YUBSUB for Windows": "windows",
    "Build YUBSUB for ChromeOS Linux": "chromeos",
}


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    commit = os.environ["GITHUB_SHA"]
    token = os.environ["GH_TOKEN"]
    endpoint = "https://api.github.com/repos/" + repo + "/actions/runs?head_sha=" + commit + "&per_page=100"
    deadline = time.monotonic() + 1050
    while time.monotonic() < deadline:
        request = Request(endpoint, headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "YUBSUB-RC-Publisher",
        })
        with urlopen(request, timeout=25) as response:
            payload = json.load(response)
        runs = {}
        for item in payload.get("workflow_runs", []):
            if item.get("head_sha") != commit or item.get("event") != "pull_request":
                continue
            name = item.get("name")
            if name in REQUIRED and name not in runs:
                runs[name] = item
        failures = [
            name for name, run in runs.items()
            if run.get("status") == "completed" and run.get("conclusion") != "success"
        ]
        if failures:
            print("Release candidate refused: CI failed: " + ", ".join(failures), flush=True)
            return 1
        ready = len(runs) == len(REQUIRED) and all(
            runs[name].get("status") == "completed"
            and runs[name].get("conclusion") == "success"
            for name in REQUIRED
        )
        if ready:
            output = {key: int(runs[name]["id"]) for name, key in REQUIRED.items()}
            Path("ci-runs.json").write_text(
                json.dumps({"sha": commit, "runs": output}, indent=2) + "\n",
                encoding="utf-8",
            )
            print("Verified five green workflows for " + commit, flush=True)
            print(json.dumps(output), flush=True)
            return 0
        current = {name: [runs[name].get("status"), runs[name].get("conclusion")]
                   if name in runs else ["not-started", None] for name in REQUIRED}
        print("Waiting for SHA-matched CI: " + json.dumps(current), flush=True)
        time.sleep(20)
    print("Release candidate refused: timed out waiting for green workflows", flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
