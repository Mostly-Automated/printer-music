# Printer music: Carol of the Bells on a Bambu Lab P2S

This script makes a Bambu Lab P2S play Carol of the Bells with its own motors. The print head slides left and right, and each speed sounds a different note. The song goes into the end of a normal print, so the printer plays it when the print is done.

Watch the Short: https://youtube.com/shorts/nmoE3T2kM8A

Full song: https://youtu.be/adz2--0OCw8

Featured on Hackaday: https://hackaday.com/2026/12/24/3d-printer-music-just-in-time-for-the-holidays/

Don't want to run a script? A ready-to-print version is on MakerWorld (P2S only): https://makerworld.com/en/models/3881661-carol-of-the-bells-plaque-that-plays-on-your-p2s Download `carol-of-the-bells-with-music.zip` from that page and print from it. The one-click print profiles there may not play the music.

Made by the YouTube channel Mostly Automated. This project is not connected to Bambu Lab.

This script is free. If you enjoy it, [tips are welcome](https://mostly-automated-shop.fourthwall.com/pages/support).

Why Python? The script writes the G-code for you. There is no ready-made G-code file here because the song has to be added to the end G-code from your own copy of Bambu Studio, and that changes when Bambu updates it.

## Safety first

- Use this only on a P2S with the 0.4 mm nozzle. Do not use it on any other printer. The positions and the bed drop are only right for the P2S.
- Stay in the room while it plays. Keep the door closed and your hands out until the printer says the print is complete. Be ready to stop it from the printer's screen or the power switch.
- Don't edit the G-code by hand. If `check` says DO NOT PRINT, don't print that file.
- You run this at your own risk. There is no warranty.

What the code does to protect the machine:

- The music starts after Bambu's own end G-code has cut the filament, turned the heaters off and lowered the bed. With a part 20 mm tall or less, that leaves at least 68 mm between the nozzle and the top of the part.
- If anything on the plate is taller than 20 mm, the song is skipped.
- The music never moves the bed up or down. The head stays between X 72 and X 184 at Y 128, near the middle of the bed, and never goes faster than 200 mm/s.
- The script reads its own G-code back before it writes a file and refuses anything outside those limits. It also refuses if Bambu's end G-code is not the version it knows how to work with.

What the code does not do:

- It can't see your printer. It doesn't know about something left on the bed, a loose part or a head that has lost its position.
- It can't tell which printer you paste the G-code into. `check` can, so run it every time.
- It switches off Bambu's cog noise reduction during each part so the motors sound louder, then switches it back on. If you stop a song halfway, the start of your next normal print switches it back on.

## Quick start

You need Python 3.10 or newer and Bambu Studio.

### 1. Install

Download this folder, open a terminal in it and run this on macOS or Linux:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On Windows:

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

NumPy is the only thing it installs, and only `preview` uses it.

### 2. Listen first

```sh
python printer_music.py preview --voice=melody --out=melody.wav
```

This is a computer-made sound of the notes and timing. A real printer sounds rougher.

### 3. Write the end G-code

For the melody:

```sh
python printer_music.py endgcode --voice=melody --out=melody-end.gcode
```

Or for melody, harmony, tenor and bass, one after the other:

```sh
python printer_music.py endgcode --profile=quartet --out=quartet-end.gcode
```

The script reads the stock P2S end G-code from your own copy of Bambu Studio and adds the music to it. If it can't find the file, open Bambu Studio with an unmodified P2S 0.4 nozzle preset, copy everything in the Machine end G-code box into a text file and add `--stock=that-file.txt`. The automatic search has been tested on macOS. The Windows and Linux locations have not been tested.

### 4. Make a separate printer preset

1. In Bambu Studio, choose the Bambu Lab P2S with the 0.4 nozzle. Point at the picture of the printer at the top left and click the small pencil that appears on it. The gear above it opens a different window.
2. Go to the Machine gcode tab and find Machine end G-code.
3. Click in that box, select everything in it and paste in the whole file you just made.
4. Click the save icon next to the preset name. Keep User Preset selected and give it a new name, for example `P2S Carol melody`. Don't save over your normal preset, or every print will sing.
5. Look at the build plate shown next to the printer. Saving the new preset can switch it to a different plate. Set it back to the plate you really use, because the bed temperature depends on it.

Bambu Studio updates can change the stock end G-code. After an update, make the file and the preset again.

### 5. Slice and check

1. Choose your new preset and put one small part on plate 1. It must be 20 mm tall or less.
2. Slice it, then choose File, Export, Export plate sliced file. That saves a `.gcode.3mf` file.
3. Check the file, using its real name:

```sh
python printer_music.py check my-print.gcode.3mf --voice=melody
```

For the quartet, use `--profile=quartet` instead of `--voice=melody`. The last line must say `OK`. You can also check a saved project (`.3mf`) or plain `.gcode`.

### 6. Print

Print from Bambu Studio on your computer. Don't use Bambu Handy. Other music models that rely on custom G-code report that it doesn't work through Handy, and it is untested here.

When the print is done, the bed lowers, the printer homes the X axis and the head moves to its starting mark. You hear four taps and then the song. One part takes 84 seconds. The quartet takes 5 minutes 45 seconds, plus a little time to get into position before each part.

When you are finished, switch back to your normal printer preset.

## Making the 16-part version

One printer plays one line at a time, so the choir is made by recording each voice and layering the recordings.

List the 16 voices:

```sh
python printer_music.py voices
```

Hear them all, plus a mix, in a folder:

```sh
python printer_music.py preview --all --out=preview
```

Then make an end G-code file for each voice, for example:

```sh
python printer_music.py endgcode --voice=bell-high --out=bell-high-end.gcode
```

Each voice needs its own print. The quartet gives you four voices in one print.

1. Record one voice per take. Start recording before the four taps and keep going through the rests. Some voices wait a long time before they come in.
2. Record the doubles too, such as `melody-2`. They play the same notes as `melody`, but the small differences between two real takes make it sound like a choir.
3. Put the recordings in a video or audio editor and line up the four taps. The taps start 0, 0.4, 0.8 and 1.2 seconds in. The music starts 2.4 seconds after the first tap, and every bar is 1.2 seconds long.
4. Check a later note as well. A real printer can run slightly faster or slower than the preview, so you may need to stretch a take a little.

## How it works

A stepper motor makes a tone when it turns, and the pitch follows the speed. Move the head twice as fast and the note goes up an octave.

The script uses 0.2 mm/s for each Hz of pitch, so the A at 440 Hz is a move at 88 mm/s. That number is assumed from the motor and belt geometry (2 mm belt pitch, 20 teeth, 200 steps per turn). It has not been measured on a P2S. If it is a little off, the whole song shifts up or down together and still sounds in tune with itself.

Long notes are long strokes, short notes are short strokes, and the head stops for a moment between notes. The script picks the direction of each stroke so the head never runs out of room. The motors work together to move the head, so one printer plays one line at a time.

## What has been tested

- All 16 voices have been played live on one P2S by sending the moves directly to the printer. That sending code is not part of this project.
- The melody has played from a print's end G-code once, on 2026-12-21.
- Harmony, tenor, bass and the quartet sequence have not yet been run from end G-code. Neither have the other 12 voices.
- The quick start has been followed by hand for the melody in Bambu Studio 2.9.2 on macOS, from the pasted G-code to the `OK` from `check`. That file was not printed.
- This trimmed public version has not driven a printer itself. Its moves were compared with the version that did, and they are identical.

To run the offline tests:

```sh
python -m unittest
```

## Not included

There is no MIDI import and no way to add your own songs. The script only plays this one piece, and it never connects to a printer.

## Credits

The music is Shchedryk by Mykola Leontovych (1916), known in English as Carol of the Bells. It is in the public domain. The notes were transcribed from [a public-domain engraving on Wikimedia Commons](https://commons.wikimedia.org/wiki/File:%D0%A9%D0%B5%D0%B4%D1%80%D0%B8%D0%BA.pdf) and checked against [the 1921 Kharkiv print](https://www.nbuv.gov.ua/sites/default/files/all_images/201612_articles_field_ilimages/03.jpg) from the [Vernadsky National Library of Ukraine](https://www.nbuv.gov.ua/node/3286). Five of the 16 voices (`bell-high`, `bell-low`, `divisi-top`, `divisi-bottom` and `counter`) are additions made for this version. No English arrangement was used.

## License

The code is released under the [MIT License](LICENSE), copyright 2026 Mostly Automated.
