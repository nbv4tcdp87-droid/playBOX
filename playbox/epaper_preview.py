"""Draw the player's screens as the e-paper shows them, into PNG files: no display or Raspberry Pi needed.

    python3 -m playbox.epaper_preview OUTPUT_FOLDER [--scale 3]

The pictures are exactly what is sent to the panel (pure black and white, 250 x 122); `--scale` only enlarges them.
On a computer without the DejaVu fonts the player uses on the Raspberry Pi, point PLAYBOX_FONT_PATH at a bold font file.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from .appliance_io import StatusIcons
from .epaper import (
    FINAL_BATTERY_FRAME,
    FINAL_LOW_BATTERY_FRAME,
    FINAL_POWER_OFF_FRAME,
    LOW_BATTERY_OFF_FRAME,
    PANEL_HEIGHT,
    PANEL_WIDTH,
    EpaperDisplay,
    threshold_picture,
)
from .rotary_ui import (
    BluetoothDevicesFrame,
    DisplayFrame,
    HomeFrame,
    PlayingFrame,
    MenuFrame,
    PasswordFrame,
    ResumeChoiceFrame,
    ScreenSaverFrame,
    SleepConfirmFrame,
    SplashFrame,
    StartupResumeFrame,
    TvListFrame,
    TwoLineFrame,
    VolumeFrame,
    WifiSetupFrame,
)
from .wifi import SETUP_HOTSPOT_SSID, SETUP_HOTSPOT_URL


class NoPanel:
    """Stands in for the controller: nothing is drawn anywhere but in the pictures."""

    def init(self) -> None: ...
    def show_base(self, buffer: bytes) -> None: ...
    def show_partial(self, buffer: bytes) -> None: ...
    def sleep(self) -> None: ...
    def close(self) -> None: ...


def sample_cover(folder: Path, name: str, size: tuple[int, int], text: str) -> str:
    """A made-up book cover (a sun over hills with a title), put through the same steps as a real one, as a file in `folder`."""
    import io

    from PIL import Image, ImageDraw, ImageFont

    from .cover_art import render_cover

    image = Image.new("RGB", size, (231, 200, 120))
    draw = ImageDraw.Draw(image)
    width, height = size
    for row in range(height):  # a sky that darkens downwards
        shade = int(235 - 110 * row / height)
        draw.line((0, row, width, row), fill=(shade, shade - 20, shade - 70))
    draw.ellipse((width * 0.55, height * 0.18, width * 0.85, height * 0.18 + width * 0.3), fill=(250, 245, 215))
    draw.polygon([(0, height), (0, height * 0.7), (width * 0.35, height * 0.5), (width * 0.7, height * 0.75), (width, height * 0.6), (width, height)], fill=(40, 60, 50))
    font = ImageFont.load_default(size=max(14, width // 7))
    draw.text((width * 0.08, height * 0.04), text, fill=(30, 20, 10), font=font)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    picture = render_cover(buffer.getvalue())
    path = folder / f"sample-cover-{name}.png"
    picture.save(path, "PNG")
    return str(path)


def sample_screens(folder: Path | None = None) -> list[tuple[str, DisplayFrame, StatusIcons]]:
    battery = StatusIcons(battery_visible=True, battery_percent=62)
    both = StatusIcons(battery_visible=True, battery_percent=18, offline=True)
    plugged_in = StatusIcons(battery_visible=True, plugged_in=True)
    none = StatusIcons()
    playing = ("Home", "Prev", "Pause", "Next")
    return [
        ("splash", SplashFrame("playBOX"), none),
        ("home-short", HomeFrame("The Hobbit", "J.R.R. Tolkien"), battery),
        ("home-series", HomeFrame("The Lord of the Rings: The Two Towers", "J.R.R. Tolkien", series_position="Book 2"), battery),
        ("home-long", HomeFrame("The Lion, the Witch and the Wardrobe: A Story from the Chronicles of Narnia", "C. S. Lewis"), none),
        ("home-long-series", HomeFrame("The Lord of the Rings: The Return of the King, with Appendices", "J.R.R. Tolkien", series_position="3/3"), battery),
        ("home-long-title-and-author", HomeFrame("The History of Middle-earth: Morgoth's Ring", "J.R.R. Tolkien and Christopher Tolkien", series_position="10/12"), battery),
        ("home-very-long", HomeFrame("The Complete Chronicles of Narnia: The Magician's Nephew, The Lion, the Witch and the Wardrobe, The Horse and His Boy, Prince Caspian and the Voyage of the Dawn Treader", "C. S. Lewis"), none),
        ("home-letter", HomeFrame("The Silver Chair", "C. S. Lewis", section_letter="S", section_letter_fill=200), none),
        ("home-podcast", HomeFrame("Wow in the World", "", is_podcast=True), both),
        ("home-muted-bluetooth", HomeFrame("Prince Caspian", "C. S. Lewis", muted=True, bluetooth_connected=True), battery),
        ("playing", PlayingFrame("Chapter 7: A Day with the Beavers", "-3:42:10", playing, 2), battery),
        ("playing-long", PlayingFrame("Chapter 12: The Rise and Wonderful Adventures of Farmer Giles, Lord of Tame and Hero of Ham", "-0:41", playing, 3, muted=True), both),
        ("playing-chapters", PlayingFrame("Chapter 7: A Day with the Beavers", "-3:42:10", playing, 2, chapter_number=7, chapter_total=17, book_title="The Lion, the Witch and the Wardrobe"), battery),
        ("playing-chapters-number-only", PlayingFrame("Chapter 7", "-3:42:10", playing, 2, chapter_number=7, chapter_total=17, book_title="The Hobbit"), battery),
        ("playing-chapters-long", PlayingFrame("07 - The Rise and Wonderful Adventures of Farmer Giles, Lord of Tame and Hero of Ham", "-0:41", playing, 3, muted=True, chapter_number=7, chapter_total=17, book_title="Farmer Giles of Ham"), both),
    ] + (cover_screens(folder, playing, battery, both) if folder is not None else []) + [
        ("volume", VolumeFrame(65), none),
        ("volume-muted", VolumeFrame(65, muted=True), none),
        ("sleep-confirm", SleepConfirmFrame(24), none),
        ("resume-choice", ResumeChoiceFrame("Prince Caspian", 0, ("Continue", "Start over")), battery),
        ("startup-resume", StartupResumeFrame("The Hobbit"), none),
        ("menu", MenuFrame("Albums and playlists", ("Back", "Music", "TV", "Settings")), battery),
        ("menu-plain", MenuFrame("Bluetooth and quiet hours", ("Back", "Settings")), battery),
        ("settings", MenuFrame("Bluetooth on", ("Back", "Disable", "Pair", "Devices", "Quiet hours"), 2), battery),
        ("settings-quiet-hours", MenuFrame("Quiet hours off", ("Back", "Enable", "Unpair", "Devices", "Quiet hours"), 4, muted=True, bluetooth_connected=True), both),
        ("paired-devices", TvListFrame("8BitDo Pro 2", 1, 3, title="Connected now"), battery),
        ("paired-devices-none", TwoLineFrame("Paired devices", "None yet"), battery),
        ("forget-device", MenuFrame("Forget Bose SoundLink Wireless Mobile speaker?", ("Cancel", "Forget"), 0), battery),
        ("forgot-device", TwoLineFrame("Forgotten", "Bose SoundLink Wireless Mobile speaker"), battery),
        ("password-first", PasswordFrame(0, "0"), battery),
        ("password-third", PasswordFrame(2, "7"), battery),
        ("password-back", PasswordFrame(1, "Back"), battery),
        ("password-none", TwoLineFrame("No password yet", "Choose one on the setup page"), battery),
        ("password-wrong", TwoLineFrame("Wrong password", "Nothing was changed"), battery),
        ("password-wait", TwoLineFrame("Too many tries", "Wait 5 minutes"), battery),
        ("quiet-hours-on", TwoLineFrame("Quiet hours on", "Next at Wed 8:00 PM"), battery),
        ("quiet-hours-off", TwoLineFrame("Quiet hours off", "Playback is allowed"), battery),
        ("bluetooth-devices", BluetoothDevicesFrame("JBL Flip 6", 0, 3), none),
        ("wifi-setup", WifiSetupFrame(SETUP_HOTSPOT_SSID, SETUP_HOTSPOT_URL), none),
        ("tv-menu", MenuFrame("Games and video", ("Back", "Games", "Video", "Pad")), battery),
        ("tv-systems", TvListFrame("NES (12)", 1, 4, title="Games"), battery),
        ("tv-game-list", TvListFrame("Super Mario Bros. 3", 3, 9, title="NES"), battery),
        ("tv-game-list-long", TvListFrame("The Legend of Zelda: A Link to the Past - Four Swords Anniversary Edition", 2, 9, title="SNES"), none),
        ("music-menu", MenuFrame("Music", ("Back", "Playlists", "Artists", "Albums")), battery),
        ("music-letters", TvListFrame("B (17)", 2, 21, title="Albums"), battery),
        ("music-album-long", TvListFrame("Poems and Songs of Middle Earth: The Road Goes Ever On - J.R.R. Tolkien", 4, 18, title="Albums: P"), battery),
        ("music-play", MenuFrame("Poems and Songs of Middle Earth: The Road Goes Ever On - J.R.R. Tolkien", ("Back", "Play", "Shuffle")), battery),
        ("music-looking", TwoLineFrame("Playlists", "Looking..."), battery),
        ("music-loading", TwoLineFrame("Getting the music", "ready..."), battery),
        ("music-playing", PlayingFrame("The Road Goes Ever On - J.R.R. Tolkien", "-2:41", playing, 2, chapter_number=4, chapter_total=12, book_title="Bedtime Songs"), battery),
        ("tv-none", TwoLineFrame("No games yet", "Add them on the setup page"), none),
        ("tv-playing-game", TwoLineFrame("Playing on TV", "Exit: Start + Select"), battery),
        ("tv-video", TwoLineFrame("Big Buck Bunny", "Paused"), both),
        ("tv-no-tv", TwoLineFrame("Can't start", "No TV found"), none),
        ("message", TwoLineFrame("Grabbing that book", "from the shelf..."), battery),
        ("message-long", TwoLineFrame("Can't reach the server", "That book is not stored on this player"), both),
        ("home-plugged-in", HomeFrame("The Hobbit", "J.R.R. Tolkien"), plugged_in),
        ("battery-low", TwoLineFrame("Battery low", "12% - please charge"), both),
        ("shutting-down", TwoLineFrame("Shutting down", "Please wait..."), none),
        ("powered-off", FINAL_POWER_OFF_FRAME, none),
        ("battery-low-off", LOW_BATTERY_OFF_FRAME, none),
        ("battery-low-off-final", FINAL_LOW_BATTERY_FRAME, none),
        ("battery-empty", TwoLineFrame("Battery empty", "Shutting down..."), none),
        ("battery-empty-final", FINAL_BATTERY_FRAME, none),
        ("clock", ScreenSaverFrame(0, mode="clock", clock_text="7:42 PM"), none),
        ("screen-saver", ScreenSaverFrame(0), none),
    ]


def cover_screens(folder: Path, playing: tuple[str, ...], battery: StatusIcons, both: StatusIcons) -> list[tuple[str, DisplayFrame, StatusIcons]]:
    portrait = sample_cover(folder, "portrait", (400, 600), "The Hobbit")
    square = sample_cover(folder, "square", (500, 500), "Prince\nCaspian")
    wide = sample_cover(folder, "wide", (600, 400), "Farmer Giles")
    return [
        ("playing-cover-portrait", PlayingFrame("Chapter 7: A Day with the Beavers", "-3:42:10", playing, 2, chapter_number=7, chapter_total=17, cover_path=portrait, book_title="The Lion, the Witch and the Wardrobe"), battery),
        ("playing-cover-square", PlayingFrame("Chapter 3: The Dwarf", "-5:10", playing, 2, chapter_number=3, chapter_total=15, cover_path=square, book_title="Prince Caspian"), battery),
        ("playing-cover-wide-long", PlayingFrame("Chapter 12: The Rise and Wonderful Adventures of Farmer Giles, Lord of Tame and Hero of Ham", "-0:41", playing, 3, muted=True, bluetooth_connected=True, chapter_number=12, chapter_total=20, cover_path=wide, book_title="Tales from the Perilous Realm: Farmer Giles of Ham"), both),
        ("playing-cover-number-only", PlayingFrame("Chapter 3", "-1:23:45", playing, 1, chapter_number=3, chapter_total=12, cover_path=portrait, book_title="The Hobbit, or There and Back Again"), battery),
        ("playing-cover-one-chapter", PlayingFrame("Leaf by Niggle", "-12:30", playing, 2, cover_path=square), battery),
        ("playing-cover-long-book-short-chapter", PlayingFrame("A Day with the Beavers", "-3:42:10", playing, 2, chapter_number=7, chapter_total=17, cover_path=portrait, book_title="The Chronicles of Narnia Collection: Books 1-7"), battery),
        ("playing-cover-long-book-long-chapter", PlayingFrame("Chapter 7: The Hobbit Who Lived Under the Hill and Other Strange Happenings", "-3:42:10", playing, 2, chapter_number=7, chapter_total=17, cover_path=portrait, bluetooth_connected=True, book_title="The Lord of the Rings: The Two Towers"), both),
        ("playing-cover-short-both", PlayingFrame("Chapter 3: Tea", "-8:01", playing, 0, chapter_number=3, chapter_total=9, cover_path=square, book_title="Mr. Bliss"), battery),
    ]


def main() -> None:
    from PIL import Image, ImageDraw, ImageFont

    parser = argparse.ArgumentParser(description="Draw the player's screens as the e-paper shows them.")
    parser.add_argument("output", type=Path)
    parser.add_argument("--scale", type=int, default=3)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    display = EpaperDisplay(NoPanel(), start_worker=False)
    screens = sample_screens(args.output)
    scale = max(1, args.scale)
    columns = 3
    cell_w, cell_h = PANEL_WIDTH * scale + 20, PANEL_HEIGHT * scale + 40
    rows = (len(screens) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * cell_w, rows * cell_h), (200, 200, 200))
    caption_font = ImageFont.load_default()
    for index, (name, frame, icons) in enumerate(screens):
        picture = threshold_picture(display.render_frame(frame, icons))
        picture.save(args.output / f"{name}.png")
        big = picture.convert("RGB").resize((PANEL_WIDTH * scale, PANEL_HEIGHT * scale), Image.NEAREST)
        x, y = (index % columns) * cell_w + 10, (index // columns) * cell_h + 28
        ImageDraw.Draw(sheet).text((x, y - 18), name, fill=(0, 0, 0), font=caption_font)
        sheet.paste(big, (x, y))
        print(name)
    sheet.save(args.output / "contact-sheet.png")
    print(f"wrote {len(screens)} screens and contact-sheet.png to {args.output}")


if __name__ == "__main__":
    main()
