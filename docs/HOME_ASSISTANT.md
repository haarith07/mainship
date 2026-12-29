# Drone alerts in Home Assistant

mainship watches the cameras you already have and appears in Home Assistant as a device, with a **Drone** sensor you can build automations on.
No radio receiver, no YAML and nothing to install in Home Assistant. It stays on your network.

It's early: it will miss some drones and give some false alerts. Don't rely on it for safety.

## What you need

- mainship running on a computer on the same network, watching at least one camera: [mainship.co/get](https://mainship.co/get).
  A Raspberry Pi is too slow for the detector. Use a Mac, a Windows PC or a Linux computer.
- The **MQTT** integration in Home Assistant, with a broker. The easy one is the *Mosquitto broker* app:
  install it, start it, and Home Assistant offers to add MQTT.
- A username and password the broker accepts. With the Mosquitto app, any Home Assistant user works. Make a separate one for mainship.

## Connect

1. In the mainship console, open **Home Assistant**.
2. Type the broker's address (often `homeassistant.local`), the port (`1883`), the username and the password. Press **Connect**.
3. In Home Assistant, open **Settings → Devices & services → MQTT**. mainship is in the list.
4. Press **Test the drone sensor** in mainship. **Drone** turns on for 5 seconds, with `test: true` in its attributes.

## What appears

| Entity | What it means |
|---|---|
| **Drone** | On while an alert is open and you haven't dismissed it. Attributes: `cameras`, `alerts`, `test` |
| **Drone on** *camera* | The same, for one camera |
| *camera* **watching** | Off when the camera gives no picture, or one too dark to see a drone in |
| **Last drone** | The picture of the newest alert |

If mainship stops, or loses the network, they all turn *unavailable*. An empty sky and a detector that isn't running never look the same.

## A message on your phone

Import this blueprint (**Settings → Automations & scenes → Blueprints → Import blueprint**), then pick the sensor, the picture and your phone:

```
https://github.com/haarith07/mainship/blob/main/home_assistant/drone_alert.yaml
```

## Good to know

- The password is kept in `home.json` next to your site file, readable only by your user.
- Cameras you add or remove in mainship appear and disappear by themselves.
- **Disconnect** in mainship takes the device out of Home Assistant again.
- For every tracked object, not just alerts, use the plain [`mqtt` output](INTEGRATION.md).
- Checked with Home Assistant 2026.12.4.
