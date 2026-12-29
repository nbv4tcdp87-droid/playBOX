# TV mode: games and video on a TV

The player can play games and videos on a TV. The picture and the sound go to the TV through the Pi's mini-HDMI port (the built-in speaker stays silent). You choose what to play with the Select knob and the e-paper screen, and you play with a game controller. Videos can also be controlled with the two knobs.

NES games, videos and an 8BitDo Bluetooth controller have run on a real player and TV. The other emulators and controllers are written from the documentation of RetroArch, RetroPie and mpv and tested against stand-ins. Section "What is not checked" at the end lists the gaps.

## What you need

- A TV or monitor with an HDMI input, and a mini-HDMI to HDMI cable. The case's larger opening in the top (18 x 12 mm) takes the mini-HDMI plug.
- For games: a USB or Bluetooth game controller. A USB one goes through a micro-USB OTG adapter onto the Pi's data port (the case's smaller opening, 13 x 9 mm). The Pi has only that one port, so two wired players need a small USB hub on top of the adapter, outside the case. A Bluetooth controller is paired from the player's menu (below).
- Games and videos that you own, copied onto the player (below).
- TV mode installed: run the installer with `--with-tv` (below).

## Installing it

Add `--with-tv` to the installer command (see "Run The Installer" in the [install guide](raspberry-pi-zero-2w-install.md), which also shows how to download the project). For example, on the Pi:

```bash
bash playbox-src/scripts/install-raspberry-pi.sh --source-dir ~/playbox-src --with-tv
```

You can run it again with that option at any time to add TV mode later. It adds:

- **mpv**, the video player, and **python3-evdev**, which reads Bluetooth and USB controllers and remotes;
- the service user's access to the graphics card, sound card and input devices;
- **RetroArch** and three emulator cores, downloaded as ready-made binaries with RetroPie's setup script (cloned into `~/RetroPie-Setup`): `lr-fceumm` for the NES, `lr-snes9x2005` for the SNES and `lr-fbneo` for arcade games such as Pac-Man and Galaga.

It needs the network and some minutes. RetroPie has ready-made binaries for Raspberry Pi OS **Bookworm**; on a newer release the installer warns and RetroArch may not install. If a core could not be installed, games for that system say "No core for ..." when you start one. Only RetroPie's build of RetroArch is used: Debian's own package has none of these cores.

The player's own folders (`~/playbox-games/nes`, `snes`, `arcade` and `~/playbox-videos`) are created by every install, with or without `--with-tv`.

## Putting games and videos on the player

Open the setup page (see the install guide) and choose the **Manage media** tab, then **Games** or **Video**. Pick where the file goes (for games: NES, SNES or Arcade), choose one or more files, and press **Upload**. Each file shows its own progress bar. A file only appears once it has fully arrived, a file with the same name is replaced, and an interrupted upload leaves nothing behind. The section lists everything stored, with its size and three buttons: **Rename** (the extension is kept, and any NFC card that starts the file follows it; arcade games cannot be renamed because the emulator finds them by file name), **Download** (sends the file to your computer, which is also how to back one up) and **Remove** (asks first, and warns when an NFC card uses the file). It also shows the free space left.

An upload is refused if the file is too big (games 256 MB, videos 8 GB), has the wrong type for the chosen system, or would leave less than 1 GB free.

| Put in | Accepted files |
| --- | --- |
| NES | `.nes`, `.fds`, `.unf`, `.unif`, `.zip` |
| SNES | `.sfc`, `.smc`, `.fig`, `.swc`, `.zip` |
| Arcade | `.zip` only |
| Video | `.mp4`, `.m4v`, `.mkv`, `.avi`, `.mov`, `.webm` |

**Arcade games** are ROM sets named after the machine, for example `pacman.zip` and `galaga.zip`, and the set must be the version the emulator (FinalBurn Neo) expects. A set from a different version will not run. The player shows a friendly title for the common ones (Pac-Man, Ms. Pac-Man, Galaga, Galaxian, Donkey Kong, Dig Dug, Xevious and a few more) and the file name for the rest.

You can also copy files in with `scp`, for example `scp -r mario.nes playbox@playbox.local:playbox-games/nes/`. The player lists what is in those folders each time you open the TV menu.

## Videos from your Jellyfin server

If you have a [Jellyfin](https://jellyfin.org) server, the player can copy films and episodes from it, and the server converts each one to something the player plays well. On the setup page: **Manage media**, then **Video**, then the **Jellyfin** card.

1. **Log in.** Type the server's address (for example `http://192.168.1.20:8096`) and a Jellyfin username and password, and press **Log In Player**, as for Audiobookshelf.
2. **Choose a video.** Open a library, a show and a season, or search. Each video shows how much room it needs at most.
3. **Download.** Videos come in one at a time, and the rest wait. You can go on using the page or close it. A film usually takes 10 to 20 minutes, depending on the server and the Wi-Fi.

A finished video is an ordinary one: it is in the TV menu, and **Play now**, **Make card**, **Rename** and **Remove** work as for an uploaded file. It plays without Wi-Fi. Films are stored as `Title (1999).mp4`, episodes as `Show/S01E02 Title.mp4`. A file of the same name is never replaced.

**Use a Jellyfin user made for the player**, not an administrator, with only the libraries the children may see. The setup page has no password, so anyone on your network can look through what that user can see and download it to the player. The password is sent only to your Jellyfin server; the player keeps the token it gets back, and **Sign out** ends it on the server too.

What happens to the video:

- One the player can play as it is (8-bit H.264 up to 1920x1080 and 30 frames a second, not above 10 Mbit/s, with AAC, MP3, AC-3 or E-AC-3 sound, in an MP4, MOV or MKV file) is copied unchanged.
- Anything else (H.265, AV1, 10-bit, HDR, 4K, DTS sound and so on) is converted by the server while it is sent: H.264, at most 1920x1080 and 30 frames a second, stereo AAC, at most about 6 Mbit/s, which is up to 3 GB for an hour of film.
- Jellyfin's **Download** gives only the original file, so the player asks for the video as a stream. That kind of file has no index, and without one every skip took the player 2 to 5 seconds. So the player adds the index at the end (`playbox/mp4_finish.py`), after which a skip takes about a tenth of a second.
- A video that arrives shorter than it should be is thrown away and marked as failed. So is one that would leave less than 1 GB free.

Downloads slow down while something plays, and a new one cannot be started while a game or video is on the TV. Turning the player off, or restarting it, ends the downloads that are waiting or coming in: start them again afterwards.

Not included: subtitles, choosing another sound track (you get the one Jellyfin would play), downloading a whole season at once, and telling Jellyfin what was watched. Checked with Jellyfin 12.4.0.

## Turning games or video off

The setup page's Manage media tab has a switch at the top of each of its **Games** and **Video** sections, **Games on the TV** and **Video on the TV**, for a parent who does not want them used. Switched off, that kind of thing cannot be started from the menu or from an NFC card (the player says "Games are turned off" or "Video is turned off"), a game or video that is running is stopped within a few seconds, and the menu hides it: with both off the **TV** entry disappears from the hold-Select menu altogether. Files can still be added and removed on that tab. Both are on by default.

## Starting a game or a video

1. Hold the Select knob for 3 seconds to open the menu, turn it to **TV** and click.
2. Choose **Games**, **Video** or **Pad** (to pair a controller, see below).
3. For games, choose the system (the list shows only systems that have games, with how many), then the game. For video, choose the video. Turn to browse, click to choose; the first entry of each list is **Back**.
4. The player pauses any audiobook and starts the game or video on the TV. The e-paper shows the title and how to exit. Starting needs a TV connected to the mini-HDMI port; without one the e-paper says "Can't start - No TV found".

Quiet hours apply: nothing starts during a quiet window, and a game or video that is running when a window begins is stopped. When a game or video ends, the player returns to the home screen.

**Unplugging the TV ends it.** While a game or video runs, the player looks at the HDMI port every 4 seconds. When two looks in a row find no TV (4 to 8 seconds after it goes), the game or video is closed the way Start + Select closes it (so a game writes its saves), the e-paper says `TV unplugged` for a few seconds, and the player goes home. Plugging the cable back in does not start it again. A TV that stops answering on the port when it is switched off or put on standby closes it too.

## Starting from an NFC card

A card can start a game or a video too. On the setup page's **Cards** tab, open the **Games** or **Video** sub-tab, tap the card on the reader (or put it in the slot) and its ID fills in by itself, or choose a card you already have from the Card list (no tap needed; **Reassign** next to a card changes what it plays too), pick the title from the list of what is stored, and save. Tapping that card from the home screen starts it, with the same checks as the menu (a TV must be connected, quiet hours apply). See [nfc-cards.md](nfc-cards.md). A card keeps pointing at the same file, by its place inside the games or videos folder, until the file is removed.

## What is closed while a game or video plays

The Pi Zero 2 W has 512 MB of memory, and an emulator or a video player wants most of what is left. When a game or video starts successfully, the player:

- saves where the audiobook was and shuts the audiobook sound engine down (not just paused), so nothing audio-related stays loaded;
- stops the screen from doing anything else: the library, Wi-Fi and Audiobookshelf checks do not run, and the e-paper is only updated when something changes;
- ignores cards and knob turns that are not for the game (the knobs belong to the video controls, or to nothing during a game).

The NFC reader keeps running on purpose: a card sits in the case's slot, and a reader that had been switched off would see it as a new tap the moment the game ended and start it again.

**The setup page stays up** (since 11 December 2026), so the player can be controlled remotely at all times: **Reboot** and **Shut down** on the System tab work during a game or video, and so does the **Stop** button of the banner every tab shows while something plays on the TV ("A video is playing on the TV: ... Stop it"), which ends the game or video and returns the player to the home screen. What the page refuses until the game or video ends is everything heavy, because it would make the video stutter or the game lag: uploading games, videos or audio, downloading a file from the player, starting Audiobookshelf downloads for offline listening (including saving a card for a book) or a clean-up, the Bluetooth tab's pairing, scanning, controller test and button mapping (and its checks of what is paired), and starting something else with Play now. A download that was already running slows to a trickle. The refusals say why in plain words, and the buttons are greyed out on the page while something plays (the page notices when a game or video starts or ends without a reload). Everything light still works: settings, hours, cards, renaming and removing files, Wi-Fi.

To go back to stopping the setup page and its port 80 proxy during a game or video (the old behaviour, which frees tens of megabytes), set `PLAYBOX_TV_STOP_SETUP_PAGE=1` in the display service's environment; it needs the small sudo rule `--with-tv` adds (`/etc/sudoers.d/playbox-tv`), which lets the player's user run only `systemctl stop` and `systemctl start` for those two services. While they are stopped the page cannot be reached (no uploads, no remote shut-down) and a new Wi-Fi hotspot will not start; hold the Select knob to leave TV mode first.

## Games

RetroArch runs the game full screen. About half a second after the picture appears, and again a few seconds later, the TV shows "Exit: hold Start + Select". The e-paper shows the title and "Exit: Start + Select".

**To quit**, press Start and Select together on the controller. If that does not work (no controller, or a pad that does not map them), hold the Select knob for 3 seconds; the e-paper shows "Stopping..." and then "Stopped". That knob hold is only a way out: the knobs do not play games.

Cartridge saves and save states go in `~/.local/state/playbox/tv/saves` and `.../states`. RetroArch's own menu (on the TV, opened from the controller) can do more, such as save states; the player sets it to start every game the same way and never changes your RetroArch settings.

### Controllers

- **A controller switched on after the game has started works too.** RetroArch notices a controller that appears mid-game, but it needs a button profile for it, and until now the player only wrote profiles for the controllers connected when the game began. The player now remembers every controller it has seen (its name, ids, buttons and sticks, in `~/.config/playbox/known-pads.json`, at most 12) and writes a profile for all of them before every game, connected or not, with the button map you made on the setup page if there is one. A controller is remembered when a game starts with it connected, when you pair it, and whenever the Bluetooth tab lists, tests or maps it (so a controller you pair is known before its first game). A controller the player has never seen cannot be set up while a game is running: connect it once before a game, or pair it on the Bluetooth tab (which cannot be done during a game). Forgetting a controller on the Bluetooth tab does not remove it from this list; that is harmless.
- **The left analog stick works the D-pad** in NES, SNES and arcade games (such as Pac-Man, Galaga and Donkey Kong), because their games are played with a D-pad or a joystick, which is the same inputs: the controller's profile binds the four D-pad directions to the stick as well as to the D-pad, and RetroArch's "Analog to Digital Type" is set to the left stick for players 1 to 4. Push the stick about halfway to register a direction. If the stick does nothing in an arcade game, the game's core may be using an analog controller type; in RetroArch's own menu, under Settings, Input, Port 1 Controls, "Analog to Digital Type" can be changed to "Left Analog Forced".
- **Wired:** plug a USB controller into the OTG adapter. RetroArch needs a button profile for each model of controller, and the RetroArch that RetroPie-Setup installs has none (its profile folder is empty), so without help every controller is "not configured" and does nothing. Before every game the player therefore writes a profile for each connected controller from what the controller itself reports (its buttons and axes), in `~/.local/state/playbox/tv/autoconfig`, and tells RetroArch to use that folder. The layout is the SNES one: the bottom button is B, the right one A, the left one Y and the top one X; the D-pad, both sticks, the shoulder buttons and the trigger buttons (or the analogue triggers) work, and Start + Select quit. Xbox-style pads and the 8BitDo Ultimate 2C produce the same numbers as libretro's own profiles; PlayStation and Switch pads swap the left and top buttons, which has not been tried on a real one. The controller must be on and connected when the game starts. To change which button does what, use **Map a controller's buttons** on the setup page's Bluetooth tab (a wizard that asks for each button and saves the answers per controller model), or the **four buttons on the right** switch there to use Xbox letters instead of the Super Nintendo positions; see [setup-page.md](setup-page.md#bluetooth).
- **Bluetooth:** hold the Select knob 3 seconds, choose **TV**, then **Pad**. Put the controller in pairing mode (see its manual; usually a button held until a light flashes), wait while the player searches, turn to the controller and click. Controllers are listed first; if none is recognised the other Bluetooth devices nearby are shown. A paired controller reconnects by itself when you turn it on. Pairing a controller never changes where the sound goes: it is separate from pairing a speaker. Some controllers (some Xbox ones in particular) can need extra setup on the Pi; that has not been tried.
- **Play now:** every game and video on the Manage media tab has a **Play now** button that starts it on the TV exactly as a tap of its NFC card would (it needs the TV on the HDMI port and respects quiet hours and the Games and Video switches). The setup page stays up while it plays (see "What is closed while a game or video plays" above) but refuses to start something else until it ends; the player's screen shows if it could not start (for example "No TV found").
- **From the setup page:** the **Bluetooth** tab does the same from a phone or computer: **Enter pairing mode**, then **Pair** next to the controller. It lists every paired device with its type and lets you **Forget** one, and **Test a controller** walks through each button (A, B, X, Y, shoulder buttons and triggers, Select, Start, D-pad, sticks) and turns it green when the player has seen it, so you can tell whether a controller sends the standard buttons. See [setup-page.md](setup-page.md#bluetooth).

## Videos

Videos play on the TV with their sound over HDMI. Two players can do it, and the player picks one by itself:

- **GStreamer with the Pi's hardware decoder** (`video_gst.py`) plays 8-bit H.264 files, up to 1080p at 30 frames a second, which is what most MP4 and MKV movies are. The picture is decoded by the Pi's video chip, not its processor, so it takes about a tenth of one core instead of nearly all four. This matters on a Pi Zero 2 W: on a 1080p H.264 file, mpv decoded only about 19 frames a second whether it used the hardware decoder or not (24 are needed), while GStreamer played the same file smoothly. The hardware path draws nothing on the picture, so the controls are on the e-paper (below).
- **mpv** plays everything else (H.265 / HEVC, 10-bit, VP9, MPEG-2, 60 frames a second and so on) in software, and is used automatically when GStreamer cannot show the file: it ends or fails before the first picture, no picture appears in 25 seconds, or the hardware decoder is missing. mpv draws the controls on the TV as well. It is much slower: keep to 720p or smaller for anything that is not 8-bit H.264. The log (`~/.local/state/playbox/tv/video.log`) says which player ran and why mpv took over.

`PLAYBOX_VIDEO_ENGINE` in the display service's environment changes the choice: `auto` (the default), `mpv` (never GStreamer) or `gstreamer` (never mpv, so a file it cannot play will not start).

With GStreamer the HDMI sound device is opened once and kept open for the whole video: a second pipeline plays to it all the time (a faint, inaudible tone keeps it from carrying pure silence) and the video's sound is handed to that pipeline. That is why pausing, resuming and jumping do not make the TV drop and re-lock its sound, which took one to 20 seconds when the sound device was stopped on every pause. The sound reaches the TV about a quarter of a second after the player decides on it (the picture is delayed by the same amount to match). `PLAYBOX_VIDEO_KEEPALIVE=0` goes back to the plain sound output. What the player does, second by second, is written to `~/.local/state/playbox/tv/video.log`: if sound ever drops out, send that file (the lines to look at are the "Playing:" ones, whose `|#...|` strip shows the sound the card was given, one character per tenth of a second: `#` sound, `.` silence, a space nothing).

For about five seconds after the picture appears the e-paper says "Turn for menu, hold to exit" (and, with mpv, the TV shows "Turn the Select knob for controls. Hold it to exit.").

**With the knobs:**

| Knob | What it does |
| --- | --- |
| Turn Select | Shows the controls on the e-paper's second line (and on the TV with mpv): Play/Pause, Back 1m, Back 10s, Fwd 10s, Fwd 1m, Stop, the chosen one in brackets, for example `[ Back 10s ]`. The first item says Pause or Play, whichever the click would do. The first turn or click only shows them; after that turning moves the choice. |
| Click Select | Runs the choice. The controls hide after 6 seconds without a knob turn. What it did ("Back 10 s", "Paused") shows on the e-paper's second line for 3 seconds. |
| Turn Volume | Volume in steps of 5 (0 to 100), with "Volume N" on the e-paper. This is the player's video volume; the TV's own volume works too. |
| Click Volume | Mutes or unmutes. Turning Volume while muted unmutes. |
| Hold Select (3 s) | Stops the video and returns to the home screen. |

**With a controller or remote** (Bluetooth or USB):

| Button | What it does |
| --- | --- |
| D-pad or left stick, left and right | Move the choice in the controls |
| D-pad or left stick, up and down | Volume up and down |
| A (the bottom button) | Run the highlighted choice |
| B (the right button) or Start | Play or pause |
| Left and right shoulder buttons | Back and forward 10 seconds |
| Select and Start together, or holding the Mode (Home) button | Stop and exit |

Media remotes work too: Play/Pause, Fast-forward and Rewind (or Next and Previous), Stop, Volume up and down, Mute, the arrow keys and Enter. (A TV remote reaching the Pi over HDMI-CEC would arrive as the same keys, but that has not been tried.)

What plays smoothly: 8-bit H.264 up to 1080p30 through the hardware decoder (tested on a 1080p 24 fps movie: about 11% of one core, a smooth picture). The first real try, a 1080p 10-bit H.265 (HEVC) movie of 4 GB with 5.1 sound, stuttered badly because the Pi Zero 2 W has no hardware decoder for H.265 and 10-bit, and mpv's software decoding reached only about 20 frames a second on 1080p H.264 even with nothing else running. So convert anything else to 8-bit H.264 (the High profile, at most 1080p30) with stereo or 5.1 AAC or AC-3 sound, for example with HandBrake or `ffmpeg -i in.mkv -map 0:v:0 -map 0:a:0 -c:v libx264 -preset slow -crf 20 -vf scale=-2:1080 -pix_fmt yuv420p -profile:v high -level 4.0 -c:a aac -b:a 160k -ac 2 out.mp4` (use `scale=-2:720` for a smaller file). Power and heat were fine in the tests (the throttle flag was 0x0 and the chip stayed under 66 °C).

## Messages on the e-paper

| Message | Meaning |
| --- | --- |
| Can't start - No TV found | Nothing is plugged into the mini-HDMI port, or the TV is off. |
| Can't start - No emulator | RetroArch is not installed (run the installer with `--with-tv`). |
| Can't start - No core for NES / SNES / Arcade | That system's core is not installed. |
| Can't start - Game file missing | The file was removed after the list was loaded. |
| Can't start - Emulator won't start / Can't write settings | The player could not launch it or write its settings file. |
| Game won't start / Video won't start - See the log | It started and stopped at once. The logs are `~/.local/state/playbox/tv/retroarch.log` and `video.log`; the first line of each is the exact command that was run. |
| Quiet time | Quiet hours are on. |
| TV unplugged | The HDMI cable was pulled (or the TV left the port) while a game or video ran, so it was closed. |

Sound goes to the TV through ALSA's `sysdefault:CARD=vc4hdmi` (the card's id is read from `/proc/asound/cards`: `vc4hdmi` on the Zero 2 W, `vc4hdmi0` or `vc4hdmi1` on bigger Pis). The name matters: the HDMI sound device only accepts raw HDMI audio frames, and a `plughw:` name cannot make them, so RetroArch said "Failed to set S16_LE format" and mpv "Can't find appropriate sample format" and both played in silence. The TV needs a moment to wake its sound input when a sound starts, so the first second or so of a game or video can be silent. If the sound still comes from nowhere, list the sound cards with `aplay -l` and the device names with `aplay -L`, then set `PLAYBOX_TV_AUDIO_DEVICE` (for example `sysdefault:CARD=vc4hdmi0`) in the display service's environment. The same service environment takes `PLAYBOX_RETROARCH_PATH` and `PLAYBOX_LIBRETRO_DIR` (where RetroArch and its cores are), and `PLAYBOX_MPV_PATH`, `PLAYBOX_MPV_VO`, `PLAYBOX_MPV_HWDEC` and `PLAYBOX_MPV_ARGS` for mpv.

## Power, heat and security

- Emulating and decoding use far more power than playing an audiobook, and an HDMI picture adds to it. A rough guess is about two hours on the 2500 mAh battery, and the Pi will run warm in the closed case. Neither has been measured.
- The setup page has no password (see the README's Security section), and now it can store files on the player. Anyone on the same network can add or remove games and videos, as they can already change settings.
- While a game runs, RetroArch listens for commands (quit, reset and so on) on UDP port 55355. The player asks it to listen only on the Pi itself, but the RetroArch builds on Bookworm and Trixie ignore that setting and listen on every network interface without a password, so anyone on the network could quit or reset a running game. If that matters, block UDP port 55355 from outside with a firewall rule.

## What is not checked

What has run on a real Pi Zero 2 W with a TV (9 and 10 December 2026): RetroArch started a NES game and mpv played a video, both with a picture; the controller (an 8BitDo Ultimate 2C over Bluetooth) controlled the video menu, but not the game until the profile writer was added; the sound was silent until the HDMI sound device name was corrected; a 1080p 10-bit H.265 video stuttered, and so did a 1080p H.264 one in mpv (about 19 frames a second, in software and with the hardware decoder). The GStreamer pipeline `filesrc ! qtdemux ! h264parse ! v4l2h264dec ! kmssink` with `alsasink` played the same 1080p H.264 file smoothly, with sound, at about 11% of one core, and mpv's zero-copy hardware mode decoded but could not put the frames on the screen (`Failed to commit atomic request (-22)`). A NES game then ran with the controller profile and the controller worked in it (with some input lag, which may be the TV).

Not yet checked: closing on an unplugged cable, and how quickly the Pi notices it; the GStreamer video player (`video_gst.py`) as the player's own program, with the knob controls and the e-paper menu (it was written after the pipeline test and has only been run against stand-ins for GStreamer); seeking in it; the fallback to mpv on a file the hardware decoder cannot play; the exit message appearing on the TV; Bluetooth controllers of other brands; HDMI-CEC remotes; battery life and heat while a video plays. Most of the player's code was tested against stand-ins for RetroArch, mpv, GStreamer and the controllers.
