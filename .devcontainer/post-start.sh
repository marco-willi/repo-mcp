#!/bin/bash
# Post-start command: Runs every time the container starts

set -e

echo "Running post-start tasks..."

echo ""
echo "Python: $(python3 --version)"
echo "uv:     $(uv --version)"
echo "Node:   $(node --version)"
echo "claude: $(claude --version 2>/dev/null || echo 'not found')"
echo "pi:     $(pi --version 2>/dev/null || echo 'not found')"

echo ""
echo "Container ready! Run \`claude\` or \`pi\` to start an agent."
