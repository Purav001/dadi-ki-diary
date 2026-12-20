#!/usr/bin/env bash
# Build both Lambda zips. The worker needs the anthropic SDK vendored in;
# the API only needs boto3, which Lambda already provides.
set -euo pipefail
cd "$(dirname "$0")"

if [[ "${BEDROCK_ENDPOINT_STYLE:-mantle}" == runtime ]]; then
  # Lambda includes boto3. This build also works in Git Bash without zip or pip.
  "${PYTHON:-python3}" - <<'PY'
from zipfile import ZipFile, ZIP_DEFLATED
from pathlib import Path
for name, files in {"api": ["api.py"], "worker": ["worker.py", "measure.py", "../demo/golden.json"]}.items():
    with ZipFile(name + ".zip", "w", ZIP_DEFLATED) as package:
        for file in files:
            if file.endswith(".py"):
                compile(Path(file).read_bytes(), file, "exec")
            package.write(file, Path(file).name)
PY
  exit 0
fi

rm -rf .build api.zip worker.zip
mkdir -p .build/worker

# --- api.zip : stdlib + boto3 only ------------------------------------------
zip -q -j api.zip api.py

# --- worker.zip : vendored anthropic SDK -------------------------------------
# manylinux wheels so pydantic's compiled core matches the Lambda runtime.
pip install \
  --quiet \
  --target .build/worker \
  --platform manylinux2014_x86_64 \
  --implementation cp \
  --python-version 3.12 \
  --only-binary=:all: \
  --upgrade \
  -r requirements.txt

cp worker.py measure.py .build/worker/
cp ../demo/golden.json .build/worker/

( cd .build/worker && zip -q -r ../../worker.zip . -x '*.pyc' '*__pycache__*' )

echo "built: $(du -h api.zip | cut -f1) api.zip, $(du -h worker.zip | cut -f1) worker.zip"
