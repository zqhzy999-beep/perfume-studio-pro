#!/bin/bash
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$DIR"
if [ -f "./.venv/bin/python" ]; then
    ./.venv/bin/python perfume_studio_app.py --mode gui
else
    python3 perfume_studio_app.py --mode gui
fi
