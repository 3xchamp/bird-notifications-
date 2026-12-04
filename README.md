# bird-notifications

Bird detection faces on a [BUSY Bar](https://busy.bar) desk display, driven by a local
BirdNET-Go instance.

A feeder script polls BirdNET-Go's detections API. When a new bird is detected, it
draws a face on the Bar: the species' 16×16 pixel sprite on the left, the species
name (wrapped, centered), and the detection confidence — color-coded red (<50%),
orange (50–79%), or green (≥80%). Each face holds for 15 seconds, then the Bar
returns to its clock.

## The sprites

The full sprite set is **1,179 species** — every ABA-area bird plus local
non-bird detections (fox, etc.) and an `unknown` fallback — drawn in a single
hand-finished 16×16 style ("Style B"). Total size: ~315 KB.

The set was rebuilt species-by-species in December 2026 after an earlier
bulk-generated pass was rejected on quality: each batch was drawn by an
anchored-repaint method against the hand-made originals and approved by eye
before going live. The 247 original sprites were never modified.

*(The sprite PNGs live in `sprites/` — they were added via the GitHub web
uploader; the API route used for the code is text-only and can't carry PNGs.)*

## Layout

- `feeder.py` — the feeder. Polls BirdNET-Go every ~20 s (60 s throttle per
  species, with a bypass for notable species), renders faces at priority 100,
  and clears back to the Bar's clock between faces.
- `sprites/` — the 1,179 16×16 PNGs, named by snake_case species slug.

## Running it

```sh
python3 -m venv venv && source venv/bin/activate
pip install busylib pillow requests
nohup python3 feeder.py > feeder.out 2>&1 &
```

Configuration is at the top of `feeder.py`:

- `BAR_ADDR` — the BUSY Bar's LAN address.
- `BIRDNET_URL` — the BirdNET-Go detections endpoint
  (`http://<host>:8080/api/v2/detections?limit=5`).
- The Bar's API password is read from `~/busy-bar/api_password.txt`
  (never commit it — it's in `.gitignore`).

In production this runs on a small always-on machine on the same LAN as the
Bar and the BirdNET-Go host.
