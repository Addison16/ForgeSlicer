# Optional print alerts

ForgeSlice can watch the printers you have added while your phone is asleep. Both integrations are off by default. With neither configured, the background watcher exits immediately. The watcher only reads printer status and, for local detection, a camera snapshot. It never starts, pauses, resumes, cancels or changes a print.

Keep access keys in the private `.env` file on the host. Leave them out of Git, screenshots, support bundles and public proxy logs. Restart or recreate the app container after changing its environment. **Settings** shows which services are configured. **Live** reports monitoring issues for the selected printer.

## Discord notifications

1. Create an incoming webhook for a private channel you control. Use a regular text channel. Copy its HTTPS webhook URL from Discord.
2. Set `DISCORD_WEBHOOK_URL` in `.env` to the complete URL from `discord.com`. Leave it blank to disable sending.
3. Run `docker compose up -d forgeslice`. Check the channel after your next observed print transition.

When enabled, the watcher sends the configured printer name and a short event label to Discord. It suppresses mentions and link previews. It sends no G-code, camera images, filenames, IP fields or printer keys. Avoid including private details in printer names.

The watcher polls about every ten seconds and reports observed starts, pauses, completions, cancellations, errors and shutdowns. It can also report a possible print failure if the local detector is enabled. The first observation after startup or a printer edit establishes a baseline. The watcher waits for a transition before sending anything. Very short events between polls can be missed. Unconfirmed sends display a delivery warning. ForgeSlice does not automatically repeat uncertain requests or replay past events after a restart.

## Local camera analysis

Failure detection uses the standalone [Obico ML API](https://github.com/TheSpaghettiDetective/obico-server/tree/release/ml_api). You can use local analysis without Discord. The app displays a warning in Live when it sees a sustained signal. A camera can miss faults or give false alarms. Keep the same supervision and checks you would use without detection.

### Run the detector on the private Compose network

1. In the ForgeSlice project directory create a file named `compose.obico.yaml` with the following service. It publishes no host port.

```yaml
services:
  obico:
    image: ghcr.io/thespaghettidetective/obico-ml-api-cpu:release
    restart: unless-stopped
    environment:
      ML_API_TOKEN: "${OBICO_ML_TOKEN:?Set OBICO_ML_TOKEN in .env}"
    expose:
      - "3333"
```

2. Set these three values in the existing `.env` file. Generate a fresh token with `openssl rand -hex 32` and replace the example value. The Compose override sends the same token to the detector as `ML_API_TOKEN`.

```dotenv
OBICO_ML_URL=http://obico:3333
OBICO_FRAME_BASE=http://forgeslice:8486
OBICO_ML_TOKEN=replace-with-your-random-token
```

3. Start the app and the detector together.

```sh
docker compose -f compose.yaml -f compose.obico.yaml up -d
```

4. Verify the camera in **Live**. During an active print, wait for a camera monitoring result. If the detector is unavailable, check its logs using `docker compose -f compose.yaml -f compose.obico.yaml logs --tail 20 obico`. Keep these logs private.

The CPU image uses Obico's moving release tag. Pin a tested image tag or digest if you need reproducible deployments. Check the [upstream documentation](https://github.com/TheSpaghettiDetective/obico-server/blob/release/ml_api/README.md) for supported platforms and GPU options.

### Use an existing local detector

Set `OBICO_ML_URL` to the detector's local HTTP origin with its port. Set `OBICO_FRAME_BASE` to the ForgeSlice server origin reachable **from the detector**. The internal Compose port is 8486, even if the host uses a different port. Supply `OBICO_ML_TOKEN` when the existing detector requires one. Both origins must be plain HTTP on a trusted private network, with explicit ports and no paths or credentials. Use private IP addresses or single-label service names that resolve exclusively to private addresses. Loopback addresses refer to the calling container. Do not route these requests through a public hostname.

### What reaches the detector

While a printer is printing, ForgeSlice requests a JPEG from its configured camera. For each check the app issues a random, single-use URL under `/_monitor/`, valid for at most 12 seconds. The detector fetches only that one image. It receives no Moonraker credentials or camera address. The app removes the frame after retrieval, expiry or request completion. No snapshots are written to disk by the watcher. Keep the services on a private network and omit `/_monitor/` paths from any access logs. You can block that route at the external reverse proxy when the detector uses the internal Compose network directly.

ForgeSlice sums the detector's confidence scores across possible failure regions. It smooths that total over a 12-sample span and requires at least seven consecutive readings above 0.8 over at least a minute. The score can exceed 1 and is not a probability. The warning clears below 0.38. The watcher can send at most one failure warning per observed job. A failed camera check interrupts the streak. Paused printers do not request new snapshots. Monitoring state is held in memory and resets on restart or a printer edit.

### Turn monitoring off

If using the optional override, first stop and remove the detector container with `docker compose -f compose.yaml -f compose.obico.yaml rm -sf obico`. Then clear the four monitoring variables in `.env` and recreate ForgeSlice with `docker compose up -d forgeslice`.

## Verification

Run `python -m unittest discover -s tests -p test_monitor.py` from the project root. Tests exercise local mock transports, one-time frame retrieval, invalid hosts, duplicate events, alert timing and shutdown without sending any external requests.

References include [Discord's webhook API](https://docs.discord.com/developers/resources/webhook) and [Obico's standalone detection API and scoring guidance](https://github.com/TheSpaghettiDetective/obico-server/tree/release/ml_api).
