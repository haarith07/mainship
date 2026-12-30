# mainship

Drone alerts from the cameras you already have.

It's early: it will miss some drones and give some false alerts. Don't rely on it for safety.

## What you need

- Home Assistant OS on a PC or mini PC (Intel or AMD, 64-bit) with about 3 GB of memory and 4 GB of disk to spare. A Raspberry Pi or Home Assistant
  Green is too slow for the detector: run mainship on another computer and connect it, see
  [the guide](https://github.com/haarith07/mainship/blob/main/docs/HOME_ASSISTANT.md).
- A camera with a video link (RTSP or ONVIF): Reolink, Tapo, Hikvision, Dahua, Axis and most others. Or Frigate.
- For the sensors: the **Mosquitto broker** app and the MQTT integration.

## Start

1. Press **Start**, then **Open web UI**. The first start takes a minute.
2. Press **Add your first camera**. Give its address, username and password, or bring your cameras in from Frigate.
3. With Mosquitto running, mainship appears under **Settings → Devices & services → MQTT** by itself. If you add Mosquitto later, restart mainship.

There is nothing to set on the Configuration tab.

## What appears

**Drone** (on while an alert is open), **Drone on** each camera, *camera* **watching**, and **Last drone** (a picture). If mainship stops they turn *unavailable*.

## Good to know

- Without a graphics card mainship looks at each camera about once every second or two, and uses a lot of the processor while something moves.
- "Find cameras" can't search your network from inside Home Assistant: type the camera's address.
- **Reolink:** many come with the video link switched off. In the Reolink app: the camera's settings, Network, Advanced, Server Settings, then switch on RTSP and ONVIF. Battery models don't have it.
- Alerts, pictures and camera passwords are kept inside the app and are part of its backup (pictures and clips are left out).

## Help

[Open an issue](https://github.com/haarith07/mainship/issues) or write to hello.mainship@gmail.com. Licence: Apache 2.0.
