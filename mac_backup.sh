#!/bin/bash
# Mac backup timer (runs every 15 min via launchd while the Mac is awake).
# If GitHub's own schedule hasn't run the bot in 25+ minutes, start it from here.
REPO=dhruvesh-patel13/trading-news-bot
GH=/opt/homebrew/bin/gh
last=$($GH run list -R "$REPO" --workflow bot.yml -L 1 --json createdAt -q '.[0].createdAt' 2>/dev/null)
then_s=$( [ -n "$last" ] && date -u -j -f "%Y-%m-%dT%H:%M:%SZ" "$last" +%s 2>/dev/null || echo 0 )
age=$(( $(date -u +%s) - then_s ))
if [ "$age" -gt 1500 ]; then
  $GH workflow run bot.yml -R "$REPO" -f task=auto && echo "$(date '+%F %T') last run ${age}s ago, started one"
fi
