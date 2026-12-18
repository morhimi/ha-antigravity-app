# shellcheck shell=bash
# ==============================================================================
# Helper functions for agy-remote binary version tracking & upstream updates.
# Sourced by /etc/s6-overlay/s6-rc.d/agy-remote/run (and unit-tested standalone).
# ==============================================================================

AGY_BIN="${AGY_BIN:-/data/bin/agy}"
AGY_SYMLINK="${AGY_SYMLINK:-/usr/local/bin/agy}"
LOCAL_AGY_BIN="${LOCAL_AGY_BIN:-/root/.local/bin/agy}"
MANIFEST_BASE_URL="${MANIFEST_BASE_URL:-https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests}"
INSTALL_SCRIPT_URL="${INSTALL_SCRIPT_URL:-https://antigravity.google/cli/install.sh}"

agy_log_info() {
    if declare -F bashio::log.info >/dev/null 2>&1; then
        bashio::log.info "$1"
    else
        echo "[INFO] $1"
    fi
}

version_gt() {
    local v1="$1"
    local v2="$2"
    if [ -z "${v1}" ] || [ -z "${v2}" ] || [ "${v1}" = "${v2}" ]; then
        return 1
    fi
    if command -v dpkg >/dev/null 2>&1; then
        dpkg --compare-versions "${v1}" gt "${v2}"
        return $?
    fi
    [ "$(printf '%s\n%s\n' "${v1}" "${v2}" | sort -V | tail -n1)" = "${v1}" ]
}

get_bin_version() {
    local bin_path="$1"
    if [ -x "${bin_path}" ]; then
        "${bin_path}" --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n1 || true
    fi
}

get_bin_id() {
    stat -c '%i:%Y' "${AGY_BIN}" 2>/dev/null || stat -f '%i:%m' "${AGY_BIN}" 2>/dev/null || true
}

get_manifest_platform() {
    case "$(uname -m)" in
        x86_64|amd64) echo "linux_amd64" ;;
        aarch64|arm64) echo "linux_arm64" ;;
        *) echo "" ;;
    esac
}

# If agy's self-updater ever writes a newer binary into ~/.local/bin/agy,
# promote it atomically into /data/bin/agy so all paths stay unified.
sync_local_bin() {
    if [ -x "${LOCAL_AGY_BIN}" ] && [ ! -L "${LOCAL_AGY_BIN}" ]; then
        local local_ver disk_ver
        local_ver="$(get_bin_version "${LOCAL_AGY_BIN}")"
        disk_ver="$(get_bin_version "${AGY_BIN}")"
        if [ -n "${local_ver}" ] && { [ -z "${disk_ver}" ] || version_gt "${local_ver}" "${disk_ver}"; }; then
            agy_log_info "Promoting newer Antigravity CLI from ${LOCAL_AGY_BIN} (v${local_ver}) to ${AGY_BIN}..."
            mv -f "${LOCAL_AGY_BIN}" "${AGY_BIN}"
            chmod +x "${AGY_BIN}"
            ln -sfn "${AGY_BIN}" "${AGY_SYMLINK}"
        fi
    fi
}

check_upstream_update() {
    local disk_ver platform latest_ver stage_dir after_ver
    disk_ver="$(get_bin_version "${AGY_BIN}")"
    platform="$(get_manifest_platform)"
    latest_ver=""

    if [ -n "${platform}" ]; then
        latest_ver="$(
            curl -fsSL --max-time 10 "${MANIFEST_BASE_URL}/${platform}.json" 2>/dev/null \
                | jq -r '.version // empty' 2>/dev/null \
                || true
        )"
    fi

    if [ -n "${latest_ver}" ] && [ -n "${disk_ver}" ]; then
        if ! version_gt "${latest_ver}" "${disk_ver}"; then
            return 0
        fi
        agy_log_info "New Antigravity CLI release available upstream (v${disk_ver} -> v${latest_ver}); updating..."
    fi

    # Try built-in updater first (also acts as fallback if manifest lookup failed)
    "${AGY_SYMLINK}" update >/dev/null 2>&1 || true
    sync_local_bin

    # If a newer manifest version is still pending on disk, fall back to the
    # official staged install.sh download + atomic mv into /data/bin/agy.
    after_ver="$(get_bin_version "${AGY_BIN}")"
    if [ -n "${latest_ver}" ] && [ -n "${after_ver}" ] && version_gt "${latest_ver}" "${after_ver}"; then
        stage_dir="/tmp/agy-update-stage"
        rm -rf "${stage_dir}"
        mkdir -p "${stage_dir}/home"
        if HOME="${stage_dir}/home" curl -fsSL --max-time 60 "${INSTALL_SCRIPT_URL}" \
            | HOME="${stage_dir}/home" bash -s -- --dir "${stage_dir}" >/dev/null 2>&1; then
            if [ -x "${stage_dir}/agy" ]; then
                mv -f "${stage_dir}/agy" "${AGY_BIN}"
                chmod +x "${AGY_BIN}"
                ln -sfn "${AGY_BIN}" "${AGY_SYMLINK}"
            fi
        fi
        rm -rf "${stage_dir}"
    fi
}
