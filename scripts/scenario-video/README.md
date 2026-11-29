# Scenario run video

`record.py` records [docs/scenario-run/scenario-run.mp4](../../docs/scenario-run/scenario-run.mp4) against the running
local stack. It does two things:

- Replays the agent conversations from `docs/scenario-run/traces.json`.
- Drives the web app and agent API live: a slot race, a same-slot burst, the escalated case and a check-in re-plan.

Run it on a freshly reset stack, because the live scenes change bookings:

```bash
./scripts/scenario-run.sh
docker build -t setuhaul/recorder scripts/scenario-video
docker run --rm --network warehousedockslotplanner_default -v "$PWD/scripts/scenario-video:/out" -v "$PWD:/repo:ro" setuhaul/recorder python /out/record.py
```

Recording writes `raw.webm` and `results.json`. `results.json` includes `cut`, the seconds of idle wait for the CHECKIN
re-plan. Drop them and encode the MP4 with ffmpeg, putting `cut[0]` and `cut[1]` in the `between` filter.
