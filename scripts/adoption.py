"""Print a private baseline using the authenticated GitHub CLI. No uploads or tracking pixels."""
import json
import subprocess
from datetime import datetime, timezone


def api(path):
    return json.loads(subprocess.check_output(
        ["gh", "api", "repos/HarshDubey23/SELLABLE" + path], encoding="utf-8"))


def main():
    repo = api("")
    views = api("/traffic/views")
    clones = api("/traffic/clones")
    result = {
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "stars_now": repo["stargazers_count"],
        "forks_now": repo["forks_count"],
        "homepage": repo["homepage"],
        "github_last_14_days": {
            "views": views["count"], "unique_visitors": views["uniques"],
            "clones": clones["count"], "unique_cloners": clones["uniques"],
            "referrers": api("/traffic/popular/referrers"),
            "paths": api("/traffic/popular/paths"),
        },
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
