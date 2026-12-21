"""Carol of the Bells for the Bambu Lab P2S, played by the printer's own motors.

The print head slides left and right, and its travel speed sets the pitch.
This script writes files and checks files. It never connects to a printer.

  python printer_music.py voices
  python printer_music.py preview --voice=melody --out=melody.wav
  python printer_music.py preview --all --out=preview
  python printer_music.py endgcode --voice=melody --out=melody-end.gcode
  python printer_music.py endgcode --profile=quartet --out=quartet-end.gcode
  python printer_music.py check my-print.gcode.3mf --voice=melody

P2S with the 0.4 mm nozzle only. Read the README before you print anything.
"""

import argparse
import csv
import io
import json
import os
import re
import sys
import wave
import zipfile
from dataclasses import dataclass
from pathlib import Path


PRINTER_MODEL = 'Bambu Lab P2S'
NOZZLE = '0.4'

# Every note stays inside this X range. The P2S bed is 256 mm square, and
# Bambu Studio lists 72 mm of clearance around the nozzle for the print head,
# so 72 mm in from each side keeps clear of the filament cutter, the purge
# area and the side walls. Y never moves during the music.
X_MIN, X_MAX = 72, 184
Y = 128
MAX_SPEED = 200  # mm/s, far below the 1000 mm/s the stock P2S profile allows
ACCEL = 5000  # mm/s^2, half of the stock P2S travel acceleration
# Speed in mm/s for each Hz of pitch. Worked out from a 2 mm belt pitch, a
# 20-tooth pulley and 200 full steps per turn (2 * 20 / 200). It is assumed,
# not measured. An error here shifts every voice by the same interval.
K = 0.2

LIMITS = 'M211 X1 Y1 Z1'  # keep the firmware's own travel limits on
HOME = 'G28 X T300'  # home X only, spelled as in Bambu's own P2S start G-code
COG_OFF = 'M982.2 S0'  # cog noise reduction damps the tone we want
COG_ON = 'M982.2 S1'
RATE = 16000  # preview samples per second


# (MIDI note, eighths), 0 is silence.
FIGURE = ((70, 2), (69, 1), (70, 1), (67, 2))
THIRD = ((74, 2), (72, 1), (74, 1), (70, 2))


def hold(note):
    return ((note, 6),)


def pulse(note):
    return tuple((note, count) for _, count in FIGURE)


# Mykola Leontovych, Shchedryk (1916), for mixed choir. Transcribed from the
# public-domain engraving on Wikimedia Commons, with bars 27 and 37 following
# the 1921 Kharkiv print. The README has links to both.
# One row per printed bar in the order soprano, alto, tenor, bass, at sounding
# pitch. Tied notes are struck again at the bar line.
PARTS = ('melody', 'harmony', 'tenor', 'bass')
REST = hold(0)
LOW_FIGURE = tuple((n-12, d) for n, d in FIGURE)
RUN = tuple((n, 1) for n in (62, 64, 66, 67, 69, 70))
ANSWER = ((72, 1), (74, 1), (72, 2), (70, 2))
ALTO_ANSWER = ((64, 2), (66, 2), (67, 2))
SHCHEDRYK = [
    *[(FIGURE, REST, REST, REST)] * 4,  # 1-4, repeat begins at 2
    *((FIGURE, hold(a), REST, REST) for a in (67, 65, 63, 62)),
    *((FIGURE, hold(a), hold(t), REST) for a, t in zip((67, 65, 63, 62), (63, 62, 60, 55))),
    # 13-16
    *((FIGURE, pulse(67), pulse(t), pulse(b)) for t, b in ((60, 51), (62, 55), (63, 60), (62, 55))),
    # 17-20, alto takes the figure
    (THIRD, FIGURE, hold(62), pulse(55)),
    (THIRD, FIGURE, hold(64), pulse(55)),
    (THIRD, FIGURE, ((65, 2), (63, 2), (62, 2)), pulse(55)),
    (THIRD, FIGURE, ((67, 1), (65, 1), (63, 2), (62, 2)), pulse(55)),
    # 21-24, bass
    (((79, 2), (79, 1), (79, 1), (77, 1), (75, 1)), pulse(67),
     ((62, 2), (63, 1), (63, 1), (62, 1), (60, 1)), LOW_FIGURE),
    (((74, 2), (74, 1), (74, 1), (72, 1), (70, 1)), pulse(67), pulse(62), LOW_FIGURE),
    (((72, 2), (72, 1), (72, 1), (74, 1), (72, 1)), pulse(67),
     ((63, 2), (63, 1), (63, 1), (65, 1), (63, 1)), LOW_FIGURE),
    (pulse(67), pulse(67), pulse(62), LOW_FIGURE),
    # 25-28, tenor under the rising scale
    (RUN, hold(62), LOW_FIGURE, hold(50)),
    (ANSWER, ALTO_ANSWER, LOW_FIGURE, hold(50)),
    (RUN, hold(62), LOW_FIGURE, hold(50)),
    (ANSWER, ALTO_ANSWER, LOW_FIGURE, ((50, 4), (51, 2))),
    # 29-32 and first ending, 33
    *((FIGURE, hold(a), hold(55), hold(b)) for a, b in ((62, 53), (60, 51), (65, 50), (63, 48))),
    (FIGURE, ((62, 4), (0, 2)), ((55, 4), (0, 2)), ((43, 4), (0, 2))),
    # 34-37, second ending and final solo
    *[(hold(67), hold(62), LOW_FIGURE, hold(43))] * 3,
    (((74, 2), (72, 1), (74, 1), (67, 1), (0, 1)),
     ((70, 2), (69, 1), (70, 1), (67, 1), (0, 1)), REST, REST),
]
# Printed bars 1-33, repeat 2-32, then the second ending 34-37.
PRINTED_BARS = (*range(1, 34), *range(2, 33), *range(34, 38))

# All voices share one clock so that separate recordings line up. Six eighths
# per bar. Four taps with quarter-note spacing between the first three, then
# the last tap starts one entire bar before the music.
BAR_MS = 1200
CUE_MS = 2 * BAR_MS
TOTAL_MS = CUE_MS + len(PRINTED_BARS) * BAR_MS


@dataclass(frozen=True)
class Voice:
    source: str
    octave: int = 0
    doubles_of: str = ''


CHOIR = {
    **{part: Voice(part) for part in PARTS},
    **{part + '-2': Voice(part, 0, part) for part in PARTS},
    'melody-low': Voice('melody', -1, 'melody'),
    'tenor-high': Voice('tenor', 1, 'tenor'),
    'bass-high': Voice('bass', 1, 'bass'),
    'bell-high': Voice('upper figure', 1),
    'bell-low': Voice('lower figure', -2),
    'divisi-top': Voice('alto chord'),
    'divisi-bottom': Voice('tenor chord', -1),
    'counter': Voice('answer'),
}

# New material, indexed by printed bar so it follows both endings.
# Answer on beats two and three, then descend against the rising scales.
COUNTER = {
    **{n: ((0, 2), (a, 2), (b, 2)) for n, (a, b) in enumerate(
        [(55, 58), (58, 62), (60, 63), (62, 55)], 5)},
    **{n: ((0, 2), (a, 2), (b, 2)) for n, (a, b) in enumerate(
        [(62, 67), (64, 67), (63, 62), (60, 58)], 17)},
    **{n: ((74, 2), (72, 2), (70, 2)) for n in (25, 27)},
    **{n: ((72, 2), (69, 2), (67, 2)) for n in (26, 28)},
}


def choir_bar(source, n):
    row = SHCHEDRYK[n-1]
    if source in PARTS:
        return row[PARTS.index(source)]
    if source == 'upper figure':
        return FIGURE if 13 <= n <= 16 or 21 <= n <= 24 or 29 <= n <= 32 else REST
    if source == 'lower figure':
        return FIGURE if 17 <= n <= 24 or 34 <= n <= 36 else REST
    if source == 'answer':
        return COUNTER.get(n, REST)
    # Split the inner chord into overlapping two-beat entries. The
    # source pitches are stationary here even when the staff pulses.
    if source in ('alto chord', 'tenor chord'):
        if not (9 <= n <= 16 or 29 <= n <= 32):
            return REST
        _, alto, tenor, _ = row
        if source == 'alto chord':
            return ((0, 2), (alto[0][0], 4))
        return ((tenor[0][0], 4), (0, 2))
    raise ValueError(f'unknown choir source {source}')


def choir_csv():
    out = io.StringIO()
    rows = csv.writer(out, lineterminator='\n')
    rows.writerow(('voice', 'source_line', 'octave', 'doubles_of', 'machine', 'bar_ms', 'total_ms'))
    for name, v in CHOIR.items():
        rows.writerow((name, v.source, v.octave, v.doubles_of, 'p2s', BAR_MS, TOTAL_MS))
    return out.getvalue()


@dataclass
class Plan:
    voice: str
    setup: list       # G-code that homes X and moves to the starting mark
    score: list       # G-code of the four taps and the music
    tones: list       # (onset s, sounding s, Hz, ramp s) for the preview
    seconds: float    # score only


def hz(note):
    return 440 * 2 ** ((note - 69) / 12)


# At speed v each ramp takes v/ACCEL, so a stop-to-stop stroke that fills a
# slot of t seconds with a 10 ms gap covers v * (t - 0.010 - v/ACCEL) mm.

def choral_steps(bars, beat, transpose):
    """Yield speed, distance, slot seconds, required direction (0 = either)."""
    for bar in bars:
        for note, count in bar:
            slot = count * beat
            speed = round(K * hz(note + transpose) * 60) / 60 if note else 0
            # A succession of long holds can run out of room even when
            # each fits alone. Allow a turn halfway through a long hold.
            strokes = 2 if count >= 4 and speed * (slot - 0.010 - speed/ACCEL) > (X_MAX-X_MIN)/2 else 1
            slot /= strokes
            for _ in range(strokes):
                yield speed, speed * (slot - 0.010 - speed/ACCEL), slot, 0


def choir_steps(spec):
    eighth = BAR_MS / 6 / 1000
    length = 60 * (0.080 - 60/ACCEL)  # each tap is 80 ms at 60 mm/s, ramps included
    for beats, sign in ((1, 1), (1, -1), (1, 1), (3, -1)):
        yield 60, length, beats * 2 * eighth, sign

    # Carry the sub-micron rounding error forward in seconds. Correct it
    # at the next sounding speed, leaving whole-ms rests and gates intact.
    error = 0
    line = [choir_bar(spec.source, n) for n in PRINTED_BARS]
    for speed, length, slot, sign in choral_steps(line, eighth, 12 * spec.octave):
        if speed:
            target = length - error * speed
            length = round(target * 1000) / 1000
            error = (length - target) / speed
        yield speed, length, slot, sign


def x_path(strokes, start):
    """Choose a direction for every stroke so the whole song stays in range.

    Backwards, keep the intervals of starting positions from which all the
    remaining strokes fit. Forwards, choose a feasible sign toward the middle.
    Works in whole micrometres and returns millimetres.
    """
    lo, hi = X_MIN * 1000, X_MAX * 1000
    intervals = [(lo, hi)]
    choices = []
    for distance, sign in reversed(strokes):
        offsets = [distance * sign] if sign else [distance, -distance]
        choices.append((offsets, intervals))
        starts = sorted((max(lo, a-d), min(hi, b-d)) for a, b in intervals for d in offsets)
        intervals = []
        for a, b in starts:
            if a > b:
                continue
            if intervals and a <= intervals[-1][1]:
                intervals[-1] = intervals[-1][0], max(b, intervals[-1][1])
            else:
                intervals.append((a, b))
    if not any(a <= start <= b for a, b in intervals):
        raise ValueError('the song does not fit in the safe X range')
    path = [start]
    for offsets, allowed in reversed(choices):
        targets = [path[-1] + d for d in offsets]
        path.append(min((x for x in targets if any(a <= x <= b for a, b in allowed)),
                        key=lambda x: abs(2*x - lo - hi)))
    return [x / 1000 for x in path]


def choir_plan(voice):
    if voice not in CHOIR:
        raise ValueError(f'unknown voice {voice}')
    moves = []
    for speed, length, slot, sign in choir_steps(CHOIR[voice]):
        if speed and not 0 < speed <= MAX_SPEED:
            raise ValueError(f'speed outside the music limit (0..{MAX_SPEED} mm/s)')
        moves.append((speed, round(length * 1000), slot, sign))
    # The four taps return to a common mark. Start a quarter of the way
    # across the range to leave room for a long first stroke on high voices.
    start = X_MIN*1000 + (X_MAX-X_MIN)*1000//4
    path = iter(x_path([(um, sign) for speed, um, _, sign in moves if speed], start))
    setup = [LIMITS, 'M17 R', COG_OFF, HOME, 'G90', 'M220 S100', f'M204 S{ACCEL}',
             f'G1 X{next(path):.3f} Y{Y:.3f} F3000', 'M400 P500']
    lines, tones = [], []
    clock = deadline = 0
    for speed, um, slot, _ in moves:
        deadline += slot
        if speed:
            ramp = speed / ACCEL
            moving = um / 1000 / speed + ramp
            if moving - 2*ramp < 0.60 * moving or moving <= 0:
                raise ValueError('too little constant speed for this note')
            lines.append(f'G1 X{next(path):.3f} F{round(speed*60)}')
            tones.append((clock, moving, speed/K, ramp))
            clock += moving
        # M400 waits for the head to stop so strokes cannot blend. Round
        # against absolute deadlines to avoid piling up rounding errors.
        gap = round(1000 * (deadline - clock))
        if gap < 1:
            raise ValueError('no room for the gap between notes')
        lines.append(f'M400 P{gap}')
        clock += gap / 1000
    # Turn cog noise reduction back on. If the song is stopped early, the
    # start G-code of the next stock print turns it on again.
    lines.append(COG_ON)
    if round(clock * 1000) != TOTAL_MS:
        raise ValueError(f'{voice} does not fill the timeline')
    p = Plan(voice, setup, lines, tones, TOTAL_MS / 1000)
    inspect_plan(p)
    return p


def inspect_plan(p):
    """Read the finished G-code back and allow only the exact commands we expect.

    Runs before anything is written. Returns all target positions and speeds.
    """
    if (p.setup[:-2] != [LIMITS, 'M17 R', COG_OFF, HOME, 'G90', 'M220 S100', f'M204 S{ACCEL}']
            or p.setup[-1] != 'M400 P500'):
        raise ValueError('unsafe motion setup')
    start = re.fullmatch(r'G1 X(\d+\.\d{3}) Y(\d+\.\d{3}) F3000', p.setup[-2])
    if not start or float(start[2]) != Y:
        raise ValueError('unsafe starting position')
    if not p.score or p.score[-1] != COG_ON:
        raise ValueError('cog noise reduction is not turned back on')
    points, speeds = [float(start[1])], []
    stopped = True
    for line in p.score[:-1]:
        if re.fullmatch(r'M400 P[1-9]\d*', line):
            stopped = True
            continue
        move = re.fullmatch(r'G1 X(\d+\.\d{3}) F([1-9]\d*)', line)
        if not move or not stopped:
            raise ValueError('expected a single X move after a stop')
        points.append(float(move[1]))
        speeds.append(int(move[2])/60)
        stopped = False
    if not stopped or not speeds or max(speeds) > MAX_SPEED:
        raise ValueError('missing stop or unsafe travel speed')
    if not all(X_MIN <= x <= X_MAX for x in points):
        raise ValueError(f'a move leaves X {X_MIN}..{X_MAX}')
    return points, speeds


# The music goes into the print's own end G-code, right after Bambu's stock P2S
# end has cut the filament, turned the heaters off and lowered the bed to
# max_layer_z + 78 - max_layer_z/2. With parts at most MAX_PART_Z tall that
# leaves at least 68 mm between the nozzle and the part. The music adds no Z
# move of its own.
GAP_MS = 3000  # Silence between takes so each recording can be cut before its own count-in.
MAX_PART_Z = 20
MIN_CLEAR = 50
ANCHOR = 'M17 R ; restore z current'
DROP = 'G1 Z{max_layer_z + 78.0 - max_layer_z/2}'
BEGIN = ';===== printer music begin: Carol of the Bells (Leontovych, Shchedryk) ====='
FINISH = ';===== printer music end ====='
SKIPPED = '; printer music skipped: a part is taller than %d mm' % MAX_PART_Z
PART = '; printer music part '


def take_lines(voices):
    if voices != PARTS and not (len(voices) == 1 and voices[0] in CHOIR):
        raise ValueError(f'unexpected music sequence {voices}')
    lines = []
    for voice in voices:
        p = choir_plan(voice)
        if lines:
            lines.append(f'M400 P{GAP_MS}')
        lines.append(PART + voice)
        lines += p.setup + p.score
    return lines


def music_seconds(voices):
    return (len(voices) * TOTAL_MS + max(0, len(voices) - 1) * GAP_MS) / 1000


def end_block(voices):
    """One fixed program per print. Studio drops the whole program on tall plates."""
    return '\n'.join([BEGIN, '{if max_layer_z <= %d}' % MAX_PART_Z, *take_lines(voices),
                      '{else}', SKIPPED, '{endif}', FINISH])


def end_gcode(stock, voices):
    """Bambu's stock P2S end G-code with the music block after the bed drop."""
    if BEGIN in stock:
        raise ValueError('this end G-code already has the music block, start from the stock one')
    # At least one other Bambu printer uses the same bed drop, so read the title too.
    title = next((s for s in stock.splitlines() if s.strip()), '')
    if 'P2S' not in title:
        raise ValueError(f'this is not the stock P2S end G-code, its first line is {title!r}')
    if stock.count(ANCHOR) != 1 or DROP not in stock[:stock.index(ANCHOR)]:
        raise ValueError(f'stock end G-code changed: expected one "{ANCHOR}" after "{DROP}"')
    at = stock.index(ANCHOR) + len(ANCHOR)
    text = stock[:at] + '\n' + end_block(voices) + '\n' + stock[at:]
    check_end_config(text, voices)
    return text


STOCK_FILE = 'BBL/machine/Bambu Lab P2S 0.4 nozzle template machine_end_gcode.json'


def stock_folders():
    """Where Bambu Studio keeps its profiles. The per-user copy is first, it holds the online updates."""
    home = Path.home()
    if sys.platform == 'win32':
        return [Path(os.environ.get('APPDATA', home / 'AppData/Roaming')) / 'BambuStudio/system',
                Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Bambu Studio/resources/profiles']
    if sys.platform == 'darwin':
        return [home / 'Library/Application Support/BambuStudio/system',
                Path('/Applications/BambuStudio.app/Contents/Resources/profiles')]
    flatpak = 'app/com.bambulab.BambuStudio'
    return [Path(os.environ.get('XDG_CONFIG_HOME', home / '.config')) / 'BambuStudio/system',
            home / '.var' / flatpak / 'config/BambuStudio/system',
            Path('/var/lib/flatpak') / flatpak / 'current/active/files/share/BambuStudio/profiles',
            Path('/usr/share/BambuStudio/profiles')]


def read_stock(path=None):
    """Return the stock P2S end G-code and the file it came from.

    The file is Bambu Studio's own JSON, or plain G-code copied from the
    Machine end G-code box of an unmodified P2S 0.4 nozzle preset.
    """
    if path is None:
        tried = [folder / STOCK_FILE for folder in stock_folders()]
        path = next((p for p in tried if p.is_file()), None)
        if path is None:
            raise ValueError("Bambu Studio's P2S end G-code was not found. Looked for:\n  "
                             + '\n  '.join(map(str, tried))
                             + '\nInstall Bambu Studio or point to the file with --stock=<file>')
    text = path.read_text(encoding='utf-8')
    if path.suffix.lower() == '.json':
        text = json.loads(text).get('machine_end_gcode')
        if not isinstance(text, str):
            raise ValueError(f'no machine_end_gcode in {path}')
    return text, path


def part_names(lines):
    return tuple(s[len(PART):] for s in lines if s.startswith(PART))


def check_after_drop(lines, *, template=False):
    """Only the stock wait/current restore, Studio progress and X home can follow the drop."""
    skip = 0
    for line in lines:
        code = line.partition(';')[0].strip()
        # The short-part branch has already taken the drop. Ignore the stock
        # alternatives for tall plates, including their nested conditionals.
        if template and skip:
            skip += int(code.startswith('{if ')) - int(code == '{endif}')
        elif template and code == '{else}':
            skip = 1
        elif code not in ('', 'M400 P100', 'M17 R', HOME, 'G28 X') and not re.fullmatch(r'M73 P\d+ R\d+', code):
            raise ValueError(f'unexpected command after stock bed drop: {code}')
    if skip:
        raise ValueError('unfinished conditional after stock bed drop')


def check_end_config(text, expect=()):
    """A project's end G-code: the exact music block, after the stock drop and anchor."""
    text = '\n'.join(text.splitlines())
    if text.count(BEGIN) != 1 or text.count(FINISH) != 1:
        raise ValueError('no single printer music block in the Machine end G-code')
    head, tail = text.split(BEGIN, 1)
    if not head.rstrip().endswith(ANCHOR) or head.count(DROP) != 1:
        raise ValueError('music block is not right after the stock bed drop')
    check_after_drop(head.split(DROP)[1].splitlines(), template=True)
    voices = part_names(text.splitlines())
    if expect and voices != expect:
        raise ValueError(f'project plays {voices}, expected {expect}')
    if BEGIN + tail.split(FINISH, 1)[0] + FINISH != end_block(voices):
        raise ValueError('music block differs from the one this script writes')
    return f'Machine end G-code: stock bed drop, {MAX_PART_Z} mm height guard, {" -> ".join(voices)}'


def check_sliced(gcode, expect=()):
    """One sliced plate -> (voices played, report). Raises if unsafe.

    The block must appear once, equal the inspected takes and gaps line for line,
    and follow a bed drop leaving >= MIN_CLEAR mm over the tallest part,
    with no Z motion, full home or relative-mode command in between.
    """
    lines = gcode.splitlines()
    for key, value in (('printer_model', PRINTER_MODEL), ('nozzle_diameter', NOZZLE)):
        found = [s for s in lines if s.startswith(f'; {key} =')]
        if found != [f'; {key} = {value}']:
            raise ValueError(f'expected one "; {key} = {value}" line, found {found or "none"}')
    if lines.count(BEGIN) != 1 or lines.count(FINISH) != 1:
        raise ValueError('expected one complete music block')
    begin = lines.index(BEGIN)
    end = lines.index(FINISH)
    if not begin or end < begin or lines[begin-1] != ANCHOR:
        raise ValueError('music block is not right after the stock bed drop')
    # Studio leaves blank lines where {if} stood and adds its progress
    # display (M73 P<percent> R<minutes>, no motion) every minute or so.
    body = [s for s in lines[begin+1:end] if s.strip() and not re.fullmatch(r'M73 P\d+ R\d+', s)]
    heights = [s for s in lines[:begin] if s.startswith('; max_z_height:')]
    if len(heights) != 1 or not re.fullmatch(r'; max_z_height: \d+(?:\.\d+)?', heights[0]):
        raise ValueError('expected one numeric "; max_z_height:" header')
    height = float(heights[0].split()[-1])
    voices = part_names(body)
    if body == [SKIPPED]:
        if height <= MAX_PART_Z:
            raise ValueError('music skipped on a %.2f mm plate' % height)
    else:
        if body != take_lines(voices):
            raise ValueError(f'music block for {voices} differs from its inspected takes or gaps')
        if height > MAX_PART_Z:
            raise ValueError('music on a %.2f mm plate' % height)
    if expect and voices != expect:
        raise ValueError(f'plate plays {voices or "no music"}, expected {expect}')
    z = None
    drop = None
    absolute = False  # require an explicit G90 before trusting a Z position
    for i, s in enumerate(lines[:begin]):
        code = s.split(';', 1)[0].strip()
        if not code:
            continue
        word = code.split()[0]
        if word in ('G90', 'G91'):
            absolute = word == 'G90'
        if word in ('G0', 'G1', 'G2', 'G3'):
            m = re.search(r'\bZ(-?[\d.]+)', code)
            if m:
                z = float(m[1]) if absolute else None
                if word == 'G1' and z is not None and abs(z - (78 + height / 2)) < 0.001 and drop is None:
                    drop = i
        if code not in (HOME, 'G28 X') and (word in ('G91', 'G92') or word.startswith(('G28', 'G29'))):
            z = None  # relative mode, homing or a reset: require another absolute Z
    if voices:
        if drop is None:
            raise ValueError('missing absolute stock bed drop before the music')
        check_after_drop(lines[drop+1:begin])
    if not absolute or z is None or z < height + MIN_CLEAR:
        raise ValueError('bed not known to be >= %d mm below the %.2f mm part before the music (last Z %s)'
                         % (MIN_CLEAR, height, z))
    label = ' -> '.join(voices) or f'NO MUSIC, a part is taller than {MAX_PART_Z} mm'
    if len(voices) > 1:
        label += f' ({GAP_MS / 1000:g} s gaps)'
    return voices, ('%s | part %.2f mm, bed dropped to Z%.1f (%.1f mm clear) | %.1f s' %
                    (label, height, z, z - height, music_seconds(voices)))


def check_file(path, expect=()):
    """Check one sliced plate or one project. expect is the ordered tuple of voices."""
    if path.suffix.lower() == '.gcode':
        return ['Sliced G-code: ' + check_sliced(path.read_text(encoding='utf-8', errors='replace'), expect)[1]]
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        cfg = json.loads(z.read('Metadata/project_settings.config'))
        if cfg.get('printer_model') != PRINTER_MODEL or cfg.get('nozzle_diameter') != [NOZZLE]:
            raise ValueError(f'made for {cfg.get("printer_model")} with nozzle {cfg.get("nozzle_diameter")}, '
                             f'the music is only for the {PRINTER_MODEL} with a {NOZZLE} mm nozzle')
        template = cfg['machine_end_gcode']
        out = [check_end_config(template, expect)]
        plates = [n for n in names if re.fullmatch(r'Metadata/plate_\d+\.gcode', n)]
        if plates or path.name.lower().endswith('.gcode.3mf'):
            if plates != ['Metadata/plate_1.gcode']:
                raise ValueError(f'expected plate 1 and no other sliced plate, found {plates}')
            voices, report = check_sliced(z.read(plates[0]).decode('utf-8', 'replace'), expect)
            if voices and voices != part_names(template.splitlines()):
                raise ValueError('sliced music differs from the project')
            out.append('Sliced plate 1: ' + report)
        # Studio quietly restores the stock end G-code when it opens a project
        # that does not list it as changed. The printer entry is the last one.
        # A sliced file prints the plate checked above, so that is only a note.
        diff = cfg.get('different_settings_to_system')
        if not diff or 'machine_end_gcode' not in diff[-1].split(';'):
            why = 'the project does not list machine_end_gcode as changed, so Studio may drop the music when it opens it'
            if not plates:
                raise ValueError(why)
            out.append('Note: ' + why)
        if not plates:
            out.append('Not sliced yet. Slice it, export the sliced file and check that one too.')
    return out


def preview(p, path):
    """Ideal pitches and gates, with linear pitch ramps on travel."""
    import numpy as np
    samples = np.zeros(round(p.seconds * RATE))
    for onset, seconds, freq, ramp in p.tones:
        voice = samples[round(RATE*onset):round(RATE*(onset+seconds))]
        t = np.arange(len(voice)) / RATE
        envelope = np.clip(np.minimum(t, seconds - t) / ramp, 0, 1)
        phase = 2*np.pi*freq * np.cumsum(envelope)/RATE
        voice += envelope * (np.sin(phase) + 0.18*np.sin(2*phase))
    # Fixed gain keeps the four taps identical in every file.
    pcm = (samples * 22000).astype('<i2')
    write_wav(path, pcm)
    return pcm


def write_wav(path, pcm):
    with wave.open(str(path), 'wb') as f:
        f.setparams((1, 2, RATE, 0, 'NONE', 'NONE'))
        f.writeframes(pcm.tobytes())


def preview_choir(folder):
    import numpy as np
    folder.mkdir(parents=True, exist_ok=True)
    mix = np.zeros(round(TOTAL_MS * RATE / 1000), dtype=np.int32)
    for voice in CHOIR:
        mix += preview(choir_plan(voice), folder / f'{voice}.wav')
    write_wav(folder / 'mix.wav', np.rint(mix / len(CHOIR)).astype('<i2'))
    (folder / 'voices.csv').write_text(choir_csv(), encoding='utf-8', newline='')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    commands = parser.add_subparsers(dest='command', required=True)

    def command(name, text):
        return commands.add_parser(name, help=text, description=text, allow_abbrev=False)

    def add_music(cmd, required):
        group = cmd.add_mutually_exclusive_group(required=required)
        group.add_argument('--voice', choices=CHOIR, metavar='NAME', help='one of the 16 names listed by "voices"')
        group.add_argument('--profile', choices=['quartet'], help='melody, harmony, tenor and bass in turn')

    command('voices', 'list the 16 choir voices as CSV')

    cmd = command('preview', 'write a synthetic WAV of what the motors should play (needs NumPy)')
    group = cmd.add_mutually_exclusive_group(required=True)
    group.add_argument('--voice', choices=CHOIR, metavar='NAME', help='one of the 16 names listed by "voices"')
    group.add_argument('--all', action='store_true', help='all 16 voices, a mix and voices.csv into a folder')
    cmd.add_argument('--out', type=Path, required=True, help='WAV file, or the folder for --all')

    cmd = command('endgcode', "write Bambu Studio's stock P2S end G-code with the music added")
    add_music(cmd, required=True)
    cmd.add_argument('--stock', type=Path, help='stock P2S 0.4 nozzle end G-code, if it is not found by itself')
    cmd.add_argument('--out', type=Path, required=True, help='G-code file to write')

    cmd = command('check', 'check a sliced .gcode or .gcode.3mf, or a project .3mf, before printing')
    cmd.add_argument('file', type=Path)
    add_music(cmd, required=False)

    args = parser.parse_args(argv)
    if args.command == 'voices':
        print(choir_csv(), end='')
        return 0
    try:
        if args.command == 'preview':
            if args.all:
                preview_choir(args.out)
                print(f'Wrote {len(CHOIR)} voices, mix.wav and voices.csv to {args.out}')
            else:
                preview(choir_plan(args.voice), args.out)
                print(f'Wrote {args.out}')
            return 0
        voices = PARTS if args.profile else (args.voice,) if args.voice else ()
        if args.command == 'endgcode':
            stock, source = read_stock(args.stock)
            args.out.write_text(end_gcode(stock, voices), encoding='utf-8', newline='\n')
            print(f'Read {source}\nWrote {args.out} ({music_seconds(voices):g} s of music)')
        else:
            print(*check_file(args.file, voices), sep='\n')
            print('OK')
        return 0
    except ModuleNotFoundError as exc:
        print(f'{exc}. Run: pip install -r requirements.txt', file=sys.stderr)
    except (ValueError, OSError, KeyError, zipfile.BadZipFile) as exc:
        print(f'{"DO NOT PRINT" if args.command == "check" else "Error"}: {exc}', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
