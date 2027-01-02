#!/bin/sh
# Puts mainship on a Mac or Linux computer and starts it. No Python or git needed.
#     curl -fsSL https://www.mainship.co/get.sh | sh
# Everything goes in one folder, ~/mainship (or ~/mainship-app if that name is taken). Run it again to update: your cameras and history stay. To remove it, delete that folder and the desktop icon.
set -eu
main() {
  dir="${MAINSHIP_DIR:-$HOME/mainship}"; src="${MAINSHIP_SRC:-https://github.com/haarith07/mainship/archive/refs/heads/main.tar.gz}"
  say() { printf '\n%s\n' "$1"; }
  # that folder name is taken by something else: leave it alone and use the next one
  if [ -z "${MAINSHIP_DIR:-}" ] && [ -e "$dir" ] && { [ ! -f "$dir/start.py" ] || [ -d "$dir/.git" ]; }; then dir="$HOME/mainship-app"; say "The folder ~/mainship is already in use, so mainship goes in ~/mainship-app."; fi
  if [ -e "$dir" ] && [ ! -f "$dir/start.py" ]; then say "There is already something else in $dir. Move it, or choose another place with MAINSHIP_DIR."; exit 1; fi
  [ -d "$dir/.git" ] && { say "$dir is a git copy already. Start it with: cd \"$dir\" && python3 start.py"; exit 1; }
  tmp=$(mktemp -d); trap 'rc=$?; rm -r "$tmp"; [ $rc = 0 ] || say "It could not be downloaded. Check the internet connection and run it again."' EXIT
  say "Getting mainship ..."
  curl -fsSL "$src" -o "$tmp/mainship.tar.gz"; mkdir "$tmp/new"; tar -xzf "$tmp/mainship.tar.gz" -C "$tmp/new" --strip-components 1
  [ -f "$tmp/new/start.py" ] || { exit 1; }
  mkdir -p "$dir/.run/bin"; cp -R "$tmp/new/." "$dir/"
  if [ ! -x "$dir/.run/bin/uv" ]; then      # a small tool that brings its own Python
    case "$(uname -m)" in arm64|aarch64) cpu=aarch64 ;; *) cpu=x86_64 ;; esac
    case "$(uname)" in Darwin) os=apple-darwin ;; *) os=unknown-linux-gnu ;; esac
    case "$cpu-$os" in      # the fingerprints of uv 0.14.0, checked against its makers' signature
      aarch64-apple-darwin) want=9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1 ;;
      x86_64-apple-darwin) want=07fdb9ee2c47f75a690aa112499a47795d16f4d4c6003e1fb039d129a7f75f45 ;;
      aarch64-unknown-linux-gnu) want=8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef ;;
      x86_64-unknown-linux-gnu) want=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9 ;;
    esac
    curl -fsSL "https://github.com/astral-sh/uv/releases/download/0.14.0/uv-$cpu-$os.tar.gz" -o "$tmp/uv.tar.gz"
    got=$(if command -v sha256sum >/dev/null 2>&1; then sha256sum "$tmp/uv.tar.gz"; else shasum -a 256 "$tmp/uv.tar.gz"; fi | cut -d' ' -f1)
    [ "$got" = "$want" ] || { say "A download was damaged or changed, so it was thrown away."; exit 1; }
    tar -xzf "$tmp/uv.tar.gz" -C "$tmp"; cp "$tmp/uv-$cpu-$os/uv" "$dir/.run/bin/uv"; chmod +x "$dir/.run/bin/uv"
  fi
  # a small starter, made on this computer: double-click it next time
  start="$dir/mainship.command"
  printf '#!/bin/sh\ncd "$(dirname "$0")" && exec .run/bin/uv run -q --no-project --python 3.12 start.py\n' > "$start"; chmod +x "$start"
  if [ "$(uname)" = Darwin ] && [ -d "$HOME/Desktop" ]; then printf '#!/bin/sh\nexec "%s"\n' "$start" > "$HOME/Desktop/mainship.command" 2>/dev/null && chmod +x "$HOME/Desktop/mainship.command" && say "Next time, double-click mainship on your desktop." || true
  else say "Next time, run: $start"; fi
  trap - EXIT; rm -r "$tmp"
  [ -n "${MAINSHIP_NO_START:-}" ] || exec "$start" </dev/null
}
main
