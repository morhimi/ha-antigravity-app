# Cross-Platform Camera & Doorbell AI Notifications (iOS & Android)

Copy-pasteable, verified pattern for reliable rich media notifications on **both iOS and Android** alongside `rest_command.antigravity_generate`, without letting `camera.record` hang a `mode: single` automation.

Replace placeholders with your own entities:
- `<CAMERA_SUB>` — camera stream entity used for `camera.record` (e.g., lower-bandwidth substream)
- `<CAMERA_SNAP>` — camera entity used for `camera.snapshot` (can be the same as `<CAMERA_SUB>`)
- `<NOTIFY_IOS>` — iOS Companion App notify service (e.g., `mobile_app_your_iphone`)
- `<NOTIFY_ANDROID>` — Android Companion App notify service or Android notify group

---

## 1. Never Combine `image:` and `attachment:` in One Payload

Sending a single notification payload containing both `image:` and `attachment:` breaks on at least one OS:

- **iOS:** `attachment:` **completely overrides** `image:`. If `attachment.url` points to a clip that fails to play, iOS hides the JPG snapshot and displays a broken black player (`play.slash`).
- **Android:** The Companion App ignores `attachment:`, and `video:` cannot play MP4 inline in the notification shade (official docs describe frame previews, though in practice it can render text-only depending on Android version/codec).

**Always split the payload by platform:**
- **iOS (`notify.<NOTIFY_IOS>`):** Send `attachment: { url: /media/local/{{ clip_filename }} }` **without** `image:` when the clip succeeded; fall back to `image: /media/local/{{ snapshot_filename }}` if recording failed or timed out.
- **Android (`notify.<NOTIFY_ANDROID>`):** Use `image: /media/local/{{ snapshot_filename }}` for a fast static preview, **or** optionally `image: /media/local/{{ gif_filename }}` (short looping GIF, Android 14+) for animated motion inside the notification shade.

---

## 2. Critical iOS Gotchas

1. **Fragmented MP4 (`fMP4`) breaks iOS notification playback:**
   - Home Assistant's `camera.record` writes **fragmented MP4** (`ftyp` brand `iso6`, `moov` followed by repeated `moof`/`mdat` pairs).
   - iOS `UNNotificationContentExtension` / `AVPlayer` fails to play `fMP4` previews directly inside notifications (black box with a slashed Play icon, even when the file is only ~1.3 MB and well under iOS's 50 MB limit).
   - **Fix:** Remux without re-encoding (`-c copy -movflags +faststart`) using HA Core's built-in `/usr/bin/ffmpeg` so the file becomes a standard progressive MP4 (`ftyp -> moov -> free -> mdat`).
2. **Never set `content-type: mp4` inside iOS `attachment:`:**
   - Home Assistant Companion for iOS rejects `content-type: mp4` with **`Unrecognized attachment file type`** before attempting playback.
   - **Fix:** **Omit `content-type`** when the URL ends in `.mp4` (HA serves `/media/local/*.mp4` with `Content-Type: video/mp4` automatically). Only specify a valid UTI/hint like `mpeg4` or `public.mpeg-4` if a URL lacks a file extension.

---

## 3. Android Animated GIF Pattern & Guardrails

- Because Android's Companion App cannot play MP4s inline via `video:` in the notification shade, convert the first few seconds of the MP4 to a compact GIF using HA Core's built-in `/usr/bin/ffmpeg`:
  - `6s`, `480px` width, `6 fps`, `max_colors=96`, Bayer dithering → ~`1.6 MiB` and ~`0.5s` CPU time per event (well under Android's 10 MB limit).
- **Generate the GIF only after AI filtering passes** (e.g., `meaningful_activity == true`), never on filtered motion flickers, to avoid wasting CPU and disk.
- Capture `response_variable: gif_res` on `shell_command.make_doorbell_gif` (with `continue_on_error: true`) and check `gif_res.get('returncode', 1) == 0`; fall back automatically to `snapshot_filename` (`.jpg`) if GIF creation fails or recording timed out.
- **Retention cleanup:** Any cleanup job that prunes old `/media/*.mp4` and `/media/*.jpg` files must also prune old `*.gif` files so `/media` does not grow unbounded.

---

## 4. Preventing `camera.record` Hangs in `mode: single` Automations

`camera.record` has **no built-in timeout** and can hang indefinitely while finalizing `.mp4.tmp`, leaving a `mode: single` automation stuck at `current: 1` for hours and silently dropping all future triggers (`failed_single`).

**Fix:** Offload `camera.record` + faststart remux into a `mode: parallel` helper script that emits a completion event (e.g., `doorbell_clip_recorded`) only on success. In the automation:

1. Take `camera.snapshot` first (`continue_on_error: true`).
2. Call `script.turn_on` (non-blocking) on the helper script.
3. Wait with `wait_for_trigger` for either the completion event (matching `clip_filename`) **or** the helper script returning to `off`, with `timeout: "00:00:30"` and `continue_on_timeout: true`.
4. On timeout or failure (`not clip_ready`), stop the dedicated helper via `script.turn_off` (so hung runs do not exhaust `max` slots — note this stops all active runs if shared), emit a persistent warning, and fall back cleanly to **snapshot-only** AI inference and notification.
5. Optionally add a watchdog automation triggering when the AI automation's `current` attribute stays `> 0` for `> 5` minutes.

---

## 5. Reference YAML Snippets

### `configuration.yaml` (HA Core already ships `/usr/bin/ffmpeg`)

Pass only automation-generated safe filenames (e.g., timestamped slugs without single quotes or `..`), never untrusted text.

```yaml
shell_command:
  remux_doorbell_clip: >-
    sh -c 'f="/media/$1"; t="/media/${1}.faststart.mp4"; ffmpeg -y -loglevel error -i "$f" -c copy -movflags +faststart "$t" && mv -f "$t" "$f" || { rm -f "$t"; exit 1; }' -- '{{ filename }}'
  make_doorbell_gif: >-
    sh -c 'f="/media/$1"; g="/media/$2"; ffmpeg -y -loglevel error -ss 1 -t 6 -i "$f" -vf "fps=6,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=96[p];[s1][p]paletteuse=dither=bayer" "$g" || { rm -f "$g"; exit 1; }' -- '{{ mp4_filename }}' '{{ gif_filename }}'
```

### `scripts.yaml` (Non-Blocking `mode: parallel` Recorder)

```yaml
doorbell_record_clip:
  alias: "Doorbell: Record Clip"
  mode: parallel
  max: 5
  fields:
    clip_filename:
      required: true
      selector: { text: {} }
    duration:
      default: 18
      selector: { number: { min: 5, max: 60 } }
    lookback:
      default: 4
      selector: { number: { min: 0, max: 15 } }
  sequence:
    - action: camera.record
      target:
        entity_id: camera.<CAMERA_SUB>
      data:
        filename: /media/{{ clip_filename }}
        duration: "{{ duration | default(18) | int(18) }}"
        lookback: "{{ lookback | default(4) | int(4) }}"
    - action: shell_command.remux_doorbell_clip
      data:
        filename: "{{ clip_filename }}"
      response_variable: remux_res
    - condition: template
      value_template: "{{ remux_res is defined and remux_res.get('returncode', 1) == 0 }}"
    - event: doorbell_clip_recorded
      event_data:
        clip_filename: "{{ clip_filename }}"
```

### `automations.yaml` (Bounded Wait + Split iOS / Android Notifications)

```yaml
  # 1. Snapshot first, then record MP4 asynchronously with a hard 30s wait
  - variables:
      event_id: "{{ now().strftime('%Y%m%d_%H%M%S') }}"
      snapshot_filename: "doorbell_{{ event_id }}.jpg"
      clip_filename: "doorbell_{{ event_id }}.mp4"
      gif_filename: "doorbell_{{ event_id }}.gif"
  - action: camera.snapshot
    continue_on_error: true
    target:
      entity_id: camera.<CAMERA_SNAP>
    data:
      filename: /media/{{ snapshot_filename }}
  - action: script.turn_on
    target:
      entity_id: script.doorbell_record_clip
    data:
      variables:
        clip_filename: "{{ clip_filename }}"
  - wait_for_trigger:
      - id: recorded
        trigger: event
        event_type: doorbell_clip_recorded
        event_data:
          clip_filename: "{{ clip_filename }}"
      - id: exited
        trigger: state
        entity_id: script.doorbell_record_clip
        to: "off"
    timeout: "00:00:30"
    continue_on_timeout: true
  - variables:
      clip_ready: "{{ wait.trigger is not none and wait.trigger.id == 'recorded' }}"
  - if:
      - condition: template
        value_template: "{{ not clip_ready }}"
    then:
      # For a helper dedicated to this mode: single automation, stop the hung run so slots
      # do not exhaust (note: script.turn_off stops all active runs of a parallel script).
      - action: script.turn_off
        continue_on_error: true
        target:
          entity_id: script.doorbell_record_clip
      - action: persistent_notification.create
        data:
          notification_id: doorbell_clip_timeout
          title: "Doorbell Clip Recording Failed"
          message: "Timed out or failed recording {{ clip_filename }}; falling back to snapshot-only analysis."

  # 2. Run rest_command.antigravity_generate here with:
  #    files: ["{{ '/media/' ~ clip_filename if clip_ready else '/media/' ~ snapshot_filename }}"]
  #    Then guard the steps below with your AI filter (e.g., meaningful_activity == true).

  # 3. Generate compact GIF only after AI filtering passes
  - if:
      - condition: template
        value_template: "{{ clip_ready }}"
    then:
      - action: shell_command.make_doorbell_gif
        continue_on_error: true
        data:
          mp4_filename: "{{ clip_filename }}"
          gif_filename: "{{ gif_filename }}"
        response_variable: gif_res
  - variables:
      gif_ready: "{{ clip_ready and gif_res is defined and gif_res.get('returncode', 1) == 0 }}"

  # Android (animated GIF in notification shade, snapshot fallback)
  - action: notify.<NOTIFY_ANDROID>
    continue_on_error: true
    data:
      title: "{{ notify_title }}"
      message: "{{ notify_message }}"
      data:
        image: "/media/local/{{ gif_filename if gif_ready else snapshot_filename }}"

  # iOS (playable faststart MP4 without content-type: mp4, snapshot fallback)
  - if:
      - condition: template
        value_template: "{{ clip_ready }}"
    then:
      - action: notify.<NOTIFY_IOS>
        continue_on_error: true
        data:
          title: "{{ notify_title }}"
          message: "{{ notify_message }}"
          data:
            attachment:
              url: /media/local/{{ clip_filename }}
    else:
      - action: notify.<NOTIFY_IOS>
        continue_on_error: true
        data:
          title: "{{ notify_title }}"
          message: "{{ notify_message }}"
          data:
            image: /media/local/{{ snapshot_filename }}
```

### Optional Stuck-Automation Watchdog

```yaml
automation:
  - alias: "Doorbell AI Automation Stuck Watchdog"
    trigger:
      - trigger: numeric_state
        entity_id: automation.<DOORBELL_AI_AUTOMATION>
        attribute: current
        above: 0
        for: "00:05:00"
    action:
      - action: persistent_notification.create
        data:
          notification_id: doorbell_ai_stuck
          title: "Doorbell AI Automation Stuck"
          message: "automation.<DOORBELL_AI_AUTOMATION> has remained active for over 5 minutes."
```
