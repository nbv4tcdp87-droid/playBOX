# Running on a battery

playBOX can run from a battery and shut itself down cleanly before the battery runs out. There are four ways to power it; each needs different amounts of setup.

| Power | Needs | The player can show the charge | Shuts down by itself when empty |
| --- | --- | --- | --- |
| USB power bank | nothing | no | no |
| LiPo battery with a low-battery signal (what the v7 case and the parts list are built for) | a charger and boost board with a low-battery pin (the PowerBoost 1000C), one diode and one spare GPIO wire | only when low | yes |
| LiPo battery with a fuel gauge (optional) | a gauge board on I2C | yes, as a percentage | yes |
| LiPo battery on an all-in-one power board (planned for the next version) | a Witty Pi 4 L3V7, see [witty-pi-wiring.md](witty-pi-wiring.md) | roughly | yes, and a power-off really cuts the power |

The second row, a LiPo and a PowerBoost 1000C with the low-battery signal, **is built and works**: in a run-down test the player ran for about 13 hours, mostly idle with some loud playback, then shut itself down cleanly. The fuel gauge and the Witty Pi are **not tested on real hardware yet**; their software is exercised by automated tests and by running the real display loop against simulated sensors.

## 1. USB power bank

Plug the bank into the rear USB-C jack. Use only that jack, not the Pi's own micro-USB port at the same time, as the [install guide](raspberry-pi-zero-2w-install.md) warns. The bank needs to supply at least 2 A at 5 V.

- The player cannot see a power bank's charge. Use **Shut Down** (below) before unplugging or switching the bank off; pulling power while it runs can corrupt the SD card.
- Many banks switch themselves off when the load is small. A Pi Zero 2 W idles at about [100 to 125 mA](https://www.cnx-software.com/2021/12/09/raspberry-pi-zero-2-w-power-consumption/), which is close to the usual threshold, so test your bank by pausing playback for a few minutes. A bank with an always-on mode, or a [keepalive board](https://thepihut.com/products/power-bank-keepalive-adjustable), avoids this.

## 2. LiPo battery with a low-battery signal

This is the setup the [v7 back case](../hardware/case/DESIGN-NOTES.md#back-case-battery-and-powerboost) is made for: a single-cell LiPo battery and a charger and 5 V boost board that can supply at least 1 A to the player, such as the Adafruit PowerBoost 1000C (Adafruit says to keep a LiPo plugged in at all times so it can absorb load spikes). The PowerBoost has a pin, `LBO`, that drops to 0 V when the battery falls below 3.2 V. The player watches that pin, warns when it drops, and shuts down cleanly if it stays low for ten seconds. There is no percentage in this mode.

In the v7 case the battery lies flat on the base of the case and its lead has to reach the PowerBoost's battery socket, about 3.3 cm in a straight line (about 4.3 cm routed) from where the lead leaves the cell, plus the length of the plug. Adafruit does not publish the length of the Adafruit 2500 mAh battery's lead (its page says only that the plug end is taped to the top of the battery), so check it against that distance when the battery arrives. If it falls short, a JST-PH extension cable fixes it.

`LBO` cannot go straight to the Pi. While the battery is fine it sits at the battery's own voltage (3.0 to 4.2 V), and a Pi pin takes 3.3 V at most. One small diode fixes that:

| From | Through | To |
| --- | --- | --- |
| PowerBoost `LBO` | a small-signal diode (1N4148, BAT54 or similar) with its striped end, the cathode, toward `LBO` | GPIO 17 (header pin 11) |

Solder the diode into the wire and cover its joints with heat-shrink tubing. While the battery is fine the diode blocks the battery's voltage and the Pi's own pull-up resistor, which the player switches on, holds the pin at 3.3 V. When the PowerBoost pulls `LBO` to 0 V the diode lets the pin follow it down. The PowerBoost's ground is already joined to the Pi's ground through the power wires. Do not connect `LBO` to the PowerBoost's `EN` pin to make it switch itself off; Adafruit says that does not work.

Any of these GPIOs can be used instead of 17; they are not used by anything else in this build (GPIO 23, header pin 16, is not on the list because it is the e-paper display's `BUSY` wire):

| GPIO | Header pin |
| --- | ---: |
| GPIO 4 | 7 |
| GPIO 17 | 11 |
| GPIO 22 | 15 |
| GPIO 27 | 13 |

Use 3.3 V logic only. Other charger and boost boards that have a low-battery output wire up the same way; leave the diode out only if the output never goes above 3.3 V.

Open the setup page, go to the **System** tab, and in the **Battery** card choose **Low-battery signal pin**, pick the GPIO, leave **Signal polarity** on **Pin goes low when the battery is low**, and press **Save Battery Settings**.

Check the wiring before you rely on it. With the player running and the wire's `LBO` end not yet connected to the PowerBoost, touch that end to a ground pin of the Pi for about two seconds. The display should show the low-battery warning. Do not hold it for ten seconds, or the player will shut down.

What to expect: the pin is checked once a second, and the warning and the shut-down come late in the battery's charge, because the PowerBoost only trips at 3.2 V. `LBO` follows the battery's voltage, so it stays low until a flat battery has charged a little; a player that is running during that time will shut down after ten seconds, so charge a flat battery with the player shut down.

### The power switch

The v7 case has an on/off button in the top wall, between the two knobs: a [DMWD 12 mm latching push button](https://www.amazon.com/dp/B0C2GBN5MX) (push it and it stays in; push again and it pops out). Its two wires go straight to the PowerBoost's `EN` and `GND` pads, which is Adafruit's own way to turn the PowerBoost off: with `EN` at ground the PowerBoost's 5 V output is disconnected, so the Pi, the amp and the display all lose power, and the PowerBoost's blue `PWR` LED goes out. The button carries only a signal. Wired this simple way it works the other way round from most power buttons: **pushed in is off, popped out is on.**

| Button wire | Wire to |
| --- | --- |
| either one | the PowerBoost's `EN` pad |
| the other | the PowerBoost's `GND` pad next to `EN` (shared with the USB-C board's ground wire, or spliced onto it) |

Cut each wire to about 6 cm first. Check with a meter before closing the case: pushed in, `EN` to `GND` reads 0; popped out, they are not connected. The [case notes](../hardware/case/DESIGN-NOTES.md#top-wall-the-power-button) say how to fit it.

- **Turning it on:** push the button so it pops out. The Pi starts; the e-paper shows its first picture after about half a minute.
- **Turning it off:** choose Power off on the player first (below), wait for `Powered off` on the screen, then push the button in. That cuts the power at once, so pushing it in while the player runs does not shut it down cleanly: the player loses at most the last 5 seconds of its place in a book (it saves its place every 5 seconds), and there is a small chance of damage to the files on the microSD card.
- The button's own position shows whether the player has power: popped out, the PowerBoost is still on, even with `Powered off` on the screen (its blue `PWR` LED is lit, but it is inside the case, so it is seen only with the cover off). The small hole in the front cover shows the PowerBoost's red `LOW` LED, which lights when the battery runs low. After an automatic low-battery shutdown the PowerBoost stays on until the button is pushed in, so push it in then too.
- Charging with the button in (off) should work: Adafruit's schematic shows the charger chip's enable pin tied to the USB input, not to `EN`. It has not been tried, so check it once: with the button pushed in and a charger plugged into the USB-C port, the PowerBoost's charging LED should light.

### A real power-off (optional)

**Status: the software is built and tested; the wiring has not been built or tried on a real player yet.** The numbers below come from the parts' own datasheets, and the list under "Not checked on hardware" says what is still unproven.

**Why.** "Power off" only halts the Pi. The PowerBoost goes on feeding the halted Pi until the power button is pushed in, and a halted Pi still draws current. After the first full runtime test (December 2026) the player shut itself down cleanly at the low-battery signal, and the player was found dead the next morning, six or more hours later, because nothing had cut the power. A real power-off closes that gap: when the Pi has finished powering off, a small soft-latch switch turns the PowerBoost off, and the whole player draws about 20 microamps (Adafruit's figure for a disabled PowerBoost) until you wake it.

**How it works.** A Pololu Mini Pushbutton Power Switch ([#2808, the LV version](https://www.pololu.com/product/2808), 2.2 V to 16 V recommended) remembers on or off. Its output drives the PowerBoost's `EN` pin: on, it joins `EN` to the PowerBoost's `Vs` pad and the 5 V output runs; off, a 10 k resistor holds `EN` at ground and the output is dead. A momentary wake button turns it on. At the end of a power-off, Linux's `gpio-poweroff` overlay pulses GPIO 27 (header pin 13) high for 100 ms, which is the switch's `OFF` signal. That happens after the filesystems are unmounted, so the cut is clean. The charger does not care: the PowerBoost charges the battery whether the player is on or off, and plugging in a charger does not turn the player on.

| What happens | Before | With the real power-off |
| --- | --- | --- |
| Power off, from the knob, the setup page or the Volume knob's 5-second hold | the Pi halts, the PowerBoost keeps feeding it | the Pi halts and the power is cut; `Powered off` stays on the e-paper screen |
| Automatic low-battery shutdown | the same, until you push the button in | the same as above: the cell stops draining at once |
| Turning it on | pop the latching button out | press the wake button once |
| Wake button pressed while it is on | nothing | nothing (the button can only turn it on) |
| A frozen player | push the latching button in | unplug the battery, or use the variant below |
| Restart, from the setup page | restarts | restarts (a restart does not cut the power) |

**Parts** (the PowerBoost, battery and low-battery diode stay as they are):

| Part | Notes |
| --- | --- |
| Pololu #2808, Mini Pushbutton Power Switch with Reverse Voltage Protection, LV | US$4.95 when this was written; Pololu listed it as "rationed" with backorders allowed, so check stock. The board is about 15 x 18 x 3 mm and is not in the case models: fit it beside the PowerBoost on foam tape or hot glue, with every wire under 10 cm. |
| 10 k ohm resistor, any 1/8 W | holds `EN` low while the switch is off |
| Momentary push button, normally open | replaces the latching button; a 12 mm one fits the same 12.2 mm hole in the top wall, so the case does not change. Check that the listing says momentary, not latching: the old latching button is the wrong kind (see "Reusing the old latching button" below). |

**Wiring.** With the battery's JST plug pulled out and no USB power, take the latching button's two wires off the `EN` and `GND` pads, then make these six connections. `Vs`, `EN` and `GND` are the PowerBoost's pads in its top row, side by side (`GND`, `EN`, `Vs`). The picture shows them: [real-off-wiring.svg](assets/real-off-wiring.svg).

| # | From | To |
| ---: | --- | --- |
| 1 | PowerBoost `Vs` pad | Pololu `VIN` |
| 2 | Pololu `VOUT` | PowerBoost `EN` pad |
| 3 | a 10 k resistor from the PowerBoost `EN` pad | the PowerBoost `GND` pad next to it |
| 4 | Pololu `GND` | the PowerBoost `GND` pad next to `EN` |
| 5 | Pi header pin 13 (GPIO 27) | Pololu `OFF` |
| 6 | Pololu `A` | one side of the wake button; the other side to the PowerBoost `GND` pad |

Leave Pololu's `ON`, `CTRL` and `B` pads empty. The board's own tiny button and red LED stay where they are; do not press the board's button, it toggles the switch. The Pi's ground is already joined to the PowerBoost's ground through the 5 V wires, so the `OFF` signal needs no ground wire of its own. GPIO 27 is one of the four pins the Battery card offers for the low-battery signal; with this wire on it, keep the low-battery signal on GPIO 17 (or 4 or 22).

Why these choices:

- **`Vs`, not `Bat`.** Adafruit says `EN` is pulled up to `Vs` by default, so driving it from `Vs` gives it the level its own pull-up would, whatever the charger is doing. The TPS61090 on the board reads `EN` as high above 80 % of its supply and low below 20 %.
- **The 10 k resistor.** The Pololu's `VOUT` is not pulled down hard when the switch is off (its only path to ground is a 10 k resistor in series with a red LED, which stops conducting below roughly 1.8 V). The PowerBoost's own pull-up on `EN` is 200 k (from Adafruit's schematic), so 10 k holds `EN` at about 5 % of `Vs`, 0.15 to 0.25 V, well under the 20 % threshold. While the player is on the resistor costs about 0.4 mA.
- **`A` to ground, not `A` to `B`.** Pololu: "Connect through momentary switch to ground for on-only operation." The button can then only turn the player on, so a knock on it cannot cut the power under a running player.
- **Cost while on:** the Pololu's LED and electronics draw about 0.8 mA at 3.7 V (Pololu quotes about 210 microamps per volt, mostly the LED) plus the resistor's 0.4 mA: about 1 % of the player's idle draw. Off, the Pololu draws about 0.01 microamps.

*Reusing the old latching button.* The Pololu's `A` and `B` pads expect a momentary switch, and a latching button closes only on every second push, so wired as the on/off toggle (`A` to `B`) the button and the power would drift apart: push in turns the player on, pop out does nothing, push in turns it off, pop out does nothing. Do not do that. Wired as the wake button (`A` to ground) it may work for waking, but that is unverified: Pololu does not say whether the switch reacts only to the moment the contact closes. If you try it, push the button in to start the player, choose Power off, and watch what happens with the button still in: if the player stays off, it works as a wake-only button (to wake it after a power-off, pop the button out and push it in again; its position says nothing about the power state). If the player starts again by itself, the switch reacts to the level, and a momentary button is the only choice. Whatever you do, do not leave the latching button's wires on `EN` and `GND`: with the switch on, a closed button there shorts the Pololu's output to ground.

*Variant: a button that turns it off too.* Wire the button between `A` and `B` instead of `A` and ground. It then toggles: pressing it while the player runs cuts the power at once, like the old latching button did, which is your escape from a frozen player and your way to lose the last few seconds of a book position if you press it by mistake.

**Test it in this order.** Each step has a pass mark; stop at the first one that fails and see the table below. Leave the Pi end of wire 5 unconnected until step 5.

1. *Nothing happens at first.* Plug the battery in, with no USB power. The PowerBoost's blue `PWR` LED must stay off and the Pololu's red LED must stay off. With a meter, `EN` to `GND` reads under 0.5 V.
2. *Wake.* Press the wake button. The Pololu's LED and the PowerBoost's blue LED light and the Pi boots; `EN` to `GND` now reads the same as `Vs` (3.5 to 5 V). Press the button again: nothing changes.
3. *Halt without cutting.* With the new overlay not yet installed, choose Power off. The Pi halts but the PowerBoost stays on (as before).
4. *The switch's own OFF.* Touch a jumper wire from the Pololu's `VIN` to its `OFF` for one second. Everything goes dark. Press the wake button to start again.
5. *Connect the Pi.* With the battery unplugged, make wire 5 (the Pi end on header pin 13). Plug the battery in and wake the player.
6. *Turn the software on.* Install with `--real-off` ([below](#installing-the-software-side)). After the restart, `sudo -u playbox python3 -m playbox.real_off` must end with `Real power-off is on` and show GPIO 27 reading LOW.
7. *The real thing.* Choose Power off from the setup page. The e-paper shows `Powered off`, and within a few seconds the Pololu's LED and the PowerBoost's blue LED go out. Wake it with the button. Repeat with the Volume knob's 5-second hold, and once with `sudo reboot` (it must reboot and **not** cut the power).
8. *Low battery.* With the player running, touch the Pi-side end of the diode wire (the low-battery signal) to a ground pin of the Pi and keep it there for fifteen seconds: the player shuts down about ten seconds in, and the power is cut.
9. *Charging while off.* With the player off, plug in a charger: the PowerBoost's charge LED lights (yellow, inside the case), and the player does not start.

**Not checked on hardware (so far):**

- That the Pololu's `OFF` input accepts the kernel's 100 ms pulse from a 3.3 V pin. Pololu says a high pulse above 1 V turns it off and its input is 20 k to ground; the pulse is 3.3 V for 100 ms, but no one has tried it with this overlay.
- That `EN` really settles under its threshold with the 10 k resistor, and above it when the switch is on, with the charger plugged in (`Vs` is then about 5 V). Step 1 and step 2 of the test measure this.
- That a PowerBoost with `EN` low keeps charging with USB plugged in. Adafruit's schematic suggests it does (the charger's enable is tied to the USB input, not to `EN`); step 9 checks it.
- That `sudo reboot` and the setup page's Restart still work with the overlay loaded. The overlay's own text says it interferes with the kernel's normal power-down sequence; a reboot does not use the power-off path, so it should be untouched, and step 7 checks it.
- The case: no model has a place for the Pololu board, and the front lettering still says POWER and ON/OFF.

**What can go wrong.**

| Symptom | Likely cause |
| --- | --- |
| The blue LED lights as soon as the battery is plugged in | the resistor (wire 3) is missing or loose, or the Pololu is on: check the board's LED |
| `Powered off` on the screen but the power stays on | the overlay is not loaded (`python3 -m playbox.real_off`), wire 5 is on the wrong pin or loose, or the Pololu `OFF` pad is not the one wired |
| The player turns itself off a few seconds after it starts | GPIO 27 reads HIGH while running (`python3 -m playbox.real_off` says so): the pin is shared with something else, or the overlay line has no `gpiopin=27` |
| It starts again right after a power-off | the button's wire (6) touches ground, or `ON` or `CTRL` is touching something |
| After Power off the Pi stays busy, the log shows a kernel `BUG` and it draws more current | the overlay is on but the switch is not cutting the power. Take the `dtoverlay=gpio-poweroff` line out of `/boot/firmware/config.txt`, restart, and go back to steps 1 to 5 |
| The wake button does nothing | wire 6 is open, or the battery is very flat (Pololu says the switch is hard to turn on at very low voltage and turns itself off below about 2 V: charge first) |

**After a flat battery.** The player is really off. Plug in a charger, give the cell a few minutes, then press the wake button. If the cell is still under 3.2 V the low-battery pin is still low and the player will shut down again ten seconds after it starts; charge it while it is off.

#### Installing the software side

Only after step 4 of the test passes. The overlay is **not** part of a normal install, because with nothing to cut the power a power-off never finishes (Raspberry Pi's own text: failure to provide the external switch "results in a kernel BUG, increased power consumption and undefined behaviour"). From your computer:

```bash
PLAYBOX_INSTALL_FLAGS="--with-tv --real-off" bash scripts/push-to-pi.sh --install
```

(or on the Pi, add `--real-off` to the usual `install-raspberry-pi.sh` command). The installer adds `dtoverlay=gpio-poweroff,gpiopin=27` to `/boot/firmware/config.txt` once, leaves an overlay line you already have alone (it warns if that line is not on GPIO 27), and restarts the Pi. To go back, delete that line and restart. A bare `dtoverlay=gpio-poweroff` with no `gpiopin=` would drive GPIO 26, the Volume knob's button, so the Battery card and `python3 -m playbox.real_off` both flag it.

The Battery card on the setup page's System tab shows one line about it ("Real power-off is on: ..." or "is not set up"), and `sudo -u playbox python3 -m playbox.real_off` prints what config.txt says, what the running system loaded, and the pin's level.

## 3. LiPo battery with a fuel gauge (optional)

Add a fuel gauge if you want the display to show a percentage. You need what section 2 needs (a single-cell LiPo battery and a charger and 5 V boost board that can supply at least 1 A) plus the gauge; you do not need the diode.

The gauge can be any board built on a **MAX17040, MAX17043 or MAX17048** chip. They all sit at I2C address `0x36` and share the registers this software reads. The [Adafruit MAX17048 breakout](https://www.adafruit.com/product/5580) is a small stand-alone option. Be careful with all-in-one boards. The [DFRobot UPS HAT for Pi Zero](https://www.dfrobot.com/product-1932.html) has a MAX17043 together with a charger and boost, but its documentation reads it through the board's own microcontroller at I2C address `0x10` with its own registers, not at `0x36`, so this software cannot read it as it is (a small code change would be needed). It also plugs onto the 40-pin header, takes power only through its micro-USB socket, and cuts its own 5 V output when the battery is low (at 5 to 10%, depending on its firmware), so the player's shut-down level would have to be set above that.

The [v7 back case](../hardware/case/DESIGN-NOTES.md#back-case-battery-and-powerboost) has no tray for a gauge, but with the battery lying on the base of the case there is room for one: a 25.7 x 20.3 x 7.2 mm board such as the Adafruit MAX17048 can lie on the floor against the right-hand wall, with the board's long side up the wall, about 6.8 mm clear of everything (the case README gives the place and clearances). From there the gauge's wires to the Pi's I2C pins run about 9 cm, so use 15 cm wires. Stick it down with double-sided foam tape and keep its wires away from the amp.

Wiring, in addition to what the install guide shows:

| Gauge | Raspberry Pi |
| --- | --- |
| `SDA` | GPIO 2 / SDA (pin 3) |
| `SCL` | GPIO 3 / SCL (pin 5) |
| ground and logic supply | as the gauge board's own guide describes |

The battery connects to the gauge as the board's guide describes, in parallel with the connection to the boost board, so the gauge always sees the battery directly. The NFC reader shares the same two I2C pins. Check that the Pi can see the gauge (and the NFC reader at `24`):

```bash
sudo i2cdetect -y 1
```

You should see `36`. Then open the setup page, go to the **System** tab, and in the **Battery** card choose **Fuel gauge on I2C** and press **Save Battery Settings**.

## What the player does

- **Battery icon** in the top-right corner (a gauge or power board shows the level; a signal pin shows an empty battery only when low; a power board shows a bolt while plugged in). The setup page's Overview tab has a Battery row.
- **Low-battery warning** on the display when the level drops to the warning level (15% by default), repeated every ten minutes at most. Playback keeps going. Near its limit a battery wavers, so once it is low it counts as low until it has been fine for ten minutes without a break.
- **While the battery is low** the volume goes no higher than 30%, and the player turns itself off after 5 minutes without playing. Pressing or turning a knob starts the 5 minutes again; using the setup page does not. A game or video on the TV counts as playing, and its volume is not limited. The volume stays where it is when the battery is fine again. With a low-battery signal or a gauge the player cannot see the charger, so this goes on for ten minutes after you plug it in, and an unused player may turn itself off while charging. A power board does see it, and ends it at once.
- **Automatic shutdown** when the level stays at or below the shut-down level (5% by default) for 20 seconds (with a signal pin: when the pin has stayed active for 10 seconds). The player pauses, remembers where it was, shows "Battery empty", and powers off. One bad reading cannot trigger it.
- If the sensor stops answering, the icon disappears and nothing is shut down.
- The warning and shut-down levels are set on the Battery card (warning 5 to 50%, shut-down below the warning level).

Not handled, except with a power board: the player does not know whether a charger is connected, so it shuts down at the shut-down level (or when the signal pin stays active) even while charging. Fuel gauges also need a few charge cycles to learn a battery, so early readings can be off.

## Powering off safely

- **From the knob:** hold the Select knob for 3 seconds, turn to the right as far as it goes (`Power`), click, turn to `Power off` and click again. The confirmation screen starts on `Cancel`.
- **From the Volume knob:** hold it for 5 seconds. At 3 seconds the screen first shows the setup address; keep holding. There is no confirmation, and letting go before 5 seconds does nothing.
- **From the setup page:** System tab, Shut Down, confirm.

The player pauses, saves its place, shows "Shutting down", and then the Pi powers off; `Powered off` stays on the e-paper screen. Wait for that before unplugging it or switching it off. In the battery build, then push the power button in ([the power switch](#the-power-switch)): until then the PowerBoost keeps supplying the stopped Pi. With [the real power-off](#a-real-power-off-optional) the player cuts its own power and there is nothing to push.

The display service runs as an ordinary user, so it cannot power the Pi off itself. It writes `~/.local/state/playbox/shutdown-request`, and a small root-owned systemd path unit (`playbox-poweroff.path`, installed by the installer) runs a root-owned handler (`/usr/local/sbin/playbox-poweroff`). The handler only powers off for a request that is less than a minute old and was made during the current boot, so an install, a factory reset, or anything else that merely touches or deletes that file can never power the player off. On a player that was installed before this feature, run the installer again (see [Updating Later](raspberry-pi-zero-2w-install.md#updating-later)).

If nothing has acted 30 seconds after the request, the display says "Could not shut down / Use the setup page", unless the system is visibly shutting down slowly, in which case it keeps waiting. An automatic battery shutdown that did not happen is attempted again. The Shut Down button on the setup page also powers off directly after 12 seconds as a backup.

## How long will it run?

Nobody has measured this build. Others' measurements put the bare Pi Zero 2 W at about 100 to 125 mA at 5 V idle and up to [500 mA flat out](https://www.jeffgeerling.com/blog/2021/disabling-cores-reduce-pi-zero-2-ws-power-consumption-half/); the speaker amp, the display and the NFC reader add to that, so 1.5 to 3 W while playing is a reasonable guess. A 3000 mAh LiPo holds about 11 Wh, of which perhaps 9 Wh is usable after conversion losses, so roughly 3 to 6 hours. A USB meter between the battery and the player gives the real number.

To stretch it: turn the NFC reader off on the Cards tab when it is not needed (its radio field uses power), keep the screen saver on, and keep the volume moderate.

The installer already does the free things: the knobs and the BUSY and low-battery pins are watched without keeping the processor awake, the NFC chip polls by itself, and ModemManager and triggerhappy are off. The processor already idles at 600 MHz, the lowest the Pi Zero 2 W's firmware allows: it ignores a lower `arm_freq_min` (a measured run with `arm_freq_min=300` still reported 600 MHz).
