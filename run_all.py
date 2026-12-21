#!/usr/bin/env python3
"""Runs every 15 minutes and decides what to post.

- Always: news (big headlines, each posted once).
- Always: earnings reactions (beat/miss + stock move once a big company reports; the script checks the hours).
- Weekdays after 4:10 PM Eastern: the market recap, once a day (skipped on market holidays).
- Sunday after 6 PM Eastern (or Monday before 9:30 AM if missed): earnings board + economic calendar, once a week.

Run one thing by hand:  python3 run_all.py news | reactions | recap | weekly | earnings | econ
Test the data sources without posting anything:  python3 run_all.py check
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state.json")


TRY_LATER = 75  # a script's "data source is down, retry next run" exit code: not an error


def run(script, *args):
    """True if it finished, False if it failed, None if it asked to retry next run."""
    print(f"--- {script} {' '.join(args)}", flush=True)
    rc = subprocess.run([sys.executable, os.path.join(HERE, script), *args]).returncode
    return None if rc == TRY_LATER else rc == 0


def main():
    task = (sys.argv[1] if len(sys.argv) > 1 else "auto").lower()
    if task == "check":  # dry runs only: nothing is posted, no state is saved
        results = {s: run(s, "--dry-run", *a) for s, a in
                   (("recap_bot.py", []), ("earnings_bot.py", []), ("reactions_bot.py", ["MU", "NKE"]))}
        print("check:", {k: {True: "ok", False: "FAILED", None: "retry"}[v] for k, v in results.items()})
        sys.exit(0 if all(results.values()) else 1)
    now = datetime.now(ET)
    today = now.date().isoformat()
    try:
        with open(STATE) as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {}
    ok = True

    if task in ("auto", "news"):
        ok &= run("news_bot.py") is not False

    if task in ("auto", "reactions"):
        ok &= run("reactions_bot.py") is not False

    recap_due = now.weekday() < 5 and (now.hour, now.minute) >= (16, 10) and state.get("recap") != today
    if task == "recap" or (task == "auto" and recap_due):
        done = run("recap_bot.py", *(["--force"] if task == "recap" else []))
        ok &= done is not False
        if done and task == "auto":
            state["recap"] = today

    monday = None
    if now.weekday() == 6 and now.hour >= 18:
        monday = (now + timedelta(days=1)).date().isoformat()
    elif now.weekday() == 0 and (now.hour, now.minute) < (9, 30):
        monday = today
    weekly = task == "weekly" or (task == "auto" and monday and state.get("weekly") != monday)
    if weekly or task in ("earnings", "econ"):
        # Each half is posted once per week: if the earnings board has to retry, the econ calendar isn't re-posted.
        parts = state.get("weekly_parts", {}) if task == "auto" else {}
        earnings = True if task == "econ" or parts.get("earnings") == monday else run("earnings_bot.py")
        econ = True if task == "earnings" or parts.get("econ") == monday else run("econ_bot.py")
        ok &= earnings is not False and econ is not False
        if task == "auto":
            if earnings:
                parts["earnings"] = monday
            if econ:
                parts["econ"] = monday
            state["weekly_parts"] = parts
            if earnings and econ:
                state["weekly"] = monday

    with open(STATE, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
