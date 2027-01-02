#!/bin/bash
# Rebuild from MoonBit source. The SDK stays in build-time scratch only.
set -euo pipefail
cd "$(dirname "$0")"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
sdk="$work/moon"
mkdir -p "$sdk"
v='1.0.0-rc3%2B59b6157b9'
get_archive() {
  curl -fsSL --retry 3 "https://cli.moonbitlang.com/$1" -o "$work/pkg.tgz"
  echo "$2  $work/pkg.tgz" | sha256sum -c -
  tar xzf "$work/pkg.tgz" -C "$3"
}
get_archive "binaries/$v/moonbit-linux-x86_64.tar.gz" 578dae6dfa7abb5d2a3e7c5072457daeacfeb0ae025623a987a576d43cc10e74 "$sdk"
get_archive "cores/core-$v.tar.gz" 29b5deb23d0deee17dfac59f71a68e74df41d5c6fc3a94a8029a50404c88c5e8 "$sdk/lib"
chmod +x "$sdk"/bin/* "$sdk"/bin/internal/tcc
unset MOON_HOME MOON_TOOLCHAIN_ROOT
export PATH="$sdk/bin:$PATH"
moon -C "$sdk/lib/core" bundle --target js --warn-list -a
npm ci --ignore-scripts --omit=dev --no-audit --no-fund
node --test gateway.test.cjs
moon check --target js
moon test --target js
moon build --release --target js
cp _build/js/release/build/aurazan.js aurazan.cjs
node --check aurazan.cjs

