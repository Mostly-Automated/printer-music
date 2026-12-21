"""Offline tests. Run with: python -m unittest

Bambu Studio is not needed. The stock end G-code here is a tiny stand-in.
"""

import contextlib
import csv
import hashlib
import io
import json
import re
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch

try:
    import numpy as np
except ModuleNotFoundError:
    np = None

import printer_music as music


STOCK = '\n'.join([
    '; tiny P2S stand-in for the tests', 'G90', 'M17 Z0.4',
    '{if short}', music.DROP, '{else}', '{if tall}', 'G1 Z256', '{endif}', '{endif}',
    'M400 P100', music.ANCHOR, 'M220 S100', 'M18'])

# Fingerprints of every end block. These moves have been played on a real
# printer, so a change here means the music or the motion changed.
BLOCKS = {
    'melody': '73fd0946d55d895a', 'harmony': '3b40310360910c5a',
    'tenor': '8db247d2b07db4bc', 'bass': '534b84c53b0bcbf6',
    'melody-2': 'a2f1f55989419aee', 'harmony-2': 'd32dd98dff8c1e54',
    'tenor-2': 'f83b34dd00892230', 'bass-2': 'ad58fba93a672c2d',
    'melody-low': '6b1955a00d11ae0b', 'tenor-high': '8055a78cf31f67f5',
    'bass-high': '7fb7519b6dd86091', 'bell-high': 'dda0bdfbc378a40c',
    'bell-low': '94b7b214f5bf6ccb', 'divisi-top': '098f530376fb637d',
    'divisi-bottom': '09156c53263d91a4', 'counter': '366c5ea322b89168',
}
QUARTET_BLOCK = '01d137497dd08706'


def fingerprint(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def run(*args):
    """The command line -> (exit code, stdout, stderr)."""
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
        code = music.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class Score(unittest.TestCase):
    def test_printed_bars_and_repeats(self):
        score = music.SHCHEDRYK
        self.assertEqual(len(score), 37)
        self.assertEqual(len(music.PRINTED_BARS), 68)
        for i, row in enumerate(score, 1):
            self.assertEqual(len(row), 4)
            for notes in row:
                self.assertEqual(sum(d for _, d in notes), 6, i)
                self.assertTrue(all(d > 0 for _, d in notes))
        self.assertEqual(score[17][2], ((64, 6),))  # E natural
        self.assertEqual(score[26][1], ((62, 6),))  # alto in the 1921 print
        for part in (0, 1):
            self.assertEqual(score[36][part][-2:], ((67, 1), (0, 1)))
        # The four-note figure moves from voice to voice.
        for start, end, voice in [(1, 16, 0), (17, 20, 1), (21, 24, 3), (25, 28, 2), (29, 33, 0), (34, 36, 2)]:
            for row in score[start-1:end]:
                self.assertEqual(row[voice], music.FIGURE if voice < 2 else music.LOW_FIGURE)

    def test_voices(self):
        self.assertEqual(len(music.CHOIR), 16)
        for part in music.PARTS:
            a, b = music.choir_plan(part), music.choir_plan(part + '-2')
            self.assertEqual(a.setup + a.score, b.setup + b.score)
        for name, note in [('melody', 70), ('melody-low', 58), ('bell-high', 82), ('bell-low', 46)]:
            figure = music.choir_plan(name).tones[4:8]
            for (_, _, freq, _), n in zip(figure, [note, note-1, note, note-3]):
                self.assertAlmostEqual(freq, music.hz(n), delta=.05)
        self.assertEqual(music.choir_bar('alto chord', 9), ((0, 2), (67, 4)))
        self.assertEqual(music.choir_bar('tenor chord', 9), ((63, 4), (0, 2)))
        self.assertEqual(music.choir_bar('answer', 25), ((74, 2), (72, 2), (70, 2)))
        with self.assertRaises(ValueError):
            music.choir_plan('soprano')

    def test_voice_list(self):
        code, out, _ = run('voices')
        self.assertEqual(code, 0)
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual([r['voice'] for r in rows], list(music.CHOIR))
        self.assertEqual({(r['bar_ms'], r['total_ms']) for r in rows}, {('1200', '84000')})


class Motion(unittest.TestCase):
    def test_clock_rebuilt_from_the_gcode(self):
        """Taps, bar lines, pitches and limits, from the moves and waits alone."""
        reference = music.choir_plan('melody')
        for name, spec in music.CHOIR.items():
            with self.subTest(name):
                p = music.choir_plan(name)
                self.assertEqual(p.setup, reference.setup)
                self.assertEqual(p.score[:8], reference.score[:8])  # the four taps
                t, x = 0, float(re.search(r'X([\d.]+)', p.setup[-2])[1])
                events, stops = [], []
                for line in p.score[:-1]:
                    if line.startswith('M400 P'):
                        t += int(line[6:]) / 1000
                        stops.append(t)
                        continue
                    target, feed = map(float, re.fullmatch(r'G1 X([\d.]+) F(\d+)', line).groups())
                    speed = feed / 60
                    self.assertTrue(72 <= target <= 184)
                    self.assertTrue(0 < speed <= 200)
                    duration = abs(target-x)/speed + speed/5000
                    self.assertGreaterEqual(duration - 2*speed/5000, .60*duration)
                    events.append((t, duration, speed))
                    t, x = t + duration, target
                self.assertAlmostEqual(t, 84, delta=.0005)
                self.assertEqual([round(e[0]*1000) for e in events[:4]], [0, 400, 800, 1200])
                boundaries = [round(s*1000) for s in stops[3:] if round(s*1000) % 1200 == 0]
                self.assertEqual(boundaries, list(range(2400, 84001, 1200)))

                expected, start = [], 2.4
                for n in music.PRINTED_BARS:
                    for note, eighths in music.choir_bar(spec.source, n):
                        if note:
                            expected.append((start, eighths*.2, note + 12*spec.octave))
                        start += eighths*.2
                notes = iter(events[4:])
                for start, slot, note in expected:
                    at, duration, speed = next(notes)
                    self.assertAlmostEqual(at, start, delta=.0006)
                    self.assertAlmostEqual(speed, music.hz(note)*.2, delta=1/120)
                    if duration < .6*slot:  # a long hold can turn around halfway
                        at, duration, again = next(notes)
                        self.assertAlmostEqual(at, start + slot/2, delta=.0006)
                        self.assertEqual(again, speed)
                self.assertIsNone(next(notes, None))

    def test_inspection_rejects_anything_unexpected(self):
        def rejected(change):
            p = music.choir_plan('melody')
            change(p)
            with self.assertRaises(ValueError):
                music.inspect_plan(p)

        music.inspect_plan(music.choir_plan('melody'))
        rejected(lambda p: p.setup.remove(music.HOME))
        rejected(lambda p: p.setup.remove(music.LIMITS))
        rejected(lambda p: p.setup.insert(3, 'G1 Z5'))
        rejected(lambda p: p.setup.__setitem__(-2, 'G1 X100.000 Y200.000 F3000'))
        rejected(lambda p: p.setup.__setitem__(-2, 'G1 X60.000 Y128.000 F3000'))
        for line in ('G1 X71.999 F3600', 'G1 X184.001 F3600', 'G1 X104.080 F12001', 'G1 Y100.000 F3600',
                     'G1 Z5.000 F600', 'G1 X104.080 Z5 F3600', 'G1 X104.080 F0', 'G28', 'M104 S200', ''):
            with self.subTest(line):
                rejected(lambda p: p.score.__setitem__(0, line))
        rejected(lambda p: p.score.pop(1))  # two moves with no stop between
        rejected(lambda p: p.score.pop())  # noise reduction left off
        rejected(lambda p: p.score.clear())

    def test_speed_limit(self):
        with patch.object(music, 'K', .22), self.assertRaisesRegex(ValueError, 'speed outside the music limit'):
            music.choir_plan('bell-high')


class EndGcode(unittest.TestCase):
    def test_blocks_have_not_changed(self):
        for voice in music.CHOIR:
            with self.subTest(voice):
                self.assertEqual(fingerprint(music.end_block((voice,))), BLOCKS[voice])
        self.assertEqual(fingerprint(music.end_block(music.PARTS)), QUARTET_BLOCK)

    def test_block_is_guarded_and_never_moves_z(self):
        block = music.end_block(music.PARTS)
        lines = block.splitlines()
        self.assertEqual(lines[:3], [music.BEGIN, '{if max_layer_z <= 20}', '; printer music part melody'])
        self.assertEqual(lines[-4:], ['{else}', music.SKIPPED, '{endif}', music.FINISH])
        self.assertEqual(lines.count('G28 X T300'), 4)
        self.assertEqual(lines.count('M400 P3000'), 3)
        self.assertNotRegex(block, r'(?m)^G(?:28(?! X T300$)|29|9[12]|[0123] .*?[ZE])')
        for voices in ((), ('soprano',), ('melody', 'bass'), music.PARTS[::-1]):
            with self.subTest(voices), self.assertRaises(ValueError):
                music.end_block(voices)

    def test_inserted_right_after_the_bed_drop(self):
        text = music.end_gcode(STOCK, ('melody',))
        self.assertIn(music.ANCHOR + '\n' + music.BEGIN, text)
        self.assertEqual(text.replace('\n' + music.end_block(('melody',)) + '\n', ''), STOCK)
        music.check_end_config(text.replace('\n', '\r\n'))
        for stock in (text, STOCK.replace(music.ANCHOR, 'M17 R'), STOCK + '\n' + music.ANCHOR,
                      STOCK.replace(music.DROP, 'G1 Z{max_layer_z + 2}'), STOCK.replace('P2S', 'X2D'), '',
                      STOCK.replace('M400 P100', 'G1 Z5\nM400 P100')):
            with self.subTest(stock[:60]), self.assertRaises(ValueError):
                music.end_gcode(stock, ('melody',))
        for old, new in (('max_layer_z <= 20', 'max_layer_z <= 21'), ('F3600', 'F7200'), ('G28 X T300', 'G28')):
            with self.subTest(new), self.assertRaises(ValueError):
                music.check_end_config(text.replace(old, new, 1))

    def test_finds_stock_file_or_explains(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            found = d / 'system' / music.STOCK_FILE
            found.parent.mkdir(parents=True)
            found.write_text(json.dumps({'machine_end_gcode': STOCK}), encoding='utf-8')
            out = d / 'end.gcode'
            with patch.object(music, 'stock_folders', return_value=[d / 'nowhere', d / 'system']):
                code, stdout, _ = run('endgcode', '--voice=bell-low', f'--out={out}')
            self.assertEqual(code, 0)
            self.assertIn(str(found), stdout)
            self.assertEqual(out.read_text(encoding='utf-8'), music.end_gcode(STOCK, ('bell-low',)))

            plain = d / 'stock.txt'
            plain.write_text(STOCK, encoding='utf-8')
            self.assertEqual(run('endgcode', '--profile=quartet', f'--stock={plain}', f'--out={out}')[0], 0)
            self.assertEqual(out.read_text(encoding='utf-8'), music.end_gcode(STOCK, music.PARTS))

            missing = d / 'missing.gcode'
            with patch.object(music, 'stock_folders', return_value=[d / 'nowhere']):
                code, _, err = run('endgcode', '--voice=melody', f'--out={missing}')
            self.assertEqual(code, 1)
            self.assertIn('--stock', err)
            plain.write_text(STOCK.replace(music.ANCHOR, ''), encoding='utf-8')
            self.assertEqual(run('endgcode', '--voice=melody', f'--stock={plain}', f'--out={missing}')[0], 1)
            self.assertFalse(missing.exists())

    def test_locations_on_every_system(self):
        for system in ('win32', 'darwin', 'linux'):
            with self.subTest(system), patch.object(music.sys, 'platform', system):
                self.assertGreaterEqual(len(music.stock_folders()), 2)


class Check(unittest.TestCase):
    def plate(self, voices=('bass',), height=2.8, z=79.4, before=('G90',), model='Bambu Lab P2S', nozzle='0.4'):
        body = music.take_lines(voices) if voices else [music.SKIPPED]
        body.insert(len(body) // 2, 'M73 P90 R1')  # Studio's progress lines are allowed
        return '\n'.join([f'; max_z_height: {height:.2f}', f'; nozzle_diameter = {nozzle}',
                          f'; printer_model = {model}', *before, f'G1 Z{z} F600', 'M400 P100',
                          music.ANCHOR, music.BEGIN, '', *body, '', music.FINISH, 'M18'])

    def test_every_voice_and_the_sequence_pass(self):
        for voices in [*((v,) for v in music.CHOIR), music.PARTS]:
            with self.subTest(voices):
                self.assertEqual(music.check_sliced(self.plate(voices), voices)[0], voices)
        self.assertIn('345.0 s', music.check_sliced(self.plate(music.PARTS, height=20, z=88))[1])
        voices, report = music.check_sliced(self.plate((), height=25, z=90.5))
        self.assertEqual(voices, ())
        self.assertIn('NO MUSIC', report)

    def test_unsafe_plates_fail(self):
        good, quartet = self.plate(), self.plate(music.PARTS)
        bad = {
            'bed too high': self.plate(z=40),
            'no absolute mode': self.plate(before=()),
            'relative mode': self.plate(before=('G91',)),
            'too tall to play': self.plate(height=25, z=90.5),
            'short plate must play': self.plate(()),
            'other printer': self.plate(model='Bambu Lab X2D'),
            'other nozzle': self.plate(nozzle='0.6'),
            'unknown printer': good.replace('; printer_model', '; model'),
            'faster move': good.replace('F3600', 'F9000'),
            'extra move': good.replace('\n\n' + music.FINISH, '\nG1 Z0.2\n' + music.FINISH),
            'full home': good.replace('G28 X T300', 'G28'),
            'second height': '; max_z_height: 1.00\n' + good,
            'no anchor': good.replace(music.ANCHOR, 'M17 R'),
            'second block': good + '\n' + music.FINISH,
            'order': self.plate(('bass',)).replace('part bass', 'part tenor'),
            'gap': quartet.replace('M400 P3000', 'M400 P2999', 1),
            'missing gap': quartet.replace('M400 P3000\n', '', 1),
        }
        for command in ('G28', 'G28 Z', 'G28 X Z T300', 'G1 Z80', 'G0 Z0', 'G3 X100 Z82', 'G91\nG90', 'G92 Z0'):
            bad[command] = good.replace('M400 P100', command + '\nM400 P100', 1)
        for why, text in bad.items():
            with self.subTest(why), self.assertRaises(ValueError):
                music.check_sliced(text)
        with self.assertRaises(ValueError):
            music.check_sliced(good, ('melody',))

    def test_command_line_on_files(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            raw = d / 'plate.gcode'
            raw.write_text(self.plate(music.PARTS), encoding='utf-8')
            self.assertEqual(run('check', raw, '--profile=quartet')[0], 0)
            self.assertEqual(run('check', raw)[0], 0)
            code, _, err = run('check', raw, '--voice=melody')
            self.assertEqual(code, 1)
            self.assertIn('DO NOT PRINT', err)
            self.assertEqual(run('check', d / 'missing.3mf')[0], 1)
            raw.with_suffix('.3mf').write_text('not a zip')
            self.assertEqual(run('check', raw.with_suffix('.3mf'))[0], 1)

    def test_projects(self):
        plate = self.plate(('counter',))
        base = dict(printer_model='Bambu Lab P2S', nozzle_diameter=['0.4'],
                    different_settings_to_system=['', '', 'machine_end_gcode'],
                    machine_end_gcode=music.end_gcode(STOCK, ('counter',)))

        def check(plates=(plate,), name='print.gcode.3mf', **changes):
            with tempfile.TemporaryDirectory() as d:
                path = Path(d) / name
                with zipfile.ZipFile(path, 'w') as z:
                    z.writestr('Metadata/project_settings.config', json.dumps({**base, **changes}))
                    for i, text in enumerate(plates, 1):
                        z.writestr(f'Metadata/plate_{i}.gcode', text)
                return run('check', path, '--voice=counter')

        self.assertEqual(check()[0], 0)
        code, out, _ = check(plates=(), name='project.3mf')
        self.assertEqual(code, 0)
        self.assertIn('Not sliced yet', out)
        # A project that would lose the music on opening is refused. A sliced
        # file prints what is in its plate, so there it is only a note.
        unlisted = dict(different_settings_to_system=['', 'machine_end_gcode', ''])
        self.assertEqual(check(plates=(), name='project.3mf', **unlisted)[0], 1)
        code, out, _ = check(**unlisted)
        self.assertEqual(code, 0)
        self.assertIn('Note:', out)
        for why, changes in {
                'nothing sliced': dict(plates=()), 'two plates': dict(plates=(plate, plate)),
                'other voice sliced': dict(plates=(self.plate(('bass',)),)),
                'other printer': dict(printer_model='Bambu Lab X2D'), 'other nozzle': dict(nozzle_diameter=['0.6']),
                'height guard changed': dict(machine_end_gcode=base['machine_end_gcode'].replace('<= 20', '<= 30')),
                'stock': dict(machine_end_gcode=STOCK)}.items():
            with self.subTest(why):
                self.assertEqual(check(**changes)[0], 1)


@unittest.skipIf(np is None, 'NumPy is only needed for preview')
class Preview(unittest.TestCase):
    def test_folder(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / 'preview'
            self.assertEqual(run('preview', '--all', f'--out={folder}')[0], 0)
            self.assertEqual((folder / 'voices.csv').read_text(encoding='utf-8'), music.choir_csv())
            total = np.zeros(84 * music.RATE, dtype=np.int32)
            taps = set()
            for name in music.CHOIR:
                with self.subTest(name), wave.open(str(folder / f'{name}.wav')) as f:
                    self.assertEqual(f.getparams()[:4], (1, 2, 16000, len(total)))
                    pcm = np.frombuffer(f.readframes(len(total)), dtype='<i2')
                    taps.add(pcm[:38400].tobytes())
                    entry = round(music.choir_plan(name).tones[4][0]*16000)
                    self.assertFalse(pcm[38400:entry].any())
                    self.assertTrue(pcm[entry:entry+3200].any())
                    self.assertFalse(pcm[-3200:].any())
                    total += pcm
            self.assertEqual(len(taps), 1)
            with wave.open(str(folder / 'mix.wav')) as f:
                mix = np.frombuffer(f.readframes(len(total)), dtype='<i2')
            np.testing.assert_array_equal(mix, np.rint(total/16))


if __name__ == '__main__':
    unittest.main()
