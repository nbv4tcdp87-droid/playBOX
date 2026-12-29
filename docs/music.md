# Music from your Navidrome server

If you have a [Navidrome](https://www.navidrome.org) server, the player can play its playlists and albums, and keep copies of them for when it has no Wi-Fi. It uses the Subsonic API, which Navidrome offers by itself, so there is nothing to switch on.

## Signing in

On the setup page, open **Manage media**, choose **Music**, type the server's address (for example `http://192.168.1.20:4533`) and a Navidrome username and password, and press **Log In Player**, as for Audiobookshelf.

- **Use a Navidrome user made for the player**, not an administrator. The setup page has no password, so anyone on your network can look through what that user can see and copy it to the player. Playlists belong to a user in Navidrome: the player sees the ones that user made and the ones marked public.
- The player stores a code made from the password, never the password itself, and sends that code with each request. The code stops working when the password is changed; then sign out and sign in again.

## Playing music

Hold the Select knob for 3 seconds and choose **Music**. It is there when the player is signed in, or has music stored on it.

- **Playlists**, **Artists** and **Albums** list what the server has. Turn to browse, click to open. More than 24 entries are first shown by letter ("B (17)"), leaving out a "The" in front.
- An album or playlist offers **Play** and **Shuffle**.
- The first entry of every list is **Back**; holding the Select knob leaves the menu at once.

While music plays, the screen shows the album or playlist, the song's number, its name, and the time left in that song. **Prev** and **Next** go from song to song. The maximum volume and quiet hours count as they do for books. After a pause or a restart, music goes on exactly where it was; a book goes back a few seconds.

Without Wi-Fi, or when the server is off, the menu lists what is stored on the player.

## Copying music onto the player

**Manage media**, **Music**: look through the server, or search it, and press **Download** next to an album or playlist. Downloads run one at a time. When one is done:

- it is under **Music on the player**, where it can be started (**Play now**), given an NFC card (**Make card**) or removed;
- the player uses the stored copy also when it is online;
- a song that is in several albums or playlists is stored once, and goes when the last of them is removed;
- a playlist that has changed on the server since gets an **Update** button, which fetches only the new songs.

Songs up to 330 kbit/s in a format the player can play (MP3, AAC, Ogg, Opus) are copied as they are. The server converts others, such as lossless music, to MP3 at 192 kbit/s, which needs `ffmpeg` on the server (Navidrome's own Docker image has it). An hour takes about 90 MB. Each song is checked for its full length before it is kept; if a download fails part way, **Retry** goes on from the songs that arrived.

Music is stored in `~/playbox-media/.music/`. **Free up space automatically** never removes it.

## Good to know

- A song that is not on the player is streamed. Those the player can play are sent as they are, lossless ones included; the rest are converted by the server while they play. A song converted that way cannot be started in the middle, so after a restart it begins again.
- The player does not tell Navidrome what was played: no play counts and no "now playing".
- Not included: single songs outside an album or playlist, favourites, ratings, genres, radio and changing playlists.
