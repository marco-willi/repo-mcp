#!/bin/bash
# Python environment setup (uv). Called by post-create.sh; safe to re-run after editing
# pyproject.toml: `bash .devcontainer/setup-env.sh`.
set -e

cd /workspace

# Creates .venv/ in-project and installs the default dependency groups (see
# [tool.uv] default-groups in pyproject.toml). Also writes uv.lock on first run.
uv sync

# Auto-activate the in-project venv in every new terminal session
VENV_ACTIVATE="/workspace/.venv/bin/activate"
for RC in "$HOME/.bashrc" "$HOME/.zshrc"; do
    if [ -f "$RC" ]; then
        if ! grep -q "source $VENV_ACTIVATE" "$RC"; then
            {
                echo ""
                echo "# Auto-activate uv venv"
                echo "[ -f $VENV_ACTIVATE ] && source $VENV_ACTIVATE"
            } >> "$RC"
        fi
    fi
done

# Install pre-commit hooks if .pre-commit-config.yaml exists
if [ -f ".pre-commit-config.yaml" ]; then
    echo ""
    echo "Installing pre-commit hooks..."
    uv run pre-commit install || echo "Warning: Failed to install pre-commit hooks (continuing anyway)"
fi

echo "Venv : /workspace/.venv"
echo "Python: $(/workspace/.venv/bin/python --version)"
