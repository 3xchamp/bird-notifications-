#!/usr/bin/env python3
"""BUSY Bar house feeder v1 (DGX Spark).

Faces:
- Bird face: new BirdNET-Go detection -> species + confidence, 15s.
  Poll every ~20s; at most one bird face per 60s unless the species is
  notable (eagle, osprey, heron, owl, falcon, kingfisher).
- Weather face (~15s) and tide face (~15s) in rotation every ~5 min.
- Between faces the draw is cleared so the Bar's built-in clock shows.

Layout (screenshot-verified): elements carrying a `timeout` render in the
device's compact auto-fit font (~4px/char, 19 chars fit the 72px width).
Weather/tide faces: two lines, font='tiny', x=0, y=0 and y=8.
Bird face: STATIC (no scroll). The species sprite (16x16) is pinned at the
LEFT (x=0, y=0); the name + confidence wrap across up to two centred lines
in the window to its right (centre x=45). Text elements use align='center'
with NO width: with a width set the firmware left-aligns at x-width/2,
without one it truly centres on x. Advance model for wrapping, measured
on-device: 4px/char, W/M 6px, space and '-' 3px. Non-bird detections (no
sprite) centre across the full width (centre x=36).
Draws use priority=100 (the device otherwise rejects with 409) and every
element carries a timeout so no face can squat on the clock; the feeder
also actively clears at the end of each face.
"""
import json
import os
import re
import time
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from busylib import BusyBar, types

ET = ZoneInfo('America/New_York')
BAR_ADDR = 'YOUR_BUSY_BAR_IP'  # LAN address of the BUSY Bar
APP = 'house-feeder'
TOKEN = open(os.path.expanduser('~/busy-bar/api_password.txt')).read().strip()
LOG_PATH = os.path.expanduser('~/busy-bar/feeder.log')

BIRDNET_URL = 'http://YOUR_BIRDNET_HOST:8080/api/v2/detections?limit=5'  # BirdNET-Go detections API
WEATHER_URL = 'http://127.0.0.1:8787/weather.json'
NOAA = 'https://api.tidesandcurrents.noaa.gov/api/prod/datagetter'

POLL_S = 20
BIRD_FACE_S = 15
BIRD_THROTTLE_S = 60
ROTATION_EVERY_S = 300
ROTATION_FACE_S = 15

NOTABLE = ('eagle', 'osprey', 'heron', 'owl', 'falcon', 'kingfisher')
FIT = 19  # chars that fit the 72px width in the compact font

TEXT_X_SPRITE = 45    # centre of the text window right of the sprite (x 18..71)
TEXT_X_FULL = 36      # centre of the full panel for text-only faces
CHAR_ADV = {'W': 6, 'M': 6, ' ': 3, '-': 3}   # measured advances, default 4px
LINE_BUDGET_SPRITE = 56   # max advance-sum per line beside the sprite
LINE_BUDGET_FULL = 72     # max advance-sum per line at full width

SPRITES_DIR = os.path.expanduser('~/busy-bar/sprites')

SOURCE_SHORT = {
    'Driveway Parking': 'DRIVEWAY',
    'Osprey Box': 'OSPREY',
    'Front Yard': 'FRONT YD',
    'Back Yard': 'BACKYARD',
}


def log(msg):
    line = f"{datetime.now(ET):%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    try:
        with open(LOG_PATH, 'a') as fh:
            fh.write(line + '\n')
    except OSError:
        pass


def fetch_json(url, timeout=8):
    req = urllib.request.Request(url, headers={'User-Agent': 'busybar-feeder/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def fmt_time_12h(hhmmss):
    try:
        h, m, _ = hhmmss.split(':')
        h = int(h)
        suffix = 'A' if h < 12 else 'P'
        return f"{h % 12 or 12}:{m}{suffix}"
    except Exception:
        return hhmmss[:5]


class Bar:
    def __init__(self):
        self.bb = None
        self._uploaded = set()

    def connect(self):
        self.close()
        self.bb = BusyBar(BAR_ADDR, token=TOKEN)
        return self.bb

    def close(self):
        if self.bb is not None:
            try:
                self.bb.close()
            except Exception:
                pass
            self.bb = None

    def show(self, line1, line2, seconds, kind):
        """Draw a two-line face (or one line if line2 empty), hold, clear."""
        elements = [
            types.TextElement(id='l1', text=line1, font='tiny', x=0, y=0,
                              timeout=seconds + 10),
        ]
        if line2:
            elements.append(
                types.TextElement(id='l2', text=line2, font='tiny', x=0, y=8,
                                  timeout=seconds + 10))
        for attempt in (1, 2):
            try:
                if self.bb is None:
                    self.connect()
                try:
                    self.bb.display_clear()
                except Exception:
                    pass
                time.sleep(0.3)
                self.bb.display_draw(types.DisplayElements(
                    application_name=APP, elements=elements, priority=100))
                break
            except Exception as e:
                log(f'WARN draw failed (attempt {attempt}): {e}')
                self.close()
                time.sleep(1)
        else:
            log(f'ERROR could not draw {kind} face')
            return
        log(f'FACE {kind}: "{line1}" / "{line2}" for {seconds}s')
        time.sleep(seconds)
        try:
            if self.bb is not None:
                self.bb.display_clear()
        except Exception as e:
            log(f'WARN clear failed: {e}')
            self.close()


    def _draw(self, elements, sprite=None, clear_first=True):
        """One display_draw with the feeder's retry discipline.

        Returns True on success. Handles the lazy sprite upload; a
        failed upload drops the image element and draws text-only.
        """
        text_only = [e for e in elements
                     if getattr(e, 'type', None) != 'image']
        for attempt in (1, 2):
            try:
                if self.bb is None:
                    self.connect()
                if clear_first:
                    try:
                        self.bb.display_clear()
                    except Exception:
                        pass
                    time.sleep(0.3)
                use = elements
                if sprite and sprite not in self._uploaded:
                    try:
                        with open(os.path.join(SPRITES_DIR, sprite),
                                  'rb') as fh:
                            self.bb.assets_upload(APP, sprite, fh.read())
                        self._uploaded.add(sprite)
                    except Exception as e:
                        log(f'WARN sprite upload failed ({sprite}): {e}')
                        use = text_only
                self.bb.display_draw(types.DisplayElements(
                    application_name=APP, elements=use, priority=100))
                return True
            except Exception as e:
                log(f'WARN draw failed (attempt {attempt}): {e}')
                self.close()
                time.sleep(1)
        return False

    def show_bird(self, lines, seconds, kind, sprite=None, conf=None):
        """Draw the static bird face: sprite LEFT, name centred right of it.

        `lines` is 1-2 pre-wrapped lines (species + confidence). When the
        confidence ends the last line it is drawn as its OWN element in a
        band colour (red <50%, orange 50-79%, green 80%+); name and %
        are positioned from the measured advance widths so the pair
        stays centred as a unit. Text uses align='center' with no width
        (see module docstring). The sprite rides in the same draw call.

        The face is RE-ASSERTED every ~5s for its whole window: the Bar's
        own UI (app menu / idle cycle) can preempt a draw at any moment,
        and a draw-and-sleep face that gets preempted stays dark for its
        remaining seconds (measured on-device 2026-12-02: faces seen for
        only 3-15s of a 30s window). Elements carry a timeout and the
        feeder clears at the end, so the face can never squat either.
        """
        cx = TEXT_X_SPRITE if sprite else TEXT_X_FULL
        ys = [8] if len(lines) == 1 else [4, 12]
        pct = (f'{int(round(conf * 100))}%' if conf is not None else None)

        def build(timeout):
            els = []
            for i, (t, y) in enumerate(zip(lines, ys)):
                if pct and i == len(lines) - 1 and t.endswith(pct):
                    name = t[:-len(pct)].rstrip()
                    if name:
                        gap = 3
                        els.append(types.TextElement(
                            id=f'l{i + 1}', text=name, font='tiny',
                            x=int(round(cx - (_adv(pct) + gap) / 2)), y=y,
                            align='center', timeout=timeout))
                        els.append(types.TextElement(
                            id=f'l{i + 1}p', text=pct, font='tiny',
                            x=int(round(cx + (_adv(name) + gap) / 2)), y=y,
                            align='center', timeout=timeout,
                            color=conf_color(conf)))
                    else:
                        els.append(types.TextElement(
                            id=f'l{i + 1}', text=t, font='tiny', x=cx, y=y,
                            align='center', timeout=timeout,
                            color=conf_color(conf)))
                else:
                    els.append(types.TextElement(
                        id=f'l{i + 1}', text=t, font='tiny', x=cx, y=y,
                        align='center', timeout=timeout))
            if sprite:
                els.insert(0, types.ImageElement(
                    id='spr', path=sprite, x=0, y=0, timeout=timeout))
            return els

        if not self._draw(build(seconds + 10), sprite):
            log(f'ERROR could not draw {kind} face')
            return
        shown = lines[0] if len(lines) == 1 else f'{lines[0]}" / "{lines[1]}'
        log(f'FACE {kind}: "{shown}" for {seconds}s')
        deadline = time.time() + seconds
        while True:
            remaining = deadline - time.time()
            if remaining <= 0.05:
                break
            time.sleep(min(5.0, remaining))
            remaining = deadline - time.time()
            if remaining > 0.05:
                self._draw(build(int(remaining) + 10), sprite,
                           clear_first=False)
        try:
            if self.bb is not None:
                self.bb.display_clear()
        except Exception as e:
            log(f'WARN clear failed: {e}')
            self.close()


UNKNOWN_SPRITE = 'unknown.png'


def sprite_file(common_name):
    """Sprite PNG filename for a BirdNET common name.

    Slug rule verified against the whole species list: 210 of 224 names
    map to a file; the 14 misses are the non-bird detections (fox,
    squirrels, frogs, katydids...). Any name with no sprite of its own
    now falls back to the generic unknown-species sprite; None (the
    old text-only face) is returned only if that sprite file is
    missing too. An upload failure for whatever sprite was chosen is
    handled in Bar._draw, which drops the image and draws text-only.
    """
    s = common_name.lower().replace("'", "").replace("\u2019", "")
    s = re.sub(r'[^a-z0-9]+', '_', s).strip('_') + '.png'
    if os.path.exists(os.path.join(SPRITES_DIR, s)):
        return s
    if os.path.exists(os.path.join(SPRITES_DIR, UNKNOWN_SPRITE)):
        return UNKNOWN_SPRITE
    return None


def _adv(s):
    """Advance-width estimate (px) of a string in the compact font."""
    return sum(CHAR_ADV.get(c, 4) for c in s)


def _wrap_words(words, budget):
    """Word-boundary wrap into 1-2 lines within budget.

    Returns the list of lines, or None if any single word exceeds the
    budget or no split fits. For two lines, picks the most balanced
    split so the confidence never strands alone on line 2 when a
    better break exists.
    """
    if any(_adv(w) > budget for w in words):
        return None
    whole = ' '.join(words)
    if _adv(whole) <= budget:
        return [whole]
    best = None
    for k in range(1, len(words)):
        l1, l2 = ' '.join(words[:k]), ' '.join(words[k:])
        a1, a2 = _adv(l1), _adv(l2)
        if a1 <= budget and a2 <= budget:
            diff = abs(a1 - a2)
            if best is None or diff < best[0]:
                best = (diff, [l1, l2])
    return best[1] if best else None


def _hard_wrap(text, budget):
    """Char-level fill into <=2 lines, splitting words when necessary.

    Prefers a break at the last space that fits on line 1. Returns
    (lines, complete) where complete is False if text was truncated.
    """
    lines = []
    i, n = 0, len(text)
    while i < n and len(lines) < 2:
        acc, j, last_space = 0, i, -1
        while j < n:
            a = CHAR_ADV.get(text[j], 4)
            if acc + a > budget:
                break
            acc += a
            if text[j] == ' ':
                last_space = j
            j += 1
        if j >= n:
            lines.append(text[i:].strip())
            i = n
            break
        if last_space > i and len(lines) == 0:
            lines.append(text[i:last_space].strip())
            i = last_space + 1
        else:
            lines.append(text[i:j].strip())
            i = j
    return lines, i >= n


def conf_color(conf):
    """Band colour for a confidence value: red <50%, orange 50-79%,
    green 80%+. Bands are judged on the displayed (rounded) percent."""
    pct = int(round(conf * 100))
    if pct < 50:
        return '#FF0000'
    if pct < 80:
        return '#FF8000'
    return '#00CC00'


def bird_face_lines(det, has_sprite):
    """Wrap a detection into 1-2 centred lines: SPECIES + confidence.

    Order of attempts (per the house layout rules): one line if it fits;
    word-boundary wrap with confidence; word wrap of the species alone
    (confidence dropped before the species is ever truncated); hard
    char-level wrap, again dropping confidence before truncating.
    """
    species = det['commonName'].upper()
    conf = det.get('confidence')
    budget = LINE_BUDGET_SPRITE if has_sprite else LINE_BUDGET_FULL
    pct = f'{int(round(conf * 100))}%' if conf is not None else None
    words = species.split(' ') + ([pct] if pct else [])
    lines = _wrap_words(words, budget)
    if lines:
        return lines
    if pct:
        lines = _wrap_words(species.split(' '), budget)
        if lines:
            return lines
    text = species + (f' {pct}' if pct else '')
    lines, complete = _hard_wrap(text, budget)
    if not complete and pct:
        lines, complete = _hard_wrap(species, budget)
    return lines


def weather_lines():
    w = fetch_json(WEATHER_URL)['weather']
    line1 = f"{w['temperature_f']:.0f}F WIND {w['wind_direction']} {w['wind_mph']:.0f}MPH"
    line2 = f"HUM {w['humidity_pct']:.0f}% {w['pressure_inhg']:.2f}IN"
    return line1[:FIT], line2[:FIT]


_tide_cache = {'fetched': 0.0, 'preds': []}


def tide_lines():
    now = datetime.now(ET)
    if time.time() - _tide_cache['fetched'] > 3600:
        begin = (now - timedelta(days=0)).strftime('%Y%m%d')
        end = (now + timedelta(days=2)).strftime('%Y%m%d')
        url = (f'{NOAA}?station=8577330&product=predictions&datum=MLLW'
               f'&time_zone=lst_ldt&units=english&interval=hilo&format=json'
               f'&begin_date={begin}&end_date={end}&application=busybar-feeder')
        _tide_cache['preds'] = fetch_json(url)['predictions']
        _tide_cache['fetched'] = time.time()
    nxt = None
    for p in _tide_cache['preds']:
        t = datetime.strptime(p['t'], '%Y-%m-%d %H:%M').replace(tzinfo=ET)
        if t > now:
            nxt = (t, p)
            break
    lvl_url = (f'{NOAA}?station=8577330&product=water_level&datum=MLLW'
               f'&time_zone=lst_ldt&units=english&format=json&date=latest'
               f'&application=busybar-feeder')
    lvl = fetch_json(lvl_url)['data'][0]['v']
    if nxt is None:
        return 'TIDES SOLOMONS', f'NOW {float(lvl):.2f}FT'
    t, p = nxt
    kind = 'HIGH' if p['type'] == 'H' else 'LOW'
    tstr = t.strftime('%I:%M').lstrip('0') + ('A' if t.hour < 12 else 'P')
    line1 = f"{kind} {tstr} {float(p['v']):.2f}FT"
    ls = f"{float(lvl):.2f}"
    ls = ls[1:] if ls.startswith("0") else ls
    line2 = f"NOW {ls}FT SOLOMONS"
    return line1[:FIT], line2[:FIT]


def latest_detections():
    return fetch_json(BIRDNET_URL).get('data', [])


def main():
    bar = Bar()
    last_seen_id = 0
    last_bird_face = 0.0
    next_rotation = time.time() + ROTATION_EVERY_S
    try:
        dets = latest_detections()
        if dets:
            last_seen_id = max(d['id'] for d in dets)
            spr = sprite_file(dets[0]['commonName'])
            bar.show_bird(bird_face_lines(dets[0], spr is not None), 15,
                          'bird-startup', sprite=spr,
                          conf=dets[0].get('confidence'))
            last_bird_face = time.time()
    except Exception as e:
        log(f'WARN startup bird fetch failed: {e}')
    log(f'feeder running; last_seen_id={last_seen_id}')

    while True:
        try:
            dets = latest_detections()
            new = [d for d in dets if d['id'] > last_seen_id]
            if new:
                last_seen_id = max(d['id'] for d in dets)
                det = new[0]  # API returns newest first
                notable = any(k in det['commonName'].lower() for k in NOTABLE)
                if notable or time.time() - last_bird_face >= BIRD_THROTTLE_S:
                    spr = sprite_file(det['commonName'])
                    bar.show_bird(bird_face_lines(det, spr is not None),
                                  BIRD_FACE_S,
                                  'bird' + ('-notable' if notable else ''),
                                  sprite=spr,
                                  conf=det.get('confidence'))
                    last_bird_face = time.time()
                else:
                    log(f"skip (throttle): {det['commonName']} id={det['id']}")
        except Exception as e:
            log(f'WARN bird poll failed: {e}')


        time.sleep(POLL_S)


if __name__ == '__main__':
    main()
