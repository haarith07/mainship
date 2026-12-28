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
    curl -fsSL "https://github.com/astral-sh/uv/releases/latest/download/uv-$cpu-$os.tar.gz" -o "$tmp/uv.tar.gz"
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
