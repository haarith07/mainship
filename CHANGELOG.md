# Changelog

## Unreleased

- **An alert isn't lost when Milestone XProtect isn't set up right.** XProtect accepts an event it can't match to a camera or an event name, but raises no alarm. mainship used to
  count that as delivered. Now it says what to correct, keeps the alert for a day and tries again every 2 minutes.
- **The installer checks what it downloads.** uv, the small tool that brings Python, is now a fixed version with a fixed fingerprint. A damaged or changed file is thrown away.
- **An alert isn't lost when the other system is down.** If Milestone or your webhook doesn't answer, mainship keeps the alert for a day and sends it, with its own time, when it
  answers again, also after a restart or a power cut. If somebody says "not a drone" first, nobody else is woken. The console also stops calling a system "down" once it works again.
- **See it work before you own a camera.** On the empty screen, press "Or see it on a sample first": a short film of a real drone plays as if it were a camera, and mainship
  finds it. Sample alerts never ring your phone, and never count in reports.
- **A new main screen.** One line says what is happening and one button says what to do next. The picture comes first, and the log is in plain words. Keys: Y, N, D, M, 1 to 9, H.
- Camera names can have spaces: "Yard camera" works.
- **Fewer boxes in the wrong place.** On slow computers it could sit on a leaf or a branch, and on a drone seen from the side it could shrink onto one motor: that now happens less than half as often. When mainship
  isn't sure where the drone is in the live picture, it draws no box instead of a wrong one.
- **Security:** a power cut at the wrong moment could leave the login secret empty, and logins signed with an empty secret can be forged. An empty or short secret is now
  replaced, and everybody signs in again. Taking away somebody's role works at once, not at their next sign-in.
- Setting the computer's clock back no longer quiets the other systems or stretches a login lock-out.
- Settings files survive a power cut: there is never half a file. A ruined calibration file no longer stops the start.
- **mainship never goes blind without saying so.** One error in the detector or the log could end the watching while the console still said "live". Now it carries on after an
  error, and the console, `/healthz` and your phone say when a camera isn't really being watched.
- **A full or broken disk no longer stops alerts.** The log moves into memory and is written back when there is room. A log a power cut ruined is put aside, never deleted.
- **A real drone's alert could close by itself.** On fast computers, one badly drawn box looked like beating wings, so the drone was called a bird. Fixed: only a steady beat
  counts now. Once a person confirms a drone, nothing in mainship can overrule them. Please update.
- **Security:** a view-only login could send drone ID signals to `/api/remoteid`. It now needs the receiver's key, or the operator role. Update if you give people view-only logins.
- **Security:** other web pages can't frame the console, change its settings or read its live connection. Requests over 2 MB are refused.
- **Slow computers:** the console now says when the computer can't look often enough at its cameras, and what to do about it. Alerts there also stay open between looks
  instead of closing after 8 seconds. Big cameras (4K, 30 pictures a second) take less of the processor.
- A camera that freezes or drops now shows "no signal" at once, also while a slow computer is busy with another camera. The box in the live picture is no longer drawn beside
  a drone that has moved on since the last look.
- A close drone against a broken, bright sky is boxed whole. The box could shrink onto its light or lens.
- A camera that keeps freezing no longer flips between "back" and "no signal": it counts as back after two seconds of new pictures.
- **Reolink:** many come with their video link switched off. mainship now notices, and says which switch to press in the Reolink app.
- Remote ID: an ID or callsign heard over the radio is cleaned before it is shown or logged, impossible positions are ignored, and a receiver is only let in when the site file has a key.
- The model loads as soon as mainship starts, so the first camera you add is watched sooner. While it loads, the console says so.
- The start window prints one plain line when a camera loses its signal or comes back, instead of pages of decoder messages.
- Tested against stand-in cameras with sound, portrait and twin-lens pictures, 4K H.265, a changing picture size and lost packets.
- **Home Assistant app:** add the repository, press Install, and mainship opens in the sidebar, behind Home Assistant's own login. With the Mosquitto broker app the drone
  sensors appear by themselves. For Intel and AMD computers. See [docs/HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md).
- **Install with one line** on Mac, Windows and Linux, without git or Python. Run it again to update; cameras and history stay.
- **Frigate:** bring its cameras in with one press each, and see every drone on Frigate's timeline with its recording. See [docs/FRIGATE.md](docs/FRIGATE.md).
- **Home Assistant:** a new page in the console connects mainship to Home Assistant over MQTT. A **Drone** sensor, one for each camera, and the last picture appear by
  themselves; they turn unavailable if mainship stops. A ready-made phone alert is in `home_assistant/`. See [docs/HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md).
- A camera whose picture is nearly black says "too dark to see" and raises no alerts.
- **Phone alerts (optional):** a new page in the console connects this computer to [mainship Cloud](https://mainship.co/cloud), a paid service that sends alerts to
  your phone anywhere and warns you when the computer or a camera goes quiet. Off unless you paste a key. It never sends video, camera passwords or your position; the
  code is `mainship/cloud.py`. The detector stays free, and the ntfy phone message (`phone:` in the site file) still works without it.
- Sites with two or more cameras: a speck that never moves and that the detector has not called a drone waits 10 seconds instead of 2.
- Sites with two or more cameras: a bird recognised by its wing beats no longer raises an alert the moment the camera that saw it best loses it.
- Sites with two or more cameras and flight data: a known plane in one camera and a bird close to another could line up by chance and raise a short false alert.
  A camera view that points at a known plane no longer counts towards an alert.
- **Windows with an NVIDIA card:** the first install now gets the version that uses the card. Before, mainship ran on the processor only, many times slower. If you
  installed it earlier, the next start does this by itself.
- Linux without an NVIDIA card: the install is several GB smaller.
- The start window says what mainship runs on: the graphics card, Apple graphics or the processor.
- **History:** every alert keeps a picture and a short clip on your computer for 30 days. Answer "Was it a drone? Yes / No" any time, also after a restart. The top bar shows how many still need checking.
- `tools/trial_report.py` makes a one-page report of a test: false alerts, flights caught, hours watched. Setup guide for testers: `docs/TESTER_GUIDE.md`.
- New opening screen: an eye drawn in code characters follows a drone, locks on, and turns into the logo. It plays each time the console is opened (7.7 s), not on a refresh; any
  key, click or open alert ends it.
- The console says "Possible drone on <camera>: checking" while it is still deciding, instead of "Sky clear".
- Adding a camera: mainship works out the address by itself for the common makes, also when ONVIF is off or on another port (Tapo, Reolink). It tries a
  wrong password at most twice, so it does not lock the camera. "Find cameras" also lists cameras that only have their video port open.
- Newer cameras that ask for a SHA-256 login now work, and pasted addresses may hold a password with @, / or #. Clearer reasons when a camera won't connect.
- The first-time model download tries again when GitHub is busy or the connection drops, and carries on where it stopped.
- Slower computers (under about 1 look a second) can now give the faster alert too. Before, they missed drones that stayed in view for only 10 seconds.
- Faster alerts: a single camera that is sure of a drone alerts after 3-4 seconds instead of 10. On held-out clips (16 drones, 55 birds, planes and
  helicopters) and 44 scenes without a drone, false alerts stayed the same.
- Close drones: the box now goes round the whole drone. It used to shrink onto one motor or leg.
- The box no longer shrinks onto a lens, a leg or a gap of a close drone, for example a dark drone against bright clouds.
- Close drones are no longer taken for birds when the detector's box changes size, and get one box instead of two or three, also when they lie across two parts of a large picture.
- The ALERTS number counts every open alert. It could drop to 0 while an alert was still waiting for an answer.

## 0.1.1 (24 December 2026)

Same detector as 0.1.0. Everything around it is easier to run.

### Connect cameras
- `python3 start.py`: installs, downloads the model, opens the console. This computer only, no login.
- **Add camera** in the console (admin): finds ONVIF cameras on the network, or takes an address, stream or webcam. Tests the picture
  first, explains what is wrong (login, address, RTSP off), and starts watching without a restart.
- `python -m mainship find-cameras` and `add-camera` do the same from the command line.
- Live cameras: always the newest frame, reconnects by itself, notices a frozen picture after 5 s.
- All cameras share one copy of the model and take turns; without a graphics card mainship checks the parts of the picture that move
  or hold a followed object first, and every other part in turn.
- A camera without a position still alerts. It is never used for 3D or matched to a known aircraft.
- With no positions set, the console shows the live picture instead of an empty map.
- New sites from `tools/setup_site.py` start with no cameras instead of made-up ones.

### Fixed
- Windows: mainship no longer stops when its output goes to a log file, site setup works when the site is on another drive, and folders with
  letters like "ë" are read correctly. Checked on a clean Windows machine: install, console, a drone found, all tests.
- The box now fits the drone. v0.1's own boxes on small drones are often 10-30 times too wide; mainship now finds the object inside that box, and
  the box follows it between looks. On 306 frames from 16 real clips (compared with boxes from a second, tighter detector) it sat on the drone in
  92.5%, on something else in 2.6%, and in the rest the detector's own box is drawn. Detection, tracking and the alert rules are unchanged.
- Cameras can be removed in the console (Cameras, then Remove). Past alerts stay in the history.
- Sites made by `tools/setup_site.py` (also in Docker) could not find the model, and a camera without a working detector looked as if it was
  only starting. The model is now also looked for next to the site file and in `models/`; if it is still missing, the console, the log and
  `/healthz` all say so.
- The alert history of a site is kept next to its site file, so a Docker update no longer loses it.

### Console
- Opening screen drawn in code characters. The full version plays once, after that just the logo; any key, tap or open alert ends it, and it
  never plays for people who ask their system for less motion.
- With no cameras, or none live, the console now says that nothing is being watched instead of "Sky clear", and offers to add the first one.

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
- **Slow and jerky on laptops.** The live picture is now drawn straight from the camera instead of waiting for the detector, and slow
  computers check fewer parts of the picture per look. One 720p camera on 2 processor cores: 0.3 to 12 picture updates/s, 0.29 to 0.65 looks/s.
- **Background shown as drones.** A red box now means an open alert. Amber is a possible drone, thin grey is still being checked.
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
