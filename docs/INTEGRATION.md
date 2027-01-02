# Connecting mainship to other systems

mainship turns every object its cameras see into one **detection record** and sends that record to the systems a site
already runs. The record is the same everywhere; only the way it is sent changes.

```
cameras ─► mainship ─► detection record (mainship.detection/1) ─┬─► JSON lines file
                                                                  ├─► webhook (HTTP POST)
                                                                  ├─► MQTT
                                                                  ├─► Cursor-on-Target (TAK maps)
                                                                  ├─► Milestone XProtect analytics events (VMS alarms)
                                                                  ├─► ONVIF analytics metadata over RTSP (boxes on VMS video)
                                                                  ├─► SAPIENT / BSI Flex 335 v2.0 (counter-drone C2)
                                                                  └─► GET /api/detections, WS /ws/detections
```

mainship only detects and reports. A record says what the cameras saw. It never says an object is hostile; a person decides.

## The record

Schema: [`detection.schema.json`](detection.schema.json). Example (two cameras, site GPS set, alert open):

```json
{"schema": "mainship.detection/1", "site": "Example site", "time": "2026-12-13T18:04:11.250Z", "t": 512.4,
 "target_id": 7, "type": "quadcopter", "label": "Quadcopter", "type_confidence": 0.83, "confirmed": true,
 "cameras": ["north_mast", "east_mast"],
 "position": {"x_m": 300.0, "y_m": 400.0, "z_m": 80.0, "dist_m": 500, "lat": 42.0636, "lon": 24.9036, "alt_m": 240.0},
 "velocity": {"east_ms": 3.0, "north_ms": 4.0, "up_ms": 0.0, "speed_kmh": 18, "heading_deg": 37},
 "bearings": null, "boxes": [{"camera": "north_mast", "left": 0.41, "top": 0.3, "right": 0.43, "bottom": 0.315, "confidence": 0.94}],
 "alert": {"id": 3, "status": "open", "decision": null},
 "known_aircraft": null, "remote_id": null}
```

- **position** needs two or more calibrated cameras. With one camera you get **bearings** (direction only) instead.
- **boxes** say where the object is in each camera's picture, as fractions of the frame, for drawing on video.
- **lat / lon / alt_m** need `site: lat, lon, alt` in the site file.
- Rejected objects (birds, the classifier's "not a drone") are not sent. Known aircraft are sent with `known_aircraft` set.
- An object is sent at most every `interval_s` seconds (default 1), and at once when its alert opens, changes status or
  gets an operator's decision.

## Outputs

Add an `outputs:` list to the site file. Any number, any mix. `python -m mainship check site.yaml` tests each one.

| kind | settings | what it sends |
|---|---|---|
| `jsonl` | `path` | one record per line, appended |
| `webhook` | `url`, `headers`, `timeout_s` | HTTP POST, a JSON list of the records due |
| `mqtt` | `host`, `port`, `topic`, `username`, `password`, `tls`, `qos` | `<topic>/detections/<target id>`; when it has an alert also `<topic>/alerts/<alert id>` (retained) |
| `cot` | `host` (default `239.2.3.1`), `port` (default `6969`), `stale_s`, `ttl` | Cursor-on-Target XML over UDP, for objects with a GPS position |
| `milestone` | `host`, `port` (default `9090`), `cameras`, `message`, `source` | a Milestone XProtect analytics event per camera when an alert opens |
| `onvif` | `port` (default `8554`), `username`, `password`, `bind`, `services`, `http_port` (default `8090`), `discovery`, `advertise_host`, `event_hold_s` | an ONVIF metadata stream per camera over RTSP: every object's box, ~5 frames a second |
| `sapient` | `host`, `port`, `node_id`, `status_interval_s`, `name` | SAPIENT (BSI Flex 335 v2.0) registration, heartbeats and detection reports over TCP |

Every output also takes `interval_s`, `queue` (default 1000) and `only_confirmed` (send only objects judged to be drones,
or with an alert; default `true` for `cot` and `sapient`, `false` for the rest). Sending never slows detection: each output has its own
thread and queue; if an output is down its queue fills and the oldest records are dropped and counted. The console's
`/api/state` and `/api/detections` show each output's `sent`, `dropped`, `errors` and `last_error`.

```yaml
outputs:
  - kind: mqtt
    host: 192.168.1.40
    topic: mainship/example-site
  - kind: cot
  - kind: webhook
    url: https://example.org/mainship-in
    headers: {Authorization: "Bearer CHANGE-ME"}
outputs_key: CHANGE-ME-long-random-string
```

### Testing the wiring

`python -m mainship test-outputs site.yaml` sends one clearly marked TEST detection to each output, 200 m north of the
site centre: `"test": true`, label "TEST - mainship output test", TAK callsign "MAINSHIP TEST", "TEST - not a real
detection" in the XProtect description. Check it arrives on the TAK map, in the broker, at the webhook and as an
XProtect alarm. SAPIENT is only included with `--kinds sapient` (a fusion node may be live), and the ONVIF streams exist
only while mainship runs.

### Reading records directly

- `GET /api/detections` → `{"schema": "mainship.detection/1", "records": [...], "outputs": [...]}`, the newest records.
- `WS /ws/detections` → a JSON list of records each time they change (about 5 times a second).

Both need a console login, or the header `x-mainship-key: <outputs_key>` (`?key=` also works on the WebSocket). The key
opens only these two routes, nothing else.

### TAK (ATAK, WinTAK, iTAK)

With `kind: cot`, confirmed drones that two cameras place in 3D appear on TAK maps on the same network. The CoT type is always an
unknown-affiliation UAS (`a-u-A-M-H-Q` rotary, `a-u-A-M-F-Q` fixed-wing, `a-u-A` other); the uid is
`mainship-<site>-<target id>`; tracks go stale after `stale_s` (10 s) without an update. For a TAK server, point
`host`/`port` at its UDP CoT input.

### Milestone XProtect

`kind: milestone` sends an XProtect **analytics event** when a mainship alert opens: one per camera that sees the object,
tied to that XProtect camera, with the object's box so XProtect draws it on the video. It is not sent again for the same
alert, and not at all once an operator dismisses it.

```yaml
outputs:
  - kind: milestone
    host: 10.0.0.2                 # the XProtect Event Server
    message: mainship drone alert  # must match an Analytics Event defined in the Management Client
    cameras:                       # mainship camera id -> the XProtect camera
      north_mast: 192.168.1.20     # its address as XProtect knows it ("ip:port,channel" for channel 2+ of an encoder)
      east_mast: {guid: 068680AB-5350-4AC7-A47E-652300B16252}   # or its XProtect camera GUID
```

In the XProtect Management Client: turn on **Tools > Options > Analytics Events**, allow **only mainship's address**
(the port has no login, so anyone who can reach it could send events), then add an Analytics Event named like `message`
and an alarm definition that uses it. XProtect answers `Warning: Device not known` / `Event message not known` when a
camera or message does not match, and then raises no alarm. mainship says so in the output's `last_error`, keeps the alert and
tries again every 2 minutes for a day, so it still arrives once the camera or event is set up. The XML follows Milestone's
published `AnalyticsEvent.xsd` (tested in `tests/test_vms_sapient.py`).

### SAPIENT (BSI Flex 335 v2.0)

`kind: sapient` makes mainship a SAPIENT sensor node. It connects to a fusion node (or Dstl's SAPIENT middleware) over
TCP, each message a 4-byte little-endian length followed by a protobuf `SapientMessage`, and sends:

- **Registration** once per connection: a fixed EO camera node, detect only, classes `Air Vehicle` >
  `UAV Rotary Wing` / `UAV Fixed Wing`, lat/lon (WGS84) or range-bearing (true north) locations, ENU velocity in m/s.
- **StatusReport** every `status_interval_s` (default 5 s) with the site location; `SYSTEM_GOODBYE` on shutdown.
- **DetectionReport** per record: lat/lon/alt when two or more cameras fix the object, otherwise azimuth/elevation from
  the camera (one bearing, no range); confidence; a classification only for objects judged to be drones or with an
  alert; velocity; the Remote ID serial as `id` when one is matched. The same object keeps the same `object_id`.
- **Alert** when a mainship alert opens (`ACTIVE`), an operator confirms (`ACKNOWLEDGE`) or dismisses it (`REJECT`),
  and when it ends (`CLEAR`), with its location, confidence and a link to the object's detection reports. Sent once per
  change, not with every report. `AlertAck`s from the fusion node are counted in the output status.
- **TaskAck: rejected** for any task. mainship takes no tasks: it detects and reports, nothing else.

```yaml
outputs:
  - kind: sapient
    host: 10.0.0.20
    port: 5020
    # node_id: 6f582b41-6c88-481c-bb0f-6021a1739f57   # default: a UUID made from the site name (same every run)
```

The message classes are generated from Dstl's published proto files (`mainship/sapient_pb`, Apache 2.0) and need
`pip install protobuf`. Every message mainship builds is checked against the mandatory, ULID and UUID marks in those
files (`mainship.sapient.validate`), the first checks Dstl's test harness makes. SAPIENT itself has no login or
encryption: run it on the protected network the fusion node is on, or over a VPN. It has not yet been run against the
harness itself or a real fusion node.

### ONVIF analytics metadata (Profile M stream)

`kind: onvif` runs a small RTSP server with one metadata-only stream per camera:
`rtsp://<mainship machine>:8554/mainship/<camera id>`. Each engine cycle (about 5 a second, also when nothing is seen)
it sends an ONVIF `tt:MetadataStream` document with a `tt:Frame` for that camera and one `tt:Object` per object:
its box (`Shape/BoundingBox`, ONVIF normalised coordinates, -1 to 1 with y up), `Class/Type` = `Drone` with a likelihood
once mainship judges it a drone, and `GeoLocation` when two or more cameras fix it. Transport is RTP over the RTSP
connection or over UDP, the document split across RTP packets with the marker bit on the last one, as in the ONVIF
Streaming spec. `username` and `password` are required: the streams need an RTSP digest login, like a camera's, and the
ONVIF services a WS-Security digest login (a captured request cannot be replayed). Only on a closed test network,
`allow_no_login: true` turns the login off.

```yaml
outputs:
  - kind: onvif
    port: 8554
    username: vms
    password: CHANGE-ME-long-random
```

**Found by the VMS by itself.** Unless `services: false`, mainship is also a small ONVIF device:

- **WS-Discovery** (239.255.255.250:3702): answers a VMS's search with "NetworkVideoTransmitter", the scope
  `onvif://www.onvif.org/Profile/M` and the device address. Turn off with `discovery: false`.
- **Device service** `http://<host>:8090/onvif/device_service`: GetSystemDateAndTime, GetDeviceInformation, GetServices,
  GetServiceCapabilities, GetCapabilities, GetScopes.
- **Media2 service** `/onvif/media2_service`: one profile per camera (`mainship_<camera id>`) holding only a metadata
  configuration; GetStreamUri gives that camera's RTSP metadata stream.
- **Analytics service** `/onvif/analytics_service` (read-only): per camera, analytics configuration
  `analytics_<camera id>` with one module (`DroneDetector`) and one rule (`DroneAlert`, whose events are the topic
  below); GetSupportedAnalyticsModules, GetAnalyticsModules, GetSupportedRules, GetRules, GetSupportedMetadata (a sample
  frame). Each Media2 profile holds this analytics configuration beside its metadata configuration.
- **Event service** `/onvif/event_service`: PullPoint subscriptions (CreatePullPointSubscription, PullMessages,
  Renew, Unsubscribe, SetSynchronizationPoint, GetEventProperties). One topic, `tns1:RuleEngine/mainship/DroneAlert`,
  a property event per camera (Source `VideoSource` = camera id, Key `AlertId`, Data `State`, `ObjectId`, `Type`,
  `Confidence`): `State` true while the alert is open, false when it closes, is lost or an operator dismisses it.
  A new subscription first gets the alerts that are open right now (`Initialized`). A camera that loses sight of an
  open alert's object for under `event_hold_s` (3 s) does not flip the alarm off and on. The same events also ride
  the RTSP metadata stream as `tt:Event`. In the VMS, make a rule on this topic with `State = true`.

Requests need a WS-Security UsernameToken with the same username/password (only GetSystemDateAndTime is open, as ONVIF
requires). Everything else, including every Set or Create operation, answers `ActionNotSupported`: a VMS can read
from mainship but cannot change it. If the VMS sees mainship at a different address than the one it detects for itself
(NAT, Docker), set `advertise_host`. With Docker, discovery needs `network_mode: host`.

The profiles carry metadata only. Add the real cameras to the VMS as usual for video, and mainship as an ONVIF device
for the analytics; then link each mainship profile's metadata to its camera in the VMS.

Tested: the documents pass ONVIF's own `metadatastream.xsd` (XSD 1.1); `ffmpeg` reads the stream over TCP and UDP with
the login and refuses a wrong password; a standard ONVIF client (python `zeep` with ONVIF's current device and Media2
WSDLs, digest UsernameToken) runs every operation above including a PullPoint subscription during a live run, and
`WSDiscovery` finds the device. Frames with events also pass `metadatastream.xsd`. Not yet tested with a real
VMS, and not yet run through the ONVIF conformance test tool (members only).

### Genetec and other VMSs

Use the webhook or MQTT output with the VMS's generic event or rule integration, so a mainship alert can raise a VMS
alarm and bookmark the camera.

### Planned

- A run through the **ONVIF conformance test tool** for Profile M (needs ONVIF membership or a member partner).
- A run against **Dstl's SAPIENT test harness** and middleware, an XProtect test system, and a real ONVIF VMS.

All are built from the same record, so anything that reads the record now keeps working.
