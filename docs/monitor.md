# AI print monitoring

ForgeSlice can check a photo from a printer while a print runs, even with your phone asleep. **Settings → AI print monitoring** controls each printer separately. Start with **Warn only** and check the results on a supervised print before selecting **Pause and warn**. The same settings are available in **Live**.

## Set up a printer

1. In **Live**, make sure you can see the part and the bed. Use the camera controls to check still images. For a Bambu printer, see [LAN live view and control access](bambu.md).
2. Choose a printer in **AI print monitoring**. If you have two connections to one printer, use just one for monitoring.
3. Choose **ChatGPT**, **Local model** or **Built-in**. If you already run Obico, you can also choose **Obico**. Switching detectors selects **Warn only** until you choose a response and save it.
4. Tap **Test photo**. This requests one new snapshot and shows the model response, even while idle. It cannot send a printer command, notify Discord or enable background checks. An empty bed may give an inconclusive result.
5. Choose a response and tap **Enable**. For the three main options the server checks about once a minute by default. It waits for two consecutive, different photos showing the same failure at or above the threshold. Choose 30 seconds, 1, 2 or 5 minutes and a threshold of 85, 90 (default) or 95. A minute between checks means up to about 60 image requests per hour per active printer. Analysis time or a busy server can extend the interval.
6. Inspect the warning and the printer before using **Resume**. To stop, select the printer again and tap **Turn off monitoring**. Changing the configured camera, printer address or machine clears that printer’s custom monitoring settings.

## ChatGPT

Choose **Continue with ChatGPT** and approve plan usage on OpenAI’s page. Use a personal, trusted installation. This is a shared workshop connection. Anyone with the workshop password can use it for camera checks. OpenAI receives a resized JPEG and the inspection instructions for each check. Plan or credit usage continues with the app closed. [Manage usage](https://chatgpt.com/settings/usage)

- **Phone or Unraid** — Approve in the new tab. The last page may say it can’t be reached because it points to the browser device. Copy the entire address starting with `http://127.0.0.1:1455/auth/callback`. Paste it into the original ForgeSlice tab within ten minutes. Only paste it into the server where you started. Use HTTPS or a trusted VPN.
- **Same computer** — Open ForgeSlice at `http://127.0.0.1` with its published port and sign in there. The browser can return automatically.
- **Registered site** — For an OpenAI-approved public client with ChatGPT plan access, register your exact HTTPS origin followed by `/auth/callback`. Set `FORGESLICE_PUBLIC_URL` to that origin and `CHATGPT_PLAN_CLIENT_ID` to the public ID. Recreate the web container. Leave both blank for personal dynamic registration. Keep callback query strings out of proxy logs.

Pick a vision model available to that account. Eligibility, supported models and limits depend on the selected account and workspace. If the AI service rejects the model or reports a usage limit, check **Live**, resolve the problem and test and save the monitor again. ForgeSlice never switches providers automatically. **Disconnect** stops checks that use that account and removes saved tokens. If revocation can’t be confirmed, review access in ChatGPT settings.

The integration uses [Sign in with ChatGPT for self-hosted apps](https://developers.openai.com/siwc/token-sharing-open-source) and the [Responses API](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) with storage disabled. It does not import conversations or ask for your ChatGPT password.

## Local model

Use a server reachable **from the ForgeSlice container**. Enter a trusted private HTTP address with a port. A single Docker service name also works on a shared network. Loopback inside a container points to that container. Local HTTP traffic is unencrypted. Keep it on a private network. Enter the optional local API key if the server requires one.

| Server | Example address | Model selection |
| --- | --- | --- |
| Ollama | `http://ollama:11434` | Use **Find models** or enter an installed model tag. ForgeSlice checks for vision capability before sending the JPEG. |
| LM Studio or another OpenAI-compatible server | `http://192.168.1.20:1234` | Load a vision model with image input enabled. Enter its exact model ID or use **Find models**. The server must support image data URLs on `/v1/chat/completions`. |

Some model lists include text-only models. Use **Test photo** to check compatibility. A response must contain one allowed finding and an integer confidence from 0 to 100. The app rejects incomplete responses, arbitrary actions and extra fields. Use a server that processes requests on your hardware. ForgeSlice rejects known Ollama cloud tags and remote models, but a proxy can still forward images elsewhere. [Ollama vision guide](https://docs.ollama.com/capabilities/vision)

## Built-in

Choose **Built-in** to watch for tangled filament using the CPU on the ForgeSlice server. The Docker image includes the detector. No account, GPU, API key or separate model server is required. ForgeSlice processes the photo in memory and never sends it to an AI service in this mode.

Use **Test photo** to check a normal print. The spaghetti score ranges from 0 to 100. A higher score means a stronger visual match to spaghetti. Scores of 16–84 are inconclusive. A score of 85 or more reports possible spaghetti, but only scores reaching your chosen minimum count toward a warning or pause. A score of 99 does not imply 99% accuracy. Small tangles, unusual camera angles, poor lighting and low contrast can fool the detector. Check [test results and training details](detector.md) before enabling automatic pause.

## What prompts a warning

ChatGPT and local vision models check for substantial spaghetti, a detached part, severe layer shifts or warping, collapsed prints or supports, and nozzle buildup. The built-in detector checks for spaghetti only. Small defects and hidden faults such as a clog may be invisible. Model confidence is an estimate. Bad lighting, unusual geometry and camera movement can cause misses or false alarms. Keep supervising the printer.

Automatic checks run only while the printer reports printing. Inconclusive, inconsistent, low-confidence, repeated or failed checks interrupt confirmation. The model cannot send commands. **Pause and warn** allows one pause attempt per observed job. Immediately before the command, ForgeSlice verifies the saved settings and the active print, including the filename and reported progress. A locked printer or missing filename gets a manual warning. If the pause cannot be confirmed, check the printer immediately. No automatic retry, resume, cancel or emergency stop is sent. A new job, monitor edit, printer edit or restart resets the in-memory tracking. Network checks cannot rule out a job change at the exact moment a command arrives.

**Live** shows the last camera result. A warning across the app opens the affected printer. No snapshots are saved to disk by ForgeSlice. The ChatGPT and local model paths re-encode the JPEG without embedded metadata. Keep the data volume and backups private. They contain the workshop database and the local encryption key for AI credentials and the saved Discord webhook.

## Discord notifications

Open **Settings → Failure alerts**. Paste a private Discord text channel’s webhook, tap **Send test** and check the channel, then tap **Save**. This channel receives failure warnings and monitoring interruptions. Alerts contain the printer label and a brief status. They exclude images, filenames, model output, addresses and credentials. Avoid private information in printer labels. ForgeSlice does not resend uncertain deliveries.

### Server-managed notifications


A server-managed webhook takes precedence over the in-app channel and adds all observed print events.

1. Create an incoming webhook for a private channel you control. Use a regular text channel. Copy its HTTPS webhook URL from Discord.
2. Set `DISCORD_WEBHOOK_URL` in `.env` to the complete URL from `discord.com`. Leave it blank to disable sending.
3. Run `docker compose up -d forgeslice`. Check the channel after your next observed print transition.

When enabled, the watcher sends the configured printer name and a short event label to Discord. It suppresses mentions and link previews. It sends no G-code, camera images, filenames, IP fields or printer keys. Avoid including private details in printer names.

The watcher polls about every ten seconds and reports observed starts, pauses, completions, cancellations, errors and shutdowns. It can also report a possible print failure if the local detector is enabled. The first observation after startup or a printer edit establishes a baseline. The watcher waits for a transition before sending anything. Very short events between polls can be missed. Unconfirmed sends display a delivery warning. ForgeSlice does not automatically repeat uncertain requests or replay past events after a restart.

## Optional Obico camera analysis

The original detector uses the standalone [Obico ML API](https://github.com/TheSpaghettiDetective/obico-server/tree/release/ml_api). Existing installations keep warning-only behavior unless a different setting is saved per printer. The app displays a warning in Live when it sees a sustained signal. A camera can miss faults or give false alarms. Keep the same supervision and checks you would use without detection.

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

ForgeSlice sums the detector's confidence scores across possible failure regions. It smooths that total over a 12-sample span and requires at least seven consecutive readings above 0.8 over at least a minute. The score can exceed 1 and is not a probability. The warning clears below 0.38. When you explicitly enable automatic pause, repeated identical JPEGs interrupt the trend. A failed camera check interrupts the streak. Paused printers do not request new snapshots. Monitoring state is held in memory and resets on restart or a printer edit.

### Remove the server-managed integrations

If using the optional override, first stop and remove the detector container with `docker compose -f compose.yaml -f compose.obico.yaml rm -sf obico`. Then clear the four monitoring variables in `.env` and recreate ForgeSlice with `docker compose up -d forgeslice`.

## Verification

Run `python -m unittest tests.test_chatgpt tests.test_monitor tests.test_vision tests.test_detector` from the project root. Tests exercise local mock transports, one-time frame retrieval, invalid hosts, duplicate events, alert timing and shutdown without sending any external requests. The production Docker build also tests the packaged detector with networking disabled.

References include [Discord's webhook API](https://docs.discord.com/developers/resources/webhook) and [Obico's standalone detection API and scoring guidance](https://github.com/TheSpaghettiDetective/obico-server/tree/release/ml_api).
