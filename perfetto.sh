#!/usr/bin/env bash
set -euo pipefail

###############################################################################
# Perfetto battery counters trace (1 hour) + countdown timer
# - Minimal android.power battery counters config
# - Writes config to /data/misc/perfetto-configs
# - Uses --txt for pbtxt parsing
# - Activates ADB right before starting perfetto
# - Confirms exactly one device is connected
# - ENTER pauses before critical steps
# - NO pause after timer finishes
# - Automatically resets battery overrides at the end
###############################################################################

# ---- Paths / defaults ---------------------------------------------------------
TRACE_DEVICE="/data/misc/perfetto-traces/battery_1hour.perfetto-trace"
TRACE_HOST="battery_1hour_$(date +%Y%m%d_%H%M%S).perfetto-trace"
CFG_DEVICE="/data/misc/perfetto-configs/battery_1hour.pbtxt"

DURATION_SECONDS=$((60 * 60))
DURATION_MS=$((DURATION_SECONDS * 1000))
BATTERY_POLL_MS=250

# ---- Helpers -----------------------------------------------------------------
die() { echo "ERROR: $*" >&2; exit 1; }

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "'$1' not found in PATH"
}

countdown() {
  local end_ts=$(( $(date +%s) + DURATION_SECONDS ))
  while :; do
    local now
    now=$(date +%s)
    local rem=$(( end_ts - now ))
    if (( rem <= 0 )); then
      printf "\r⏱  Remaining: 00:00:00\n"
      break
    fi
    printf "\r⏱  Remaining: %02d:%02d:%02d" \
      $((rem/3600)) $(((rem%3600)/60)) $((rem%60))
    sleep 1
  done
}

# ---- Start -------------------------------------------------------------------
require_cmd adb

echo "======================================"
echo "Perfetto minimal battery trace (1 hour)"
echo "======================================"
echo

read -p "Press ENTER to check device connection..."

echo "[0/6] Checking device connection..."
adb start-server >/dev/null
adb wait-for-device

DEVICE_COUNT=$(adb devices | awk 'NR>1 && $2=="device"{c++} END{print c+0}')
if [[ "${DEVICE_COUNT}" -eq 0 ]]; then
  die "No connected/authorized Android device found."
elif [[ "${DEVICE_COUNT}" -gt 1 ]]; then
  adb devices
  die "Multiple devices detected. Disconnect extras or set ANDROID_SERIAL."
fi

SERIAL="$(adb get-serialno | tr -d '\r')"
MODEL="$(adb shell getprop ro.product.model | tr -d '\r')"
DEVICE_NAME="$(adb shell getprop ro.product.device | tr -d '\r')"
ANDROID_RELEASE="$(adb shell getprop ro.build.version.release | tr -d '\r')"
BUILD_ID="$(adb shell getprop ro.build.id | tr -d '\r')"

echo "Connected device:"
echo "  serial : ${SERIAL}"
echo "  model  : ${MODEL}"
echo "  device : ${DEVICE_NAME}"
echo "  android: ${ANDROID_RELEASE} (${BUILD_ID})"
echo

echo "⚠️  Make sure the phone is NOT charging (physically unplugged)."
read -p "Press ENTER to disable USB charging override (software)..."

# ---- Disable USB charging -----------------------------------------------------
echo "[1/6] Disabling USB charging (battery overrides)..."
adb shell dumpsys battery unplug >/dev/null
adb shell dumpsys battery set usb 0 >/dev/null
echo "USB charging disabled."
echo

read -p "Press ENTER to write the Perfetto config..."

# ---- Write config -------------------------------------------------------------
echo "[2/6] Writing Perfetto config (1 hour)..."
adb shell 'cat > /data/misc/perfetto-configs/battery_1hour.pbtxt' <<EOF
buffers: {
  size_kb: 16384
  fill_policy: RING_BUFFER
}

duration_ms: ${DURATION_MS}

data_sources: {
  config {
    name: "android.power"
    android_power_config {
      battery_poll_ms: ${BATTERY_POLL_MS}
      battery_counters: BATTERY_COUNTER_CAPACITY_PERCENT
      battery_counters: BATTERY_COUNTER_CHARGE
      battery_counters: BATTERY_COUNTER_CURRENT
      battery_counters: BATTERY_COUNTER_VOLTAGE
    }
  }
}
EOF
echo "Config written to: ${CFG_DEVICE}"
echo

read -p "Press ENTER to activate/validate ADB..."

# ---- Activate ADB -------------------------------------------------------------
echo "[3/6] Activating and validating ADB connection..."
adb shell input keyevent KEYCODE_WAKEUP >/dev/null 2>&1 || true
adb shell input keyevent KEYCODE_MENU   >/dev/null 2>&1 || true
adb root   >/dev/null 2>&1 || true
adb unroot >/dev/null 2>&1 || true
adb shell echo "ADB ACTIVE" >/dev/null
echo "ADB is active."
echo

read -p "Press ENTER to start the 1-hour trace..."

# ---- Start perfetto -----------------------------------------------------------
echo "[4/6] Starting Perfetto (1 hour)..."
echo "  Device trace: ${TRACE_DEVICE}"
echo "  Host trace  : ${TRACE_HOST}"
echo

adb shell perfetto --txt \
  -c "${CFG_DEVICE}" \
  -o "${TRACE_DEVICE}" &
PERFETTO_PID=$!

echo "Countdown started (1:00:00)..."
countdown
echo

# ---- Finish + pull automatically ---------------------------------------------
echo "[5/6] Waiting for perfetto to finish..."
wait "${PERFETTO_PID}" || true
echo "Perfetto finished."

echo "[6/6] Pulling trace automatically..."
adb pull "${TRACE_DEVICE}" "${TRACE_HOST}" >/dev/null
echo "✅ Pulled trace to: ${TRACE_HOST}"
echo "Open it at: https://ui.perfetto.dev"
echo

# ---- Automatic battery reset --------------------------------------------------
echo "Resetting battery overrides automatically..."
adb shell dumpsys battery reset >/dev/null
echo "✅ Battery state reset. All done."

