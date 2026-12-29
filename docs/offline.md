# Offline listening

Audio stored on the player plays with no Wi-Fi: away from home, on a battery, or when the network is down. There are three kinds of stored audio:

- **Downloaded Audiobookshelf books.** Copied from your server onto the player.
- **Preloaded files.** Audio you copy into `~/playbox-media` yourself. A folder of audio files is one book, played in file-name order; an audio file directly in `~/playbox-media` is a book of its own.
- **Music from your Navidrome server.** Albums and playlists copied onto the player. They are in the player's Music menu, not in the library: see [music.md](music.md). The rest of this page is about books.

## Putting audio on the player

1. **Manage media tab** on the setup page (choose **Audiobooks**): press **Download** next to a book (the player needs Wi-Fi and your server for this). Downloads run one at a time in the background; the page refreshes while one is running. **Remove** deletes a stored book.
2. **NFC cards:** saving an Audiobookshelf card on the Cards tab starts that book's download, so the card works offline straight away.
3. **Copy files** into `~/playbox-media`, for example `scp -r Bedtime playbox@playbox.local:playbox-media/`.

The Audiobooks section of Manage media shows the free space on the player and lists the preloaded audio in `~/playbox-media`, where each file or folder can be renamed, downloaded to your computer or removed (renaming keeps the NFC cards that play it and where you stopped). Downloads are refused while less than 1.5 GB is free, so check there is room for the book first. Downloaded books live in `~/playbox-media/.abs-downloads/`.

A book renamed on your Audiobookshelf server takes the new name on the player within about a minute, including its downloaded copy and the NFC cards named after it. A card you gave your own name keeps it.

### A book with a new ID

Audiobookshelf gives a book a new ID when its library is removed and added again, or its folder moves. The copy on the player is then marked **No longer on your server**. It still plays. When you download the book again, or save a card for it, the player uses the files it already has, moves the old copy's cards and your place to the new ID, and removes the old entry. The title and the audio files have to be unchanged; otherwise the book is downloaded in full and the old copy stays until you remove it.

## Making room automatically

On the **System** tab, **Free up space automatically** (off by default) deletes the downloaded copy of books you have listened to all the way through when free space drops below 2, 3, 5 or 10 GB (your choice), or when a download or upload needs room. It removes the oldest finished book first and stops as soon as there is enough. The books stay on your Audiobookshelf server. Books that an NFC card plays are kept, because the card would need Wi-Fi to play a removed book, and so is the book that is playing. **Clean up now** removes everything eligible on request, whether or not the switch is on.

## What the library shows

| Wi-Fi | The library offers |
| --- | --- |
| Connected | everything your server lists, podcasts, downloaded books, and preloaded files |
| Not connected | downloaded books and preloaded files only |

When the player is offline and has something stored, it shows the library as usual with a small "no Wi-Fi" icon in the top-right corner, instead of the Wi-Fi setup screen. With nothing stored it still shows the Wi-Fi setup screen. Right after power-up it waits briefly for Wi-Fi before deciding it is offline. Playing anything stored needs no network at all, including picking it with the knob, tapping its card, or resuming after a power-off.

A downloaded book plays from the player even when Wi-Fi is available, which saves bandwidth and battery. Podcasts always need Wi-Fi.

## Where you stopped

The player remembers where listening stopped on the player itself, so it works with no network and survives a power-off. For downloaded books it also sends the place to Audiobookshelf whenever the server can be reached.

Listening done while the server could not be reached is sent as soon as it can be (the player checks about every 30 seconds while it has Wi-Fi). If the server has a more recent record for that book, because it was listened to somewhere else in the meantime, the server's record is kept instead.

When the library shows a downloaded book, the player's own record is used while the server has not received it yet, or if it is newer than the list the server last gave; otherwise the server's is. An item that was listened to all the way through starts over the next time; choosing **Start over** always begins at the beginning. NFC cards share their place with the library entry for the same audio.

## Away from home

The player starts its own `playBOX-Setup` hotspot when it cannot find a saved Wi-Fi network (that is how you set it up in the first place); offline listening works while it does. If you want the player to have a connection on the road, save your phone's hotspot as a Wi-Fi network on the Setup tab at home, and use a 2.4 GHz hotspot because the Pi Zero 2 W cannot use 5 GHz. A connection also gives it the right time, which quiet hours rely on.

## Limits

- The cover on the playing screen comes from a picture file in the book's folder or from the picture inside the audio files, so those work offline. A cover from the Audiobookshelf server is kept after the first time the book is played while online; a downloaded book that was never played online shows its embedded picture, or none.
- The first time a preloaded folder is played, the player measures the length of each file, so a folder with dozens of files can take a moment to start. It remembers the lengths (until a file changes), so later starts are quick.
- A book that is not stored cannot be played offline; trying shows "Can't reach the server".
- Downloading needs the server to be reachable, and a book is checked complete only once all its files have arrived, so an interrupted download is started again from the beginning.
- Downloading is checked against the size the server announces, and one download of a given book runs at a time. A second attempt from the setup page's own buttons is refused until the first finishes, but an NFC card (or "Play now") tapped while its book is still downloading waits for that download, with "Grabbing that book from the shelf..." on the screen, and plays the book when it is stored (it waits for up to 30 minutes; if the other download fails, the tap downloads the book itself).
- If the same book is listened to on another device while this player is offline, the more recent record wins when the player reconnects.
