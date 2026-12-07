# Arduboy FX Boot Screen Updater

Replace the opening image in the Cathy3K FX menu with a PNG. This is the first cart image, exported as `0/0/0.png` by Mr.Blinky's flashcart decompiler. The updater changes the 1,024-byte image at `0x000100–0x0004FF`. Cathy3K draws the no-cart USB screen from its own firmware. The updater preserves the firmware, the slot header, category screens, games, saves, and game data.

The bundled, unmodified **Mr.Blinky flashcart builder** converts the image to the standard Arduboy layout. USB upload uses the FX commands from his flashcart writer and backup utilities. Cathy3K erases 64 KiB when writing from the start of the cart, so the updater reads the entire first block twice, saves it to disk, writes back that block with the new image, and verifies the whole block. It sends no writes to the remaining flash addresses.

## Windows setup and upload

Extract the entire archive and open Command Prompt in the extracted folder. Install the dependencies once, then run the updater with the path to your PNG. On systems with `python3` instead of `py`, substitute that command.

```bat
py -m pip install "Pillow>=9.1" pyserial
py arduboy_boot_screen.py "my-logo.png"
```

The updater finds the Arduboy's USB port automatically. If a recognized sketch is running, it resets the device into the bootloader and finds the bootloader port. Reset the Arduboy after verification to see the new title.

If multiple compatible ports are detected, disconnect the others or select the Arduboy manually. For a custom USB ID, first open the Arduboy's FX menu and use its current port. Add a wiring profile if you want pin-specific diagnostics.

```bat
py arduboy_boot_screen.py "my-logo.png" --port COM5 --wiring d0
```

The converter defaults to fitting the whole image in a 128×64 frame and filling the unused area with black. Transparent pixels blend over black. Use `--fit crop`, `--fit stretch`, `--threshold 160`, `--dither`, `--invert`, or `--nearest` when needed. To preview the exact pixels, run `py arduboy_boot_screen.py preview my-logo.png preview.png` with the same image options you plan to use for the upload.

## Flash pins and wiring profiles

| Option | Flash /CS wiring |
| --- | --- |
| `--wiring d0` | RX, Arduino D0, ATmega32U4 PD2. Use this for a homemade board configured for RX/D0 flash select. |
| `--wiring d2` | SDA, Arduino D2, ATmega32U4 PD1. Use this for the official FX SDA wiring. |
| `--wiring mini` | ATmega32U4 PE2/HWB as used by the Arduboy Mini bootloader. |
| `--wiring custom --cs-pin LABEL` | A custom chip-select connection with a matching installed FX bootloader. |
| `--wiring auto` | Use the installed bootloader's wiring with generic diagnostics. This is the default. |

On a Pro Micro, the hardware SPI signals are D16/MOSI → flash DI, D14/MISO ← flash DO, and D15/SCK → flash CLK. The Arduino D0 and D2 labels differ from the ATmega port names PD2 and PD1. In Mr.Blinky's board menu, these entries are `Pin0/D2/Rx (original)` and `Pin2/D1/SDA (official)`.

The profile labels your setup in diagnostics. The installed bootloader drives /CS, MOSI, MISO, and SCK, so its build must already match the board's wiring. The updater checks for a stable flash ID and the standard list-0 title header before writing. A blank cart or a cart without that title slot requires an initialized flashcart image first. Keep the Arduboy connected throughout a write and leave the menu buttons alone during the operation.

## Back up, restore, or patch a local cart image

The updater writes a timestamped JSON backup of the original first 64 KiB in the current directory before sending any write. Use `--backup original.json` to specify a filename. To check the new image and cart together before an upload, add `--dry-run`.

```bat
py arduboy_boot_screen.py --restore original.json
py arduboy_boot_screen.py file cart.bin my-logo.png cart-new.bin
```

Restore uses the backup's entire first block and checks the stored checksum and chip model ID. Use the same physical cart, since a JEDEC ID identifies the chip model. A restore can recover the block after an interrupted write, even when the title header is unreadable. The `file` command writes a new cart image with the same length and preserves all bytes outside the title image.

## Attribution

`vendor/mrblinky/flashcart-builder.py` and its CC0 1.0 license are from [Mr.Blinky's Arduboy Python Utilities](https://github.com/MrBlinky/Arduboy-Python-Utilities/tree/455c71d444ae0d12e328f39d01b10c6112152296). The USB commands follow [Cathy3K](https://github.com/MrBlinky/Cathy3K/blob/a8c42a2e38ac13a95301dfa2379f93fe5297c445/cathy3k.asm). The chip-select labels follow the [Arduboy Homemade package](https://github.com/MrBlinky/Arduboy-homemade-package/blob/main/README.md).
