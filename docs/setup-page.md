# The setup page

The setup page is the player's web page (`http://playbox.local`, or the address shown on the player's screen). It has no password and belongs on a trusted home network only (see the [security policy](../SECURITY.md)). It is organised in tabs:

| Tab | What is on it |
| --- | --- |
| **Overview** | Wi-Fi, Audiobookshelf, Bluetooth and quiet-hours status, and what is playing now, with play, pause and volume. |
| **Parental controls** | **Maximum volume**, quiet hours, and the password that switches quiet hours on and off at the player (see [quiet-hours.md](quiet-hours.md)). |
| **Cards** | NFC cards and what each one plays, in sub-tabs for Audiobooks, Music, Games and Video, with a **Reassign** button on every card so what it plays can be changed without tapping it. See [nfc-cards.md](nfc-cards.md#the-cards-tab). |
| **Manage media** | Audiobooks, music, games, video and podcasts, one at a time (see below). The Audiobooks part also holds the listening settings: control knob click sound, spoken navigation, library order, screen saver and the sleep timer. |
| **Bluetooth** | Paired devices, pairing mode, the controller test and the button-mapping wizard (see below). |
| **System** | Wi-Fi, reboot, shut down, restore defaults, the battery settings and **Free up space automatically**. |

The page's header is the playBOX logo, and the browser tab uses the cube as its icon. The pictures are in `playbox/assets/`.

When the player is not on a Wi-Fi network (for example the first time, on its own `playBOX-Setup` hotspot), the page opens on **System**, where the Wi-Fi form is.

## Manage media

Choose **Audiobooks**, **Music**, **Games** or **Video** at the top; only that kind of media is shown, and the choice is remembered. Each item can be renamed, removed or downloaded, with these meanings:

| | Rename | Remove | Download |
| --- | --- | --- | --- |
| **Audiobookshelf books** | Not here: books are named on your Audiobookshelf server. | Deletes the copy stored on the player. The book stays on the server. | Copies the book onto the player so it plays without Wi-Fi (see [offline.md](offline.md)). |
| **Preloaded audio** (files and folders in `~/playbox-media`) | Renames the file or folder; the extension is kept, and NFC cards that play it and where you stopped follow the new name. | Deletes the file, or the files of a folder (folders inside it are left alone). | Sends the file to your computer, or a zip for a folder. |
| **Music** | Not here: albums and playlists are named on your Navidrome server. | Deletes the copy stored on the player, except songs that another album or playlist on the player also has. | Copies the album or playlist onto the player so it plays without Wi-Fi (see [music.md](music.md)). |
| **Games** and **Video** | Renames the file; the extension is kept and NFC cards follow it. Arcade games cannot be renamed because the emulator finds them by file name. | Deletes the file. | Sends the file to your computer. |

Remove always asks first, and the row says which NFC card uses an item, so you know what will stop working. Games and video can be uploaded from the same section (see [tv-mode.md](tv-mode.md)). The Audiobooks section also holds the Audiobookshelf login and the Listening settings card (there is no separate Listening settings tab).

Also on every item and list:

- **While a game or video plays on the TV** every tab shows a yellow notice at the top ("A video is playing on the TV: ...") with a **Stop it** button, which ends the game or video and returns the player to its home screen. The page stays up the whole time, so **Reboot** and **Shut down** on the System tab always work. To keep the video smooth and the game responsive, the page refuses the heavy jobs until it ends: uploads, **Download** from the player, **Play now** (stop the current one first), downloads from Audiobookshelf, Navidrome and Jellyfin, and **Clean up now**, and everything on the Bluetooth tab that pairs, scans, tests or maps a controller. Those buttons are greyed out (the page notices when something starts or ends without a reload) and the player refuses them even from a page that was loaded earlier. Settings, hours, cards, renaming and removing files, and Wi-Fi work as usual. See [tv-mode.md](tv-mode.md#what-is-closed-while-a-game-or-video-plays).
- **Storage bar** at the top of the tab: how much of the player's storage is audio, music, games, video, the system and free.
- **Search, sort and select several:** each list has a search box (it filters as you type), a sort menu (name, largest first, newest first) and tick boxes with **Select all shown** and **Remove selected**, which asks once for the whole selection. Selecting only counts what is on screen, so a search never removes something you cannot see.
- **Play now** starts the item on the player right away, as if its NFC card had been tapped: audio, books and music through the speaker, games and video on the TV (it needs a TV on the HDMI port). The same rules apply as for a card: quiet hours, and the Games and Video switches. The page says "Sent to the player"; what happens next shows on the player's screen.
- **Make card** opens the Cards tab on the right sub-tab with the card form already filled in for that item. Tap the card on the reader and its ID fills in by itself (the NFC reader must be on), or choose a card you already have from the Card list to give it this item without tapping it; then press Save card.

**Add audio** (Audiobooks) sends audio files from your phone or computer to the player: leave the folder empty to add each file as a book of its own, or type a folder name to put the files of one audiobook together (the player treats a folder as one book and plays its files in name order, so number them 01, 02, 03). One file can be up to 2 GB, and an upload is refused if it would leave less than 1 GB free.

**Navidrome** (Music) signs the player in to your own Navidrome server, for the player's Music menu and to copy albums and playlists from it. See [music.md](music.md).

**Jellyfin** (Video) signs the player in to your own Jellyfin server and copies films and episodes from it, converted on the way if the player could not play them as they are. See [tv-mode.md](tv-mode.md#videos-from-your-jellyfin-server).

**Free up space automatically** (on the System tab, off by default): when free space drops below the amount you choose (2, 3, 5 or 10 GB), or a download or upload needs room, the player deletes the downloaded copies of books you have listened to all the way through, oldest first. The books stay on your Audiobookshelf server. Books that an NFC card plays are kept (a card would need Wi-Fi to play a removed book), and so is the book playing now. The card shows what could be removed right now, and **Clean up now** does it on request, whether or not the switch is on.

## Bluetooth

- **Paired devices** lists every device paired with the player with its name, its type (speaker or headphones, game controller, keyboard, mouse, phone or other) and whether it is connected. **Forget** unpairs it, after asking. The player shows the same list: hold the Select knob, then **Settings** and **Devices**.
- **Pair a new device** (pairing mode): put the device into its own pairing mode, press **Enter pairing mode**, and the player looks for 75 seconds and lists each device a second or two after it hears it. New controllers show up in seconds; headphones and speakers can take half a minute or more, so leave them in pairing mode until they are listed. You do not have to wait for the search to end: press **Pair** next to the one you want and wait: the player keeps a pairing helper running during the search and for a short time after, and the page only says "paired" once the pairing is really stored (a controller can take a few seconds to finish). If it says the device "connected but did not finish pairing", put it back in pairing mode and try again. AirPods that belong to an Apple account are listed as "AirPods - Find My"; that is the right entry. Headphones and speakers get the sound a few seconds after they connect, now and every time they are switched on again; when they disconnect, the book pauses and the sound is back on the built-in speaker. Pairing a game controller never changes where the player's sound comes out. What each step did is in the setup service's log: `journalctl -u playbox-setup.service | grep -v "GET /bluetooth"`.
- **Test a controller** is a guided test for game controllers. It asks for each button in turn and turns it green when it has been seen: the four face buttons, the shoulder buttons and triggers, Select, Start, the D-pad and the sticks. It shows what the controller itself sends. If a button is green here but does the wrong thing in a game, change it with the mapping wizard below. The test needs `python3-evdev`, which the installer adds with `--with-tv`.
- **Map a controller's buttons** lets you choose which button does what in games. Before every game the player writes RetroArch a button profile for each connected controller, worked out automatically from what the controller reports and laid out like a Super Nintendo pad (bottom button = B, right = A, left = Y, top = X). To choose your own, pick the controller and press **Start mapping**: the page asks for each RetroPad control in turn (the D-pad directions, B, A, Y, X, L, R, Select, Start, then the triggers, the stick clicks and the sticks) and you press the button you want for it. A button already used for another control is refused with a note, a D-pad direction has to be the one asked for, and the optional controls (everything except the D-pad, B, A, Select and Start) can be skipped. **Back** takes the last answer back, **Finish now** appears once the required ones are done, and nothing is used until you press **Save this map** (it stops by itself after two minutes without an answer). The map is kept for that model of controller in `~/.config/playbox/pad-maps.json` and used in every game from then on; **Use automatic mapping** under *Maps you made* goes back. Start and Select together always quit a game, so the wizard insists on both.
- **The four buttons on the right** applies to every controller that has no map of its own: *Super Nintendo positions* (the default) or *Xbox letters* (bottom = A, right = B, left = X, top = Y). It takes effect at the next game.
