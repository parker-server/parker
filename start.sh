#!/bin/bash

# Parker startup script for running without Docker.
# Sets up a virtual environment, installs dependencies, creates .env on the
# first run, updates the database and starts the server.

set -e
cd "$(dirname "$0")"

echo "Starting Parker..."
echo ""

if ! command -v python3 &> /dev/null; then
    echo "Python 3 is not installed. Please install Python 3.10 or newer."
    exit 1
fi

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    echo "Parker needs Python 3.10 or newer. Found $(python3 --version)."
    exit 1
fi

# Older versions of this script used venv/, so keep using it if it's there.
VENV=".venv"
if [ ! -d ".venv" ] && [ -d "venv" ]; then
    VENV="venv"
fi

if [ ! -d "$VENV" ]; then
    echo "Creating virtual environment in $VENV..."
    python3 -m venv "$VENV"
fi
PY="$VENV/bin/python"

echo "Installing dependencies..."
"$PY" -m pip install --quiet --upgrade pip
"$PY" -m pip install --quiet -r requirements.txt

if [ ! -f ".env" ]; then
    cp .env.example .env
    "$PY" -c "import re, secrets, pathlib; p = pathlib.Path('.env'); p.write_text(re.sub(r'(?m)^SECRET_KEY=.*$', 'SECRET_KEY=' + secrets.token_hex(32), p.read_text()))"
    echo ""
    echo "Created .env with a new SECRET_KEY."
    echo "Before starting Parker, open .env and set:"
    echo "  INITIAL_ADMIN_PASSWORD  password for the first admin account (at least 8 characters)"
    echo "  COMICS_PATH             the folder that holds your comics"
    echo "Then run this script again."
    exit 0
fi

mkdir -p storage/database storage/cache storage/cover storage/avatars storage/logs

echo "Updating the database..."
"$PY" -m alembic upgrade head

echo ""
echo "Parker is starting at http://localhost:8000"
echo "Press Ctrl+C to stop the server"
echo ""

exec "$PY" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
