# Connect a Bambu Lab printer

ForgeSlice connects straight to the printer on your network. Your Bambu account and password are never entered in ForgeSlice.

1. Tap **Add printer → Bambu Lab printer**. ForgeSlice looks for printers on your network.
2. Tap your printer. On its screen, open the network settings and find the **Access Code**. See [Bambu's guide](https://wiki.bambulab.com/en/knowledge-sharing/enable-lan-mode).
3. Enter the code and tap **Connect printer**. The printer opens on **Live**.

If nothing is found, choose **Enter an address instead** and type the printer's IP address. Reserve that address in your router so it stays the same.

## What works

| | Default printer settings | LAN Only with Developer Mode |
| --- | --- | --- |
| Status, temperatures, layers and time left | Yes | Yes |
| Chamber light | Yes, where the firmware accepts it | Yes |
| Pause, resume, cancel and speed | On firmware without authorization control | Yes |
| Bambu Cloud and Bambu Handy | Yes | No |

Bambu says printers keep sharing [status without authorization](https://blog.bambulab.com/p/a1a5ea3f-ee11-4788-90b0-35f3420713cc/), while starting prints and motion, temperature and fan control require it. [Developer Mode](https://wiki.bambulab.com/en/software/third-party-integration) removes that check but works only in LAN mode. Bambu [does not provide support](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect) for Developer Mode, and you are responsible for securing your network. You don't need it to monitor a printer.

- **Camera.** P1 and A1 cameras need no setup. Some printers need LAN Mode Liveview turned on. X1, P2 and H2 cameras, including the H2C, use RTSP. Turn on the printer's LAN live view setting, run a gateway such as [go2rtc](https://github.com/AlexxIT/go2rtc) that converts the stream to MJPEG or JPEG, then enter its address under **Configure → Camera settings**. An H2C owner [reports](https://forum.bambulab.com/t/h2c-rtsp-for-camera/256148) the stream at `rtsps://bblp:CODE@PRINTER-IP:322/streaming/live/` over TCP, without turning on full LAN Only mode.
- **Printing.** Slice and send Bambu prints in [Orca desktop](updates.md#desktop-plug-ins). Prepare and Jobs still target SimpleAF machines. For cloud printing, sign in through [Bambu Lab account](updates.md#bambu-lab), which opens Orca.
- **Stopping.** Bambu has no network emergency stop. Use **Cancel**, or the printer's own controls in an emergency.
- **Two nozzles.** H2C, H2D and X2D show the left and right nozzle temperatures separately.

## Network and security

- The ForgeSlice container must reach the printer on TCP 8883, and 6000 for P1 and A1 cameras. These are among [Bambu's documented ports](https://wiki.bambulab.com/en/general/printer-network-ports).
- Search runs only when you open it. It checks port 8883 on up to two private /24 networks: the ones used by your ForgeSlice address, saved printers or phone. It cannot tell your network from a public host name, so enter the printer's address in that case.
- ForgeSlice remembers the printer and camera certificates when you add it and checks them before sending the access code again. If the certificate changes, edit the printer and re-enter the code. Add printers on a network you trust.
- The access code is stored on your server and never returned to the browser. It is included in backups.

## Why there is no Bambu account sign-in

No public sign-in for third-party apps was found in Bambu's documentation as of December 2026. Bambu calls its cloud [a private service governed by its user agreement](https://blog.bambulab.com/setting-the-record-straight-on-cloud-access-and-community/), does not allow software to impersonate its own clients, and points people who want more control to Bambu Connect, LAN Mode and Developer Mode.

## Test without a printer

Run `python -m tools.bambu_simulator` on the same host as ForgeSlice, outside Docker. It needs the `openssl` command and Pillow. Add `127.0.0.1` by address with access code `12345678`. Use `--locked` to act like a printer with Developer Mode off, or `--h2c` for two nozzles and no built-in camera.

The automated tests use this simulator. The connection has not been tested on a physical Bambu printer. Message fields that Bambu does not document come from [OpenBambuAPI](https://github.com/Doridian/OpenBambuAPI/blob/main/mqtt.md), a community reference. Serial number prefixes for X1, P1 and A1 models come from [Bambu's wiki](https://wiki.bambulab.com/en/general/find-sn).
