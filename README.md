# Gamut Recorder

A [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) plugin that records play sessions on the Steam Deck (Steam games and non-Steam shortcuts) and serves them read-only to [Gamut](https://github.com/Adrian-dev-sys/gamut) on your PC over the home network.

## Install
1. On the PC: `powershell -ExecutionPolicy Bypass -File .\package.ps1` → `out\Gamut Recorder.zip`.
2. On the Deck: Decky settings → General → turn on Developer mode, then Developer → Install Plugin from ZIP, and pick the zip (copy it over first, e.g. to Downloads).
3. Open the plugin in the Quick Access menu: it shows the Deck's address and a pairing code. Enter both in Gamut → Settings → Stores → Steam Deck.

## What it records
- A heartbeat every 15 s from the Steam UI sends the running apps (`SteamUIStore.RunningApps`). An app that appears starts a session, one that disappears ends it.
- A gap of more than 2 minutes between beats (sleep, Steam closed, power-off) ends the session at the last beat, so sleep never counts. Sessions under a minute are dropped.
- For shortcuts it also stores the exe, launch options and start folder (`SteamClient.Apps.RegisterForAppDetails`), which carry the ROM path for emulated games.
- Not recorded: Desktop Mode, and anything while the Steam UI isn't running.
- Files (in Decky's runtime folder for the plugin): `state.json` (device id, pairing code, open sessions), `sessions.jsonl` (append-only), `apps.json` (shortcut details).

## API (read-only)
Port `47615`. Every request needs the header `X-Gamut-Code: <pairing code>` (dashes and case ignored); 20 wrong codes from one address lock it out for 10 minutes.

| Path | Returns |
|---|---|
| `GET /v1/info` | `{version, device, name, first_at, seq}`; `device` is a stable uuid, `first_at` when recording began (unix). |
| `GET /v1/sessions?after=<seq>` | `{sessions: [...]}`, up to 2000 with `seq` > `after`, oldest first. |
| `GET /v1/apps` | `{<appid>: {name, exe, launch, start_dir}}` for shortcuts. |
| `GET /v1/playtime` | `{sessions: [...]}` from the [PlayTime](https://github.com/0u73r-h34v3n/SDH-PlayTime) plugin's history before `first_at`; 503 when its database can't be read right now. |
| `GET /v1/art/<appid>/<cover\|hero\|logo\|wide>` | The shortcut's custom art from Steam's grid folder, or 404. |
| `GET /v1/shots` | `{shots: [{app_id, file, size, mtime}]}`: every image in Steam's `userdata/*/760/remote/<appid>/screenshots` (since version 2). |
| `GET /v1/shot/<appid>/<file>` | One of them, or 404. |

A session: `{seq, id, app_id, name, shortcut, exe, launch, start_dir, start, end}`. `start`/`end` are unix times (UTC), `id` a uuid, `shortcut` true for non-Steam apps (app id ≥ 2³¹). PlayTime sessions have `id` = `pt-<appid>-<start>` and no `seq`/`exe`.

PlayTime history is read from a copy of its database (with its WAL file), so the live one is never opened. Its manual corrections are skipped, and rows split at midnight or by sleep (≤ 5 min apart) are merged. Its times are the Deck's local time, converted with the Deck's current time zone.

Nothing is ever deleted on the Deck: Gamut keeps the last `seq` it imported.

## Develop
`npm install`, `npm run build`; Python tests: `python -m unittest discover -s tests`.
