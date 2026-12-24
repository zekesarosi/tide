# Presto integration

The tide engine's feed for the Pimoroni Presto tide display. The display app itself lives in a separate Presto apps repo (`apps/tide/`); this folder is the tide side of the contract.

- `tide-cli` writes the forecast as JSON when `TIDE_JSON=<path>` is set (station, location and time zone, the total/astronomical/observed series, events, hourly surge and flood thresholds).
- The backend publishes both files below for San Francisco every hour (`backend/jobs/forecast.py`); the board fetches them itself.
- `tidecal.py` makes the board's calendar: 90 days of highs and lows (format in its docstring).
- `snapshot.py` turns that into the compact snapshot the board reads (format in its docstring: heights in cm on a 10-minute grid, events, sun and moon).

```sh
TIDE_JSON=/tmp/forecast.json swift run --package-path TideKit tide-cli 8518750 MLLW 168
python3 integrations/presto/snapshot.py /tmp/forecast.json /tmp/presto.json
```

Change the snapshot format here and keep the Presto app's reader (`tidedata.py`) in step; bump `v` for breaking changes.
