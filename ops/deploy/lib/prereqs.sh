# shellcheck shell=bash
# Check and install the command-line tools the deploy scripts need. Sourced by ops/deploy/go-live.sh
# and ops/deploy/deploy.sh. Every installation asks first. Supported: macOS (Homebrew, installed if
# missing) and Debian/Ubuntu (apt, official GitHub CLI and NodeSource repositories). Supabase CLI
# and Wrangler are not installed globally: they run pinned through npm.

prereq_say() { printf '  %s\n' "$*"; }
prereq_fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
prereq_ask() {
  local answer
  read -r -p "  $1 [y/N] " answer
  [[ "$answer" =~ ^[Yy]$ ]]
}

prereq_os() {
  case "$(uname -s)" in
    Darwin) echo macos ;;
    Linux) if command -v apt-get >/dev/null 2>&1; then echo debian; else echo linux; fi ;;
    *) echo other ;;
  esac
}

# --- version checks ---------------------------------------------------------------------------
have_git() { command -v git >/dev/null 2>&1 && git --version >/dev/null 2>&1; }
have_gh() { command -v gh >/dev/null 2>&1; }
have_python() { command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; }
have_node() {
  command -v node >/dev/null 2>&1 && command -v npx >/dev/null 2>&1 &&
    [[ "$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null)" -ge 22 ]]
}

# --- macOS ------------------------------------------------------------------------------------
brew_env() {
  local brew
  for brew in /opt/homebrew/bin/brew /usr/local/bin/brew; do
    if [[ -x "$brew" ]]; then eval "$("$brew" shellenv)"; return 0; fi
  done
  command -v brew >/dev/null 2>&1
}

ensure_brew() {
  brew_env && return
  prereq_say 'Homebrew (the macOS package manager) is not installed.'
  prereq_ask 'Install Homebrew now (official installer from brew.sh; asks for your Mac password)?' ||
    prereq_fail 'Homebrew is required to install the missing tools on macOS: https://brew.sh'
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  brew_env || prereq_fail 'Homebrew did not install correctly'
}

install_macos() {
  ensure_brew
  case "$1" in
    git) brew install git ;;
    gh) brew install gh ;;
    python) brew install python ;;
    node)
      brew install node@22
      PATH="$(brew --prefix node@22)/bin:$PATH"; export PATH
      ;;
  esac
  hash -r
}

# --- Debian / Ubuntu --------------------------------------------------------------------------
sudo_cmd() { if [[ "$(id -u)" == 0 ]]; then "$@"; else sudo "$@"; fi; }

install_debian() {
  case "$1" in
    git) sudo_cmd apt-get update -qq && sudo_cmd apt-get install -y -qq git curl ;;
    python) sudo_cmd apt-get update -qq && sudo_cmd apt-get install -y -qq python3 ;;
    gh)
      # Official GitHub CLI apt repository (https://github.com/cli/cli/blob/trunk/docs/install_linux.md).
      sudo_cmd mkdir -p -m 755 /etc/apt/keyrings
      curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg |
        sudo_cmd tee /etc/apt/keyrings/githubcli-archive-keyring.gpg >/dev/null
      sudo_cmd chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg
      echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" |
        sudo_cmd tee /etc/apt/sources.list.d/github-cli.list >/dev/null
      sudo_cmd apt-get update -qq && sudo_cmd apt-get install -y -qq gh
      ;;
    node)
      # Official NodeSource repository for Node.js 22.
      curl -fsSL https://deb.nodesource.com/setup_22.x | sudo_cmd bash -
      sudo_cmd apt-get install -y -qq nodejs
      ;;
  esac
  hash -r
}

# --- entry point --------------------------------------------------------------------------------
# ensure_tools git gh python node   (any subset, in that order)
ensure_tools() {
  local tool os missing=()
  for tool in "$@"; do "have_${tool}" || missing+=("$tool"); done
  [[ ${#missing[@]} -eq 0 ]] && return
  os="$(prereq_os)"
  local label=(); for tool in "${missing[@]}"; do
    case "$tool" in git) label+=(Git) ;; gh) label+=('GitHub CLI') ;; python) label+=('Python 3.11+') ;; node) label+=('Node.js 22') ;; esac
  done
  printf '\n== Tools\n'
  prereq_say "Missing: ${label[*]}."
  # CI images provide their tools through setup actions; never prompt or install there.
  [[ "${GITHUB_ACTIONS:-}" == true || "${CI:-}" == true ]] && prereq_fail "missing in CI: ${label[*]}"
  case "$os" in
    macos|debian) ;;
    *) prereq_fail "install them manually (Git, GitHub CLI, Python 3.11+, Node.js 22) or use macOS or Debian/Ubuntu; on Windows use WSL" ;;
  esac
  prereq_ask "Install them now?" || prereq_fail 'the missing tools are required'
  for tool in "${missing[@]}"; do
    prereq_say "Installing ${tool}..."
    "install_${os}" "$tool"
    "have_${tool}" || prereq_fail "${tool} is still missing or too old after the installation"
  done
  prereq_say 'All tools are ready.'
}
