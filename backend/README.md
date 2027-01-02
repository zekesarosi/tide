# Shared backend

Builds the tide data that the tide app and the Presto displays can't work out for themselves, and publishes it as plain files.
There is no API server: clients read files, so they keep working when a job fails, just with an older file.

One scheduler entry runs `run.py tick` every 15 minutes. It compares what is published with what should be, and runs what
is due, so a missed tick is made up at the next one. That is the main difference from GitHub's scheduler, which dropped runs.

| File | For | Made |
|---|---|---|
| `v1/tide/surge-feed.json` | tide app, `TIDE_SURGE_FEED_URL` ([format](../docs/SURGE_FEED.md)) | every 3 h |
| `v1/tide/sfbay.residual.deflate` | tide app, `TIDE_BAY_LIVE_URL` ([format](../docs/SFBAY.md)) | each NOAA SFBOFS run, 4 a day |
| `v1/tide/forecast-9414290.json` | anything that shows the San Francisco tide: total level, highs and lows, flood odds, 90 days (`jobs/forecast.py`) | hourly |
| `v1/tide/presto-9414290.json`, `presto-calendar-9414290.json` | the Presto's tide app: the same forecast, compact ([formats](../integrations/presto/README.md)) | hourly |
| `v1/tide/drivers-9414290.json` | tide app: what pushes San Francisco's water above or below the tide table, by cause, 90 days back to 7 ahead (`jobs/drivers.py`) | every 3 h |
| `v1/ocean/pacific-ssh.deflate` | tide app's map: Pacific sea surface height from satellites, every 5th day of the last 90 and the latest (`jobs/pacific.py`) | daily, when NOAA has it |
| `v1/tide/scores.json` | how the issued forecasts compared with the gauge, last 60 days (`jobs/scores.py`) | every 6 h |
| `v1/status.json` | when each was made, and `late` if it is overdue | after each run |
| *(private bucket)* `compare/...` | another service's forecast as issued, to compare with ours; off unless set up (`jobs/compare.py`, `deploy.sh`) | every 3 h |
| `archive/...` | every surge forecast issued, the first week of every third water level forecast, and a score sheet a day | |

The Presto's weather feeds (`v1/weather/`) were made here until December 2026. The Presto repo's own backend makes them now;
boards read them there from Firmware 6 on.

Formats are described at the top of each job. A change that breaks a reader goes under `v2/`, with `v1/` kept going.

## Deploy to Google Cloud
First time, in [Cloud Shell](https://shell.cloud.google.com) (in the browser, already signed in):
```sh
git clone https://github.com/zekesarosi/tide && cd tide && backend/setup.sh     # makes the project, then deploys
```
Then, once, `backend/connect-github.sh`: from then on `.github/workflows/backend.yml` tests every change to the backend and
deploys it on push to `main` or a `claude/` branch (the last push wins). GitHub holds no Google key; the script's header
says exactly what Google accepts. `backend/deploy.sh PROJECT_ID` is still how to change the schedule, storage or accounts.
Everything published is public and needs no key to read. Nothing secret is stored; the image holds tracked files only.
To stop it: `gcloud scheduler jobs pause tide-backend-tick --location us-west1 --project PROJECT_ID`.

It isn't tied to Google: on any Linux machine with Docker, a cron line does the same, with a web server on the folder:
`*/15 * * * * flock -n /tmp/tide-backend docker run --rm -v /srv/feeds:/data tide-backend`

## Moving the tide app over
Leave both GitHub workflows running. Point the two URLs in `Config/Secrets.xcconfig` here, and compare for a week or two.
Installed builds keep reading the GitHub releases, so those must stay alive until no one uses an older build.

## Good to know
- **Which model:** half ridge, half a small transformer (run in numpy), each corrected by its recent misses
  ([docs/SURGE_FEED.md](../docs/SURGE_FEED.md)). On the archived AIFS forecasts of 2025-26 it is 8% better than the ridge
  alone, which was served until December 2026.
- **`method` in the forecast file** describes the engine's own model, used after day 7 or when `surge_from` is `device`;
  `persistenceOnly` means it had no weather, usually because Open-Meteo refused.
- **Open-Meteo** (surge, forecast and drivers) limits its free tier by address, and cloud addresses are shared. When our run fails, the
  GitHub copy is published if it is newer. For a dependable, or commercial, feed, get a key and store it in Secret Manager
  as `OPEN_METEO_API_KEY` before deploying.
- **Drivers** is a fit, not a measurement: `research/tide-models/feed/drivers_sf.json`, made by `scripts/export_drivers.py`
  there. It covers most of the change from day to day; "other" is what it can't place. One missing southern gauge is
  estimated from the other two (which moves about 2 cm between "ocean" and "other" when it is Port San Luis), and the file's `notes` say so.
- **When something breaks:** the job's execution fails and the cause is in its log. No alert is set up yet.

## Add a job, test
Add `jobs/NAME.py` with a `build(store, now)` returning `({path: bytes}, data time)`, and list it in `jobs/__init__.py`.
Raise on anything doubtful: the last good file then stays.
```sh
pip install -r backend/requirements.txt
python3 -m unittest discover backend/test
python3 backend/run.py run bay --store out/     # one job, live, into a folder
```
