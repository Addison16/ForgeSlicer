# Optional filament inventory

Use [Spoolman](https://github.com/Donkie/Spoolman) to check material, estimated remaining weight and pricing while planning a job. ForgeSlice does not need a Spoolman installation to slice or print.

## Connect

Set `SPOOLMAN_URL` in the **ForgeSlice** container environment and recreate the container. Leave it blank to disable inventory. Use a trusted base URL reachable from that container, for example `http://spoolman:7912` when both services share a Docker network. A path prefix and a trailing `/api/v1` are accepted. Use the final address without redirects, credentials, fragments or query parameters.

Keep the service private. If another machine hosts Spoolman, use its private DNS name or a private address reachable from ForgeSlice. Inside the container `localhost` means the ForgeSlice container itself. A reverse proxy that requires interactive login will prevent the server from reading inventory. The catalog proxy setting never applies to Spoolman.

## Check a spool

- Pick the spool that is physically loaded. Verify its material, temperatures and slicing profile. The inventory uses the first color for a multicolor spool.
- The remaining mass is the estimated net filament in grams. Unknown weight does not imply an empty spool. Leave room for purge lines and any filament changes when comparing a slice estimate to remaining stock.
- A spool-specific price takes precedence. For example, a 500 g spool purchased for $13.75 costs $27.50 per kilogram, even after some material has been used. If the spool has no price, the adapter uses the filament's catalog price and nominal fill. The cost calculation assumes the same currency in both applications. There is no currency conversion.

## Record usage once

Listing spools, preparing a model and slicing never debit inventory. The usage operation is an explicit manual entry in grams. If your printer already sends consumption to Spoolman via [Moonraker or another tracker](https://github.com/Donkie/Spoolman/wiki/Automatic-Filament-Usage-Tracking), skip manual recording to avoid charging a job twice.

Each confirmed entry makes one `PUT /api/v1/spool/{id}/use` request with `use_weight`. Spoolman adds that many grams to usage. A network failure may occur **after** the service has committed the entry. Check Spoolman's used weight before submitting an unclear result again. ForgeSlice does not retry the request automatically.

The adapter uses [Spoolman's v1 spool endpoints](https://github.com/Donkie/Spoolman/blob/master/spoolman/api/v1/spool.py) and [response fields](https://github.com/Donkie/Spoolman/blob/master/spoolman/api/v1/models.py). Its offline protocol tests run with `python3 -m unittest discover -s tests -p test_spools.py -v` and never update a live service.
