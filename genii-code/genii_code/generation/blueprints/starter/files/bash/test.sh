#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source ./about.sh
echo "1..1"
if [[ "$(about)" == "@{dist} 0.1.0" ]]; then
  echo "ok 1 - about names the project"
else
  echo "not ok 1 - about names the project"
  exit 1
fi
