#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

install_dependency() {
  local name=$1 url=$2 tag=$3 commit=$4
  local target="lib/$name"
  if [[ ! -e "$target" ]]; then
    git clone --quiet --depth 1 --branch "$tag" --single-branch "$url" "$target"
  fi
  if [[ "$(git -C "$target" rev-parse --show-toplevel)" != "$(realpath "$target")" ||
        "$(git -C "$target" rev-parse HEAD)" != "$commit" ||
        -n "$(git -C "$target" status --porcelain)" ]]; then
    printf 'Dependency %s must be a clean checkout at %s\n' "$target" "$commit" >&2
    exit 1
  fi
}

install_dependency openzeppelin-contracts https://github.com/OpenZeppelin/openzeppelin-contracts.git \
  v5.4.0 c64a1edb67b6e3f4a15cca8909c9482ad33a02b0
install_dependency forge-std https://github.com/foundry-rs/forge-std.git \
  v1.9.7 77041d2ce690e692d6e03cc812b57d1ddaa4d505
