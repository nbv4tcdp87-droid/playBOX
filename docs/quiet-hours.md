# Quiet hours

Quiet hours stop playback during times you choose, with a separate setting for each day. For example, no playback between 8:00 PM and 5:00 AM Sunday through Thursday.

## Setting them up

1. Open the setup page (`http://playbox.local`) and choose the **Parental controls** tab.
2. Tick **Enforce quiet hours**.
3. Tick each day that should have a quiet time and set its start and end. New days start at 8:00 PM to 5:00 AM, so the example above is just ticking Sunday through Thursday.
4. Press **Save Hours**. The line at the top of the card says whether playback is allowed right now and when quiet time next starts or ends.

Unticking **Enforce quiet hours** switches the schedule off without losing the per-day settings, so it also works as an override when you need the player at an unusual time.

## How a quiet time is read

- A quiet time **belongs to the day it starts**. Sunday 8:00 PM to 5:00 AM covers Sunday night through Monday at 5:00 AM. Friday and Saturday nights are unaffected when only Sunday to Thursday are ticked, and Sunday's early morning is allowed because it follows Saturday night.
- If the end is earlier than the start, the quiet time runs past midnight into the next day. If the end is later, it stays within the day (for example 12:00 PM to 1:00 PM for a lunchtime break).
- The same start and end time block the whole 24 hours starting at that time.
- Quiet times that touch or overlap (for example two all-day days in a row) are treated as one stretch.

## What happens during quiet time

- Playback that is running **pauses** when quiet time begins, and the display shows "Quiet time" and when playing is allowed again.
- Starting or resuming playback is refused from every route: the select knob, the volume knob's unmute, the web page's Play button, the "still listening" prompt, and NFC cards (a card tapped during quiet time does not start a download either). The display explains why.
- Playback does **not** restart by itself when quiet time ends. Press play or tap a card.
- The boot chime, knob click sounds, and spoken navigation are also silent, so a reboot at 3:00 AM stays quiet.
- Browsing the library and the setup page keep working.

## The clock

Quiet hours follow the player's own clock and time zone. The Raspberry Pi has no battery-backed clock; it sets the time from the network after it connects, so a player that starts without Wi-Fi may briefly have the wrong time. The Parental controls tab shows the time the player thinks it is. If the time zone is wrong, set it on the player:

```bash
sudo raspi-config
```

then choose Localisation Options, then Timezone.
