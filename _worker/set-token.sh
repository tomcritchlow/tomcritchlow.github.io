#!/bin/sh
# Stores the GitHub token that is on the clipboard as the Worker's GITHUB_TOKEN secret.
# Copy the token first, then run this. It refuses anything that does not look like a token.
cd "$(dirname "$0")" || exit 1
PATH="$HOME/.local/share/fnm/node-versions/v24.22.3/installation/bin:$PATH"
case "$(pbpaste)" in
  github_pat_*[!A-Za-z0-9_]*|"") echo "The clipboard does not hold a GitHub token. Copy the token, then run this again."; exit 1 ;;
  github_pat_*) pbpaste | npx --yes wrangler@latest secret put GITHUB_TOKEN 2>&1 | grep -i "success\|error" ;;
  *) echo "The clipboard does not hold a GitHub token. Copy the token, then run this again."; exit 1 ;;
esac
