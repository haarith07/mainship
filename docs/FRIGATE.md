# Drones on your Frigate timeline

Frigate knows people, cars and animals. mainship adds drones, on the cameras Frigate already has.

- Your Frigate cameras come into mainship with one press each. The video comes from Frigate's own restream, so no camera gets a second connection.
- When mainship sees a drone on one of them, a **drone** event goes on Frigate's timeline, with a snapshot, a box and Frigate's own recording. It ends when the alert ends.

It's early: it will miss some drones and give some false alerts. Don't rely on it for safety. Everything stays on your network.

## What you need

- mainship on a computer on the same network: [mainship.co/get](https://mainship.co/get). It doesn't use Frigate's detector or a Coral, so it needs a computer with enough power for it. A Raspberry Pi is too slow.
- Frigate with its cameras under **go2rtc**, and port **8554** open. That is where the video comes from.
- Port **5000** (no login), or port **8971** with a Frigate **admin's** username and password.
- Recording switched on in Frigate, if you want the clip with each event.

## Connect

1. In the mainship console, open **Cameras**, then **Bring its cameras in**.
2. Type Frigate's address, for example `192.168.1.10:5000`. Press **Connect**.
3. Press **Watch for drones** next to a camera that sees some sky. mainship tests the picture first.

If a camera says *Not restreamed*, add it under `go2rtc: streams:` in Frigate, with the same name as the camera.

## Good to know

- Pick cameras that see sky. Each one takes computing power, so don't add them all.
- The best stream wins: point go2rtc at the camera's main stream, not the small one. A small drone needs the pixels.
- In Frigate the event is an alert, unless you list `drone` under `review: detections: labels`.
- Frigate's own certificate on port 8971 is remembered the first time and must stay the same. If you replace it, disconnect and connect again.
- The login is kept in `frigate.json` next to your site file, readable only by your user.
- **Disconnect** keeps the cameras you added. They are ordinary streams.
- Home Assistant too? See [HOME_ASSISTANT.md](HOME_ASSISTANT.md).
- Built against Frigate's source of 29 December 2026 and tested with a stand-in, not yet on a real install. Tell us if something doesn't fit: open an issue.
