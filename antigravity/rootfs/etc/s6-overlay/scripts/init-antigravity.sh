#!/command/with-contenv bashio
# shellcheck shell=bash
# ==============================================================================
# Home Assistant App: Antigravity CLI
# Initializes persistent storage, CLI binary, and MCP configuration
# ==============================================================================

set -euo pipefail

if bashio::config.has_value 'log_level'; then
    bashio::log.level "$(bashio::config 'log_level')"
fi

# Resolve App version
app_version=""
if [ -n "${SUPERVISOR_TOKEN:-}" ]; then
    app_version="$(bashio::app.version 2>/dev/null || true)"
fi
if [ -z "${app_version}" ] && [ -f /etc/antigravity/config.yaml ]; then
    app_version="$(awk -F'"' '/^version:/{print $2}' /etc/antigravity/config.yaml 2>/dev/null || true)"
fi
if [ -z "${app_version}" ]; then
    app_version="unknown"
fi

mkdir -p /etc/antigravity
printf '%s' "${app_version}" > /etc/antigravity/app-version

bashio::log.info "Starting Home Assistant App: Antigravity CLI v${app_version}..."
bashio::log.info "Initializing Antigravity CLI persistent environment..."

# 1. Create persistent directories in /data
mkdir -p \
    /data/bin \
    /data/.gemini/antigravity-cli \
    /data/.gemini/config \
    /data/.ssh \
    /data/.config \
    /data/.local/bin \
    /data/workspace

chmod 700 /data/.ssh

# 2. Link root dotfiles and persistent workspace to /data storage
for item in .gemini .ssh .config .local workspace; do
    if [ -d "/root/${item}" ] && [ ! -L "/root/${item}" ]; then
        cp -rn "/root/${item}/." "/data/${item}/" 2>/dev/null || true
        rm -rf "/root/${item}"
    fi
    ln -sfn "/data/${item}" "/root/${item}"
done

if [ ! -f /data/.gitconfig ]; then
    touch /data/.gitconfig
fi
ln -sfn /data/.gitconfig /root/.gitconfig

# 2a. Sync bundled default Home Assistant rules and skills without overwriting user edits
if [ -x /usr/local/bin/agy-sync-defaults ] && [ -d /opt/antigravity/defaults ]; then
    sync_summary="$(/usr/local/bin/agy-sync-defaults 2>/tmp/agy-sync-defaults.err || true)"
    if [ -n "${sync_summary}" ]; then
        bashio::log.info "Synced bundled Antigravity defaults (${sync_summary})."
    fi
    if [ -s /tmp/agy-sync-defaults.err ]; then
        while IFS= read -r line; do
            bashio::log.info "${line}"
        done < /tmp/agy-sync-defaults.err
    fi
    rm -f /tmp/agy-sync-defaults.err
fi

# 2b. Prune orphaned ghost summaries (SQLite, annotations, and protobuf caches)
#     before S6 starts agy-remote so it loads only valid conversations into memory.
if [ -x /usr/local/bin/agy-api-server.py ] && [ -d /data/.gemini/antigravity-cli/conversations ]; then
    prune_out="$(python3 /usr/local/bin/agy-api-server.py --prune-orphans 2>/dev/null || true)"
    if [ -n "${prune_out}" ]; then
        bashio::log.info "Startup orphan conversation pruning: ${prune_out}"
    fi
fi

# 3. Ensure /config symlink points to /homeassistant for convenience
if [ -d /homeassistant ] && [ ! -e /config ]; then
    ln -sfn /homeassistant /config
fi

# 4. Provision /data/bin/agy and upgrade from baked-in binary if newer
if [ ! -x /data/bin/agy ]; then
    bashio::log.info "Copying baked-in Antigravity CLI binary to /data/bin/agy..."
    cp -f /opt/antigravity/bin/agy /data/bin/agy
    chmod +x /data/bin/agy
elif [ -x /opt/antigravity/bin/agy ]; then
    data_ver="$(/data/bin/agy --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n1 || true)"
    baked_ver="$(/opt/antigravity/bin/agy --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n1 || true)"
    if [ -n "${baked_ver}" ] && [ -n "${data_ver}" ] && dpkg --compare-versions "${baked_ver}" gt "${data_ver}"; then
        bashio::log.info "Upgrading /data/bin/agy from v${data_ver} to baked-in v${baked_ver}..."
        cp -f /opt/antigravity/bin/agy /data/bin/agy
        chmod +x /data/bin/agy
    fi
fi

mkdir -p /run/s6/container_environment
if bashio::config.true 'auto_update_cli'; then
    rm -f /run/s6/container_environment/AGY_CLI_DISABLE_AUTO_UPDATE
    bashio::log.info "Checking for latest upstream Antigravity CLI release..."
    # shellcheck source=antigravity/rootfs/usr/local/bin/agy-remote-lib.sh
    source /usr/local/bin/agy-remote-lib.sh
    check_upstream_update
else
    printf 'true' > /run/s6/container_environment/AGY_CLI_DISABLE_AUTO_UPDATE
    chmod 644 /run/s6/container_environment/AGY_CLI_DISABLE_AUTO_UPDATE
    bashio::log.info "Auto-update disabled (exported AGY_CLI_DISABLE_AUTO_UPDATE=true)."
fi

ln -sfn /data/bin/agy /usr/local/bin/agy

agy_version="$(/usr/local/bin/agy --version 2>/dev/null || echo 'unknown')"
bashio::log.info "Active Antigravity CLI (agy) version: ${agy_version}"

# 5. Configure Remote Control instance name and default working/permission mode
instance_name="$(bashio::config 'instance_name')"
if [ -n "${instance_name}" ]; then
    printf '%s' "${instance_name}" > /data/.gemini/antigravity-cli/remote-control-name
    bashio::log.info "Configured Remote Control instance name: ${instance_name}"
fi

permission_mode="$(bashio::config 'permission_mode')"
workspace_dir="$(bashio::config 'workspace_dir')"
/usr/local/bin/agy-apply-mode "${permission_mode}" "${workspace_dir}"
bashio::log.info "Configured Antigravity working/permission mode: ${permission_mode}"

if bashio::config.true 'api_enabled'; then
    api_port="$(bashio::config 'api_port')"
    default_model="$(bashio::config 'default_model')"
    default_timeout="$(bashio::config 'default_timeout')"
    printf '%s' "${api_port:-8120}" > /data/.gemini/antigravity-cli/api-port
    printf '%s' "${default_model:-gemini-helium-low}" > /data/.gemini/antigravity-cli/default-model
    bashio::log.info "Configured local REST API daemon on port ${api_port:-8120} (default model: ${default_model:-gemini-helium-low}, timeout: ${default_timeout:-120}s)"
else
    rm -f /data/.gemini/antigravity-cli/api-port
fi

# 6. Configure SSH client identity (/data/.ssh) and non-interactive defaults
ssh_dir="/data/.ssh"
ssh_key="${ssh_dir}/id_ed25519"
ssh_pub="${ssh_dir}/id_ed25519.pub"

if bashio::config.has_value 'ssh_private_key'; then
    ssh_input="$(bashio::config 'ssh_private_key')"
    tmp_key="$(mktemp)"
    if [[ "${ssh_input}" == /* ]] && [ -f "${ssh_input}" ]; then
        cp -f "${ssh_input}" "${tmp_key}"
    elif [[ "${ssh_input}" == *"BEGIN "* ]]; then
        printf '%s\n' "${ssh_input}" > "${tmp_key}"
    else
        printf '%s' "${ssh_input}" | tr -d ' \t\r\n' | base64 -d > "${tmp_key}" 2>/dev/null || true
    fi
    chmod 600 "${tmp_key}"
    if ssh-keygen -y -f "${tmp_key}" > "${tmp_key}.pub" 2>/dev/null; then
        mv -f "${tmp_key}" "${ssh_key}"
        mv -f "${tmp_key}.pub" "${ssh_pub}"
        chmod 600 "${ssh_key}"
        chmod 644 "${ssh_pub}"
        bashio::log.info "Installed configured SSH private key into ${ssh_key}."
    else
        rm -f "${tmp_key}" "${tmp_key}.pub"
        bashio::log.warning "Configured ssh_private_key could not be parsed by ssh-keygen; keeping existing key in ${ssh_dir}."
    fi
elif [ ! -f "${ssh_key}" ] && [ ! -f "${ssh_dir}/id_rsa" ]; then
    ssh-keygen -t ed25519 -N "" -C "antigravity@${instance_name:-home-assistant}" -f "${ssh_key}" >/dev/null 2>&1
    chmod 600 "${ssh_key}"
    chmod 644 "${ssh_pub}"
    bashio::log.info "Generated new persistent SSH keypair in ${ssh_key}."
elif [ -f "${ssh_key}" ] && [ ! -f "${ssh_pub}" ]; then
    ssh-keygen -y -f "${ssh_key}" > "${ssh_pub}" 2>/dev/null || true
    chmod 644 "${ssh_pub}" 2>/dev/null || true
fi

if [ -f "${ssh_pub}" ]; then
    bashio::log.info "Active SSH public key: $(cat "${ssh_pub}")"
fi

if [ ! -f "${ssh_dir}/config" ]; then
    cat << 'EOF' > "${ssh_dir}/config"
Host *
    StrictHostKeyChecking accept-new
    ServerAliveInterval 30
    ServerAliveCountMax 3
EOF
    chmod 600 "${ssh_dir}/config"
fi

# 7. Configure optional GEMINI_API_KEY in s6 container environment
mkdir -p /run/s6/container_environment
if bashio::config.has_value 'gemini_api_key'; then
    printf '%s' "$(bashio::config 'gemini_api_key')" > /run/s6/container_environment/GEMINI_API_KEY
    chmod 600 /run/s6/container_environment/GEMINI_API_KEY
    bashio::log.info "Configured GEMINI_API_KEY in container environment."
else
    rm -f /run/s6/container_environment/GEMINI_API_KEY
fi

# 7b. Configure optional GitHub Personal Access Token (GH_TOKEN / GITHUB_TOKEN)
if bashio::config.has_value 'github_token'; then
    gh_status="$(printf '%s' "$(bashio::config 'github_token')" | /usr/local/bin/agy-github-auth configure --token-stdin 2>/dev/null || echo 'error')"
    case "${gh_status}" in
        invalid)
            bashio::log.warning "Configured github_token was rejected by GitHub (HTTP 401 — invalid, expired, or revoked). Update or clear github_token in App Configuration."
            ;;
        unverified)
            bashio::log.warning "Configured GitHub authentication (unverified — GitHub API unreachable during startup)."
            ;;
        valid:*)
            bashio::log.info "Configured GitHub authentication (${gh_status#valid:}; GH_TOKEN / GITHUB_TOKEN and git HTTPS helper)."
            ;;
        valid)
            bashio::log.info "Configured GitHub authentication (GH_TOKEN / GITHUB_TOKEN and git HTTPS helper)."
            ;;
        *)
            bashio::log.warning "Failed to validate configured github_token (status: ${gh_status})."
            ;;
    esac
else
    /usr/local/bin/agy-github-auth clear >/dev/null 2>&1 || true
fi

# 8. Auto-configure Home Assistant native MCP server in ~/.gemini/config/mcp_config.json
mcp_file="/data/.gemini/config/mcp_config.json"
if [ ! -f "${mcp_file}" ]; then
    echo '{"mcpServers":{}}' > "${mcp_file}"
    chmod 600 "${mcp_file}"
fi

if bashio::config.true 'ha_mcp_enabled' && bashio::config.has_value 'ha_mcp_token'; then
    ha_mcp_url="$(bashio::config 'ha_mcp_url')"
    ha_mcp_token="$(bashio::config 'ha_mcp_token')"
    tmp_mcp="$(mktemp)"
    if jq \
        --arg url "${ha_mcp_url}" \
        --arg auth "Bearer ${ha_mcp_token}" \
        '.mcpServers["home-assistant"] = {
            "url": $url,
            "headers": {
                "Authorization": $auth,
                "Accept": "application/json"
            }
        }' "${mcp_file}" > "${tmp_mcp}"; then
        mv "${tmp_mcp}" "${mcp_file}"
        chmod 600 "${mcp_file}"
        bashio::log.info "Configured Home Assistant MCP server (${ha_mcp_url}) in ${mcp_file}."
    else
        rm -f "${tmp_mcp}"
        bashio::log.warning "Failed to update ${mcp_file}; preserving existing file."
    fi
else
    if jq -e '.mcpServers["home-assistant"] != null' "${mcp_file}" >/dev/null 2>&1; then
        tmp_mcp="$(mktemp)"
        if jq 'del(.mcpServers["home-assistant"])' "${mcp_file}" > "${tmp_mcp}"; then
            mv "${tmp_mcp}" "${mcp_file}"
            chmod 600 "${mcp_file}"
            bashio::log.info "Removed Home Assistant MCP server entry from ${mcp_file} (disabled or token cleared)."
        else
            rm -f "${tmp_mcp}"
        fi
    fi
fi

# 9. Create persistent tmux configuration if not present
if [ ! -f /data/.tmux.conf ]; then
    cat << 'EOF' > /data/.tmux.conf
set -g default-terminal "xterm-256color"
set -ga terminal-overrides ",*256col*:Tc"
set -g allow-passthrough on
set -g mouse on
set -s set-clipboard on
set -g history-limit 50000
set -g status-bg colour235
set -g status-fg white
set -g status-left "#[fg=cyan,bold] Antigravity CLI #[default]| "
set -g status-left-length 30
set -g status-right "#[fg=green]#(cat /etc/antigravity/app-version 2>/dev/null)#[default] | %H:%M "
EOF
fi
# Earlier versions ran `agy --version` for the status bar, which tmux repeats every
# 15 seconds. Replace only that exact command, keeping the user's other settings.
sed -i 's|#(/usr/local/bin/agy --version 2>/dev/null)|#(cat /etc/antigravity/app-version 2>/dev/null)|' /data/.tmux.conf
ln -sfn /data/.tmux.conf /root/.tmux.conf

# 10. Configure interactive shell environment
# Heal any stale PATH lines previously injected by `agy install --dir` into shell rc files
for rc_file in /root/.bashrc /root/.profile /root/.bash_profile /root/.zshrc; do
    if [ -f "${rc_file}" ] && grep -qE '/tmp/agy-update-stage|/opt/antigravity/bin' "${rc_file}"; then
        tmp_rc="$(mktemp)"
        grep -vE '/tmp/agy-update-stage|/opt/antigravity/bin' "${rc_file}" > "${tmp_rc}" || true
        mv -f "${tmp_rc}" "${rc_file}"
        chmod 644 "${rc_file}"
    fi
done

cat << 'EOF' > /etc/profile.d/antigravity.sh
export HOME="/root"
export SHELL="/bin/bash"
export TERM="xterm-256color"
export SSH_CONNECTION="127.0.0.1 0 127.0.0.1 22"
export PATH="/data/bin:/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
EOF

if ! grep -q "/etc/profile.d/antigravity.sh" /root/.bashrc 2>/dev/null; then
    cat << 'EOF' >> /root/.bashrc

# Antigravity CLI environment
if [ -f /etc/profile.d/antigravity.sh ]; then
    . /etc/profile.d/antigravity.sh
fi
alias agy-status='agy remote-control status'
EOF
fi

bashio::log.info "Antigravity CLI initialization complete (App v${app_version}, agy v${agy_version})."
