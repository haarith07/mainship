# Changelog

## Unreleased (on main)

### Connect to other systems
- One detection record for every object (`mainship.detection/1`, [schema](docs/detection.schema.json)), including
  where it is in each camera's picture (`boxes`).
- Outputs: JSON lines, webhook, MQTT, Cursor-on-Target for TAK maps, Milestone XProtect analytics events, ONVIF
  metadata streams, SAPIENT (BSI Flex 335 v2.0). Setup: [docs/INTEGRATION.md](docs/INTEGRATION.md).
- ONVIF device: WS-Discovery, device, Media2, event (PullPoint) and analytics services, read-only, digest login
  required, replayed requests refused.
- SAPIENT sensor node: registration, status, detection reports and alerts; tasks are always rejected.
- `GET /api/detections` and `WS /ws/detections` with an `outputs_key`.
- `python -m mainship test-outputs site.yaml` sends one clearly marked TEST detection to each output.
- Pre-flight `check` covers every output; the console header shows each output's health.

### Fixed
- **Missed alerts on slow computers.** Below about 7.5 frames/s per camera the wing-beat check never got enough frames,
  so objects over 10 px never alerted. Steady, confident detections now stand in for it, and the console says so.
  On 94 held-out Halmstad clips at 2 frames/s: 37/38 drone clips confirmed (was 1/38), 0/56 bird, plane and helicopter clips.
- A live camera that dropped out stayed off until a restart. It is now retried until it is back.
- The console's live view stopped updating once an alert had a 3D track (an internal array was sent to the browser).

### Project
- Tests run on every push (GitHub Actions, Python 3.11 to 3.13).

## 0.1.0

First public version: multi-camera detection, tracking and 3D fusion, drone-type classification, flight data and
Remote ID cross-checks, alerts with operator decisions, launch-zone estimate, console with logins and two-factor,
Docker image, synthetic test site.
