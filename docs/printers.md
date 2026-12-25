# Connect and test a SimpleAF printer

Start with a printer that already works in Fluidd or Mainsail. ForgeSlice uses Moonraker for status, files and commands. It makes no changes to your printer firmware, macros, probe, bed mesh or Z offset. A stock printer using only the Creality network protocol needs a compatible Moonraker installation before this connection will work.

For a Bambu Lab printer, see [Connect a Bambu Lab printer](bambu.md).

## Try the workflow without hardware

The source tree includes a local Moonraker simulator. It holds one upload up to 128 MiB in memory, supplies a labeled synthetic camera image and tracks a simulated print. It never opens a connection to a printer or executes uploaded instructions.

From the repository root in the Python environment used for ForgeSlice, run the following commands. Pillow supplies the optional video.

```sh
python -m pip install -r requirements.txt Pillow
python -m tools.simulator --port 17125 --duration 120
```

1. Run ForgeSlice in a second terminal on the same host. If using Docker, see the network note below.
2. Add a printer named **SIMULATOR**. Choose **K1 Max** and set its address to `http://127.0.0.1:17125`. Leave API key and camera fields empty.
3. Open **Live**. Confirm the **SIMULATED FEED** label and ticking clock. This picture uses an included sample model for every job.
4. Slice a sample. Choose **Upload only**. The simulator stays in standby.
5. Select the simulator again before confirming **Print**. Watch the live progress and change the light or speed. Check pause, resume and cancel. Emergency stop puts the simulator into shutdown until restarted.

Restart with `--queue` to test a blocked start while another job is waiting. Use `--corrupt` to simulate a changed remote file or `--no-camera` to run without video or Pillow. Stop with Ctrl+C. Restarting clears the simulated printer.

**Docker network note.** Loopback inside a container refers to that container. When using a separate simulator container, attach it to a private Docker network shared with ForgeSlice, bind the simulator inside that container using `--host 0.0.0.0` and use its service name, for example `http://simulator:17125`. Keep its port unpublished. The simulator is unauthenticated and intended for local testing only.

## Add a real printer

1. Reserve an address for the printer in your router. From a trusted device, check the printer name and Klipper state in Fluidd or Mainsail.
2. In ForgeSlice select **Add printer**, enter a distinctive name and match the machine to the actual printer. Confirm the machine's bed dimensions, nozzle and macros before sending anything.
3. Use the Moonraker base URL reachable from the ForgeSlice container. A typical K1 Max address is `http://192.168.1.50:7125`. Substitute your own printer address. Omit paths such as `/printer/info`. Supply the Moonraker API key in its separate field if required.
4. Leave the camera fields empty for discovery. Check the live feed against the actual printer and confirm temperature readings.
5. Slice a small sample with a known filament profile. Inspect the first layer, filament settings, build area and estimated usage. Use **Upload only** first. In Fluidd or Mainsail, inspect the transferred file and compare its start and end macros with a known working job.
6. With the correct material loaded, the plate empty and an operator at the printer, select the intended destination and confirm **Print**. Stay with the printer through homing, probing, purging and the first layer. Check the actual motion and adhesion.

The built-in profiles call `START_PRINT EXTRUDER_TEMP=… BED_TEMP=…` and `END_PRINT`. The printer's installed macros decide probe and startup behavior. Confirm the expected syntax on any customized setup. ForgeSlice relies on the operator's machine selection and physical checks. It cannot identify an installed nozzle, prove a plate is empty or confirm that a particular probe calibration is valid.

To add printer-specific commands, open **Settings → Printers → Start & end G-code**. See [editing and reviewing SimpleAF templates](orca.md#edit-start-and-end-g-code). Saving changes never runs the commands or edits firmware macros.

## Printer console

Open **Live** and look under the camera. The console follows the selected printer, even if no camera is configured. Tap **Console** to collapse it or the expand icon to search and filter by commands, replies or alerts. Tap the console pause icon or scroll up to hold the view. **Follow** requests the newest entries. Holding the console never pauses the printer.

The **Console** button inside **Start & end G-code** shows the saved printer’s recent messages alongside your edits. Your unsaved text stays in the editor. Neither view sends commands.

- ForgeSlice reads up to 100 recent entries from [Moonraker’s G-code store](https://moonraker.readthedocs.io/en/latest/external_api/server/#request-cached-gcode-responses) every few seconds while the console is visible and following. Times use your phone’s local time. Commands are blue. Common errors and warnings are highlighted. Long messages are shortened to 1,024 characters.
- The console shows the messages Moonraker has cached. A print from a file can be quiet for long stretches. Check progress, layer and temperatures on **Live**. If the printer reports a [Klipper display message](https://www.klipper3d.org/Status_Reference.html#display_status), it appears above the console.
- A console outage leaves the camera and printer controls independent. Check the Moonraker address and permissions if it stays offline. Reload the app after changing a printer connection on another device.
- The console has no permanent log in ForgeSlice. Signed-in users can see printer messages. Keep sensitive values out of macros and check messages before sharing a screenshot.

## Camera configuration

A typical SimpleAF installation advertises relative webcam paths through Moonraker. With a direct Moonraker address on port 7125, ForgeSlice resolves those paths against the printer's web server on the standard HTTP or HTTPS port. Other ports are preserved. Discovery selects the first compatible enabled camera on the printer host. Manually configure a different host, alternate port or custom path when needed.

| Field | Example for a SimpleAF Fluidd installation |
| --- | --- |
| Moonraker | `http://192.168.1.50:7125` |
| MJPEG stream | `http://192.168.1.50:4408/webcam/?action=stream` |
| JPEG snapshot | `http://192.168.1.50:4408/webcam/?action=snapshot` |

Manual settings take precedence over discovery. If both URLs are set and the stream fails, the relay tries one snapshot per second. A snapshot URL alone also provides a slow live view. A stream alone can supply individual frames. Test the final URLs from the ForgeSlice network. RTSP, HLS and WebRTC cameras require a separate MJPEG or JPEG gateway.

ForgeSlice relays video through the authenticated app. Camera requests never receive the Moonraker key, and redirects are rejected. Leave secrets out of URLs. The connection form is for trusted administrators. Use a private network, authenticated HTTPS reverse proxy or VPN, and keep Moonraker and camera ports private. If a proxy delays video, disable response buffering on the camera route and allow long-lived requests.

## Sending and monitoring

- **Upload only** sends a uniquely named file to Moonraker's `gcodes` root with SHA-256 verification and the print flag off. It does not request a queue entry. ForgeSlice checks the returned path, size and print flags.
- **Print** sends a fresh copy after confirmation. Before issuing the start command it downloads the file back, compares its SHA-256 digest and checks current printer readiness and queue status. A changed file, active job, paused print, device fault, missing queue response or pending queue entry blocks the start. Starting another job from a different interface during transfer can still race a network check.
- A missing confirmation or lost connection leaves the outcome uncertain. Check the live printer and Fluidd before retrying. If a file fails verification, inspect Moonraker preprocessors for changes to the uploaded G-code.
- Progress uses Klipper's virtual SD card file position. Remaining time is an estimate from the printing duration and file progress. A lengthy startup or a change of layer complexity can move that estimate. Layer counts depend on `SET_PRINT_STATS_INFO` in the file.
- Light control uses SimpleAF's `output_pin light_pin` when present. Speed override applies Klipper's `M220` while printing or paused. Emergency stop calls Moonraker's shutdown endpoint directly. Network controls cannot replace an operator at the machine.

## Print results

ForgeSlice reads results from [Moonraker's print history](https://moonraker.readthedocs.io/en/latest/external_api/history/). SimpleAF turns this on in its [Moonraker configuration](https://github.com/pellcorp/creality/blob/main/k1/moonraker.conf). The check only reads. It runs about every ten seconds while a result is expected and once a minute otherwise, for printers that have received a job.

- Open a job in **Jobs** to see each print, newest first. **Print time** leaves out heating and pauses. The next line includes them. Weight is the printer's measured filament length converted with the ratio from the slice.
- **Finished** means the printer reached the end of the file. **Cancelled** means someone stopped it. **Failed** covers errors, shutdowns and lost connections. None of these judge the quality of the part.
- Tap the gauge at the top of **Jobs** for totals by material, including how actual times compare with estimates. The percentage is finished prints out of all that ended.
- **Print again** on a job or on Live opens the same confirmation as a first print. It sends a fresh, verified copy and never starts on its own.
- Older jobs are filled in after an update if the printer still has them among its latest 500 history entries. A file started again from Fluidd is added to its job. Up to 20 prints are kept for each transfer.
- With Spoolman, **Record usage** starts from the measured weight once the print has ended. You still choose when to record it.

Deleting a job removes its results. Prints sent to Bambu printers from Orca desktop aren't included.

## References

- [SimpleAF K1 Moonraker configuration](https://github.com/pellcorp/creality/blob/main/k1/moonraker.conf), [webcam configuration](https://github.com/pellcorp/creality/blob/main/k1/webcam.conf) and [Fluidd proxy](https://github.com/pellcorp/creality/blob/main/k1/nginx/fluidd)
- [Moonraker printer API](https://moonraker.readthedocs.io/en/latest/external_api/printer/), [file transfer](https://moonraker.readthedocs.io/en/latest/external_api/file_manager/), [job queue](https://moonraker.readthedocs.io/en/latest/external_api/job_queue/) and [camera API](https://moonraker.readthedocs.io/en/latest/external_api/webcams/)
- [Klipper status fields](https://www.klipper3d.org/Status_Reference.html)
