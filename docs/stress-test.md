# Stress test

A Raspberry Pi Zero 2 W has four cores. The original Pi Zero W/WH has one, roughly 1.5 to 2.5 times slower per core, and everything the player does shares it: decoding the audio, the display loop, the NFC and battery threads, Wi-Fi, and any download. `scripts/stress-test.sh` runs the worst case on a real player and says whether the board coped, so you can find out in fifteen minutes instead of discovering it in use.

## The worst case it creates

- A **320 kb/s MP3** playing, the hardest ordinary audiobook format.
- A **second book downloading** over Wi-Fi onto the SD card at full speed (the same SD card the audio is read from).
- The **clock screen saver** on the display (the display loop keeps running behind it).
- The **setup page** being fetched every 10 seconds, and the Wi-Fi status query the display loop makes timed every 30.
- Everything else that normally runs: NetworkManager, the NFC and battery threads, systemd.

It changes nothing on the player. It only adds the download and a few web requests, reads `/proc`, and deletes what it wrote.

## Running it

On the player (over SSH), from the install folder:

1. **Make the test file** (once). It needs `ffmpeg` or `lame` (`sudo apt install lame`):

   ```bash
   bash scripts/stress-test.sh --make-audio ~/playbox-media/stress-320k.mp3
   ```

   It writes 40 minutes of quiet noise at a constant 320 kb/s. Noise gives the decoder real work; silence would not. It appears in the library as "stress-320k" within about ten seconds. Delete it afterwards. If the player has neither tool, make the file on another computer (the command is printed when it fails) and copy it to `~/playbox-media`.

2. **Serve a big file** from another computer for the download load:

   ```bash
   dd if=/dev/urandom of=big.bin bs=1048576 count=500
   python3 -m http.server 8000
   ```

   The player will download `http://THAT-COMPUTER:8000/big.bin` over and over to a hidden folder in `~/playbox-media`, never keeping more than 200 MB. (Prefer to test the real downloader? Start a download from the Manage media tab (Audiobooks) instead and leave `--download-url` out. Note it slows itself while something is playing; see below.)

3. **Play the test file** from the player's library with the Select knob. Set the screen saver to Clock in the Listening settings card (Manage media, Audiobooks) so the display shows what the worst case shows.

4. **Run the test:**

   ```bash
   bash scripts/stress-test.sh --download-url http://THAT-COMPUTER:8000/big.bin
   ```

   Leave the knobs alone for the first five minutes so the screen saver comes on, then turn them now and then. Listen to the audio throughout.

It prints a line every five seconds, then a verdict. The full report is saved as `~/playbox-stress-report.json`. The exit status is 0 for pass, 1 for warn, 2 for fail, and 3 if it could not run (not on Linux, nothing playing, not enough free space).

Other options: `--minutes`, `--download-kbps` (limit the download), `--web-url ''` (skip the setup page), `--wait-for-playback 0` (do not wait for you to start playing). `--check-audio FILE` prints a file's bit rate.

## What it checks

| Check | What it measures | Pass | Fail |
| --- | --- | --- | --- |
| CPU headroom | How busy the busiest core is, on average, and how much of the time the CPU waited on the SD card | 25% or more spare | under 10% spare |
| Audio scheduling | A separate process wakes every 10 ms and notes how late it is. The audio output needs the same thing from the scheduler | 99th percentile under 50 ms, worst under 150 ms | worst over 300 ms |
| Display loop | How long the display service takes between screen refreshes (it publishes this itself) | 95% within 500 ms, none over 1.5 s | 95th over 1 s or a gap over 3 s |
| Playback | Whether the playing position keeps up with real time | 0.97x or better | under 0.90x, or paused |
| Wi-Fi status query | How long `nmcli` takes; the display loop waits for it every 10 seconds | 0.5 s or less | over 1 s |
| Setup page | How long the web page takes to answer | 95% within 3 s | slow or failing |
| Memory | The lowest available memory and any swap in use | 100 MB or more | under 50 MB |
| Temperature | The CPU's peak temperature | under 70 C | 80 C or more |
| Power and throttling | The firmware's under-voltage and throttling flags | none | under-voltage |

It also lists who used the CPU, with the display service split into the audio pipeline (the decoder) and its Python code, and a line for the kernel and interrupts (Wi-Fi driver, network stack, SD card).

**It cannot hear.** The scheduling check says whether dropouts are likely, not whether you heard one. Listen to the speaker the whole time, and watch whether the knobs and screen keep up.

## If it does not pass

- **CPU headroom or display loop:** use the "who used the CPU" list. A Pi Zero 2 W or a Pi 3 has the cores to spare. On a single core, turn off what you do not need: the NFC reader (Cards tab), Bluetooth, spoken navigation.
- **Audio scheduling:** usually the SD card or the Wi-Fi driver. Use a good A1 or A2 card, and make sure the player is not also swapping.
- **Under-voltage:** the power supply, USB-C breakout or wiring cannot deliver enough current. Fix this first; everything else misbehaves when the voltage sags.
- **Temperature:** a small heatsink, or an opening in the case for air.

## What already keeps it light

These were done so the worst case fits a single core. Each is covered by tests (`tests/test_performance.py`, and `tests/test_loop_performance.py`, which runs the real display loop on a virtual clock and counts the work it does):

- The display's frame packer works on whole rows with big integers instead of looping over every pixel in Python (about 60 times faster, byte for byte the same output).
- A picture that has not changed is not drawn or sent again (it is re-sent every ten seconds to repair a glitch), and the clock screen saver is only redrawn when the minute changes. Measuring text is remembered between redraws.
- The setup page's status file is rewritten once a second rather than on every screen refresh (immediately after a button press).
- The library list is rebuilt when something it is made from changes, not every two seconds.
- Once Wi-Fi is connected the player asks NetworkManager about it every 10 seconds instead of every 2.
- Downloads started from the setup page slow to about 400 KB/s while something is playing (about 3 Mbit/s, far more than any audiobook needs to keep playing), run at full speed otherwise, and their thread has the lowest priority. A book a card tap downloads is never slowed: someone is waiting for it.

The display service publishes how long its loop takes to `~/.local/state/playbox/loop-stats.json`; this test reads it.
