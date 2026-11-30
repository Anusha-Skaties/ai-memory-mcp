#!/bin/zsh
# Adds ai-memory to the Claude desktop app's Chat tab.
# Quit Claude completely first (Cmd+Q): the app rewrites this file while it runs.
if ps -axo comm | grep -qx "/Applications/Claude.app/Contents/MacOS/Claude"; then
  echo "Claude is still running. Quit it with Cmd+Q, then run this again."
  exit 1
fi
CONFIG="$HOME/Library/Application Support/Claude/claude_desktop_config.json"
cp "$CONFIG" "$CONFIG.bak-skillshub"
/usr/bin/python3 - "$CONFIG" "${0:A:h}/skills_hub.py" <<'EOF'
import json, sys
path, server = sys.argv[1:]
d = json.load(open(path))
servers = d.setdefault("mcpServers", {})
servers.pop("skills-hub", None)  # old name, reserved by the app
servers["ai-memory"] = {
    "command": "/Users/anushayaramala/.local/bin/uv",
    "args": ["run", "--script", server],
}
json.dump(d, open(path, "w"), indent=2)
print("Added ai-memory. Open Claude again.")
EOF
