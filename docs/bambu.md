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

- **Camera.** P1 and A1 cameras need no setup. For X1, P2 and H2 cameras, including the H2C, turn on LAN live view in the printer's settings. An H2C owner [reports](https://forum.bambulab.com/t/h2c-rtsp-for-camera/256148) that this doesn't need full LAN Only mode. ForgeSlice converts that video to about two pictures a second. To use another camera, enter its MJPEG or JPEG address under **Configure → Camera settings**.
- **Printing.** Slice and send Bambu prints in [Orca desktop](updates.md#desktop-plug-ins). Prepare and Jobs still target SimpleAF machines. For cloud printing, sign in through [Bambu Lab account](updates.md#bambu-lab), which opens Orca.
- **Stopping.** Bambu has no network emergency stop. Use **Cancel**, or the printer's own controls in an emergency.
- **Two nozzles.** H2C, H2D and X2D show the left and right nozzle temperatures separately.

## Network and security

- The ForgeSlice container must reach the printer on TCP 8883, 6000 for P1 and A1 cameras and 322 for X1, P2 and H2 cameras. These are among [Bambu's documented ports](https://wiki.bambulab.com/en/general/printer-network-ports).
- Search runs only when you open it. It checks port 8883 on up to two private /24 networks: the ones used by your ForgeSlice address, saved printers or phone. It cannot tell your network from a public host name, so enter the printer's address in that case.
- ForgeSlice remembers the printer and camera certificates when you add it and checks them before sending the access code again. If the certificate changes, edit the printer and re-enter the code. Add printers on a network you trust.
- The access code is stored on your server and never returned to the browser. It is included in backups.

## Using a Bambu account in Orca

For cloud printing, [start sign-in in Orca](updates.md#bambu-lab). On compatible plug-ins you can complete Google sign-in in a regular browser and return a one-time ticket to Orca. The account stays in the shared Orca profile. Anyone who can control that desktop may be able to use the account.

ForgeSlice has no independent Bambu Cloud client. Bambu describes its cloud as [a private service governed by its user agreement](https://blog.bambulab.com/setting-the-record-straight-on-cloud-access-and-community/). Local printer discovery and live monitoring still work with the printer access code.

## Test without a printer

Run `python -m tools.bambu_simulator` on the same host as ForgeSlice, outside Docker. It needs the `openssl` command and Pillow. Add `127.0.0.1` by address with access code `12345678`. Use `--locked` to act like a printer with Developer Mode off, or `--h2c` for two nozzles with live view off.

The automated tests use this simulator. The connection has not been tested on a physical Bambu printer. Message fields that Bambu does not document come from [OpenBambuAPI](https://github.com/Doridian/OpenBambuAPI/blob/main/mqtt.md), a community reference. Serial number prefixes for X1, P1 and A1 models come from [Bambu's wiki](https://wiki.bambulab.com/en/general/find-sn).
