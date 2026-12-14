# Overscan for Home Assistant

A Home Assistant integration for [Overscan](https://github.com/burkben/Overscan),
which syncs Philips Hue lights with a Samsung Tizen TV. It shows the sync state,
has a switch that starts and stops sync, and selectors for the room and the
picture settings. An automation can turn sync on when the TV switches to a game
console or film.

It talks to the TV over Overscan's local API on port 8765. Nothing goes through the cloud.

## Requirements

- Overscan with its local API on the TV.
- On most TVs, Overscan's service starts with the TV, so the API answers while
  Overscan's menu is closed. On TVs where it doesn't, the API answers once
  Overscan has been opened after the TV was powered on.
- Home Assistant 2025.2 or later, on the same network as the TV.
- A fixed IP address for the TV, for example a DHCP reservation in your router.
  If the address changes, use **Reconfigure** on the integration to enter the
  new one.

## Install

### Home Assistant Marketplace

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=NullScope&repository=overscan-homeassistant&category=integration)

The button opens this repository in your Home Assistant's Marketplace
(Home Assistant 2026.11 or later). Install **Overscan**, then restart Home
Assistant. Or add it yourself:

1. Go to **Settings → Marketplace** and choose **Add from link**. This needs
   a GitHub account connected to the Marketplace.
2. Add `https://github.com/NullScope/overscan-homeassistant` as an
   **Integration**.
3. Install **Overscan**, then restart Home Assistant.

Before Home Assistant 2026.11, the Marketplace was the separately installed HACS.
There, add the link under HACS → menu → **Custom repositories** instead.

### By hand

Copy `custom_components/overscan` into the `custom_components` folder of your
Home Assistant configuration, then restart Home Assistant.

## Add the TV

[![Open your Home Assistant instance and start setting up Overscan.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=overscan)

1. On the TV, open Overscan → **Settings → External access**. The page shows
   the TV's IP address and a six-character pairing code. Keep it open: until a
   device is paired, the TV answers only while this page is open.
2. In Home Assistant, select the button above, or go to **Settings → Devices &
   services → Add integration** and choose **Overscan**.
3. Enter the TV's IP address.
4. Enter the pairing code from the TV. Keep **Device name** as
   `Home Assistant`, or choose another name if this TV is already paired with
   another device of that name.

The TV then shows **Registered Home Assistant**, and Home Assistant keeps the
API key it received. The key itself is never sent again: starting and stopping
sync are signed with HTTP Digest (SHA-256).

The code works only while the External access page is open, and only once.
After five wrong attempts, the TV shows a new one.

## Entities

| Entity | Shows or does |
| --- | --- |
| **Sync** (switch) | On while sync is on. Turning it on or off works like Start and Stop in the TV menu |
| **State** (sensor) | Setup needed, Off, Standby, Waiting, Connecting, Streaming, Restoring lights, Retrying, Stopped or Error |
| **Screen** (sensor) | On, Dimmed or Off, from the TV's display state. Unknown on TVs that don't report it |
| **Room** (selector) | The Hue Entertainment area Overscan uses. Changing it during sync releases the old room before starting the new one. Rooms with the same name get a number |
| **Brightness** (selector) | Dim, Standard, Bright, Brighter or Brightest, as in the TV menu |
| **Color** (selector) | Average or Dominant |
| **Response** (selector) | Current, Direct, Output-clocked or Fast, from Settings → Response experiment |
| **Receiving picture** (diagnostic binary sensor) | On while picture colors are arriving from the TV. Useful when sync is on but the lights don't follow the picture |
| **Resume on wake** (diagnostic binary sensor) | Whether sync left on resumes by itself after the TV wakes |
| **Art Mode setting** (diagnostic sensor) | Keep syncing, Pause on TV or Pause via API, from Settings → Art Mode |
| **Art Mode** (diagnostic sensor) | On or Off while the TV has a reading; unknown otherwise |
| **Art Mode pause** (diagnostic binary sensor) | On while Art Mode, or a missing Art Mode report, holds sync |
| **Art Mode detected** (diagnostic binary sensor) | Whether artwork was seen since the TV service started |
| **Service started** (diagnostic sensor) | When Overscan's service on the TV last started |

The state and the settings are read every 10 seconds, and right after a switch
or selector is used. When the TV is unplugged or off the network, the entities
become unavailable. Until setup is finished on the TV, the selectors and the
Resume on wake and Art Mode entities are unavailable. The Room selector is also
unavailable while the TV reads the room list from the bridge.

Resume on wake and the Art Mode setting can only be changed on the TV.

When the TV's screen turns off, Overscan releases the lights and sync waits in
**Standby**. It also waits there when the TV service starts, unless **Resume on
wake** is on in Overscan's settings. The Sync switch shows off during Standby,
because the lights don't follow the picture. Turning it on resumes sync, as
opening Overscan's menu does.

The TV doesn't start sync while its screen is off, so an automation can't light
the room for a TV in standby. Turning the switch on then shows an error, and
the Screen sensor shows Off. Turning sync off always works. On TVs that don't
report their screen state, starting isn't blocked.

If the TV can't start sync for another reason, for example because setup isn't
finished, no room is chosen or Art Mode holds sync, turning the switch on shows
the TV's reason.

### Art Mode on The Frame

Overscan's **Settings → Art Mode** decides what sync does during artwork:
**Keep syncing**, **Pause on TV**, where the TV detects artwork itself, or
**Pause via API**, where another device reports it. Try **Pause on TV** first.
Some TVs hide their Art app from Overscan; **Art Mode detected** shows whether
the TV saw artwork since its service started.

For **Pause via API**, Home Assistant can report artwork from a binary sensor
that is on while artwork shows and off during ordinary viewing, for example a
[template binary sensor](https://www.home-assistant.io/integrations/template/)
over your Frame integration's Art Mode attribute. A TV power switch, a paused
film or a still picture can't tell artwork from viewing.

1. Go to **Settings → Devices & services → Overscan** and choose
   **Configure** on the TV's entry.
2. Choose the sensor as **Art Mode sensor**.
3. On the TV, choose **Settings → Art Mode → Pause via API**.

The TV holds sync at startup and after each time its screen was off, until it
hears that artwork has ended. Home Assistant reports the sensor when it
changes, and again whenever the TV has lost the reading, such as after a wake.
It doesn't report while the screen is off or the sensor is unavailable, and
reporting never starts or stops sync: an Art Mode pause only holds sync that
is on. If the sensor stops working, choose **Keep syncing** or **Pause on TV**
on the TV. Clear the sensor under **Configure** to stop reporting.

### Example: sync while a console is on

```yaml
automation:
  - alias: Hue sync for the console
    triggers:
      - trigger: state
        entity_id: media_player.living_room_tv
        attribute: source
    actions:
      - action: >
          {{ 'switch.turn_on' if trigger.to_state.attributes.source == 'HDMI1'
             else 'switch.turn_off' }}
        target:
          entity_id: switch.overscan_sync
```

## Pair again

On the TV's External access page, you can forget one paired device or all of
them. When Home Assistant's key stops working while the TV still answers, Home
Assistant shows a notification to pair again: open External access on the TV
and enter the code it shows.

Once no device is paired and the page is closed, the TV stops answering on port
8765, so the entities become unavailable instead. To pair again:

1. On the TV, open Overscan → **Settings → External access** and keep it open.
2. In Home Assistant, go to **Settings → Devices & services → Overscan**, open
   the menu of the TV's entry and choose **Reconfigure**.
3. Enter the pairing code the TV shows, and save.

Reconfigure also changes the TV's IP address. Leave the code empty to keep the
current pairing.

## Security

The API uses plain HTTP on your local network. Anyone on the network can read
the sync state. Starting and stopping sync and the settings need the key, which never crosses the
network, and each signed request can't be replayed, but the traffic isn't
encrypted. Use it on a network you trust. Diagnostics downloads leave the key
out.

## Development

The tests run a stand-in for the TV's API, including its Digest checks. Home
Assistant doesn't install on Windows, so run them on Linux, macOS, or in a
container:

```bash
docker run --rm -v "$PWD:/src:ro" python:3.14-slim sh -c "cp -r /src /work && cd /work && pip install -q -r requirements_test.txt && python -m pytest -q"
```

## License

MIT, like Overscan. See [LICENSE](LICENSE).
