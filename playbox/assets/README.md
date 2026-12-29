# Pictures

| File | Used for |
| --- | --- |
| `playbox-logo.svg` | The setup page's header, health page and error page (the colour logo, cube and word). |
| `playbox-icon.svg` | The setup page's browser-tab icon (the colour cube). |
| `playbox-boot-logo.png` | The e-paper boot screen and screen saver: 232 x 61, 1 bit, black on white. |
| `playbox-icon-1bit.png` | The e-paper shutting-down, powered-off and battery-empty screens: 92 x 104, 1 bit. |

The SVGs are copies of `playbox-logo.svg` and `playbox-icon.svg` from the playBOX logo set. The two 1-bit pictures come from `playbox-logo-black.svg` and `playbox-icon-black.svg` in the same set: each was drawn at about four times its final size, shrunk with a smoothing filter and then turned to black and white at a threshold of 140 (so thin strokes keep their weight). The e-paper has no grey, so the one-colour artwork is the right source; redo them the same way if the logo changes, and look at the result with `python3 -m playbox.epaper_preview <folder> --scale 3`.
