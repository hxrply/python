# USB cable tester

Find out whether each USB cable **charges**, carries **data**, or **both**.

## The idea

Plug a phone into a computer through the cable you're testing:

| What you see | What it means |
|---|---|
| Phone charges **and** computer sees the phone | Charge + data cable |
| Phone charges, computer sees nothing | Charge-only cable |
| Neither | Dead cable (try one other port to be sure) |

Charge-only cables have no data wires, so the computer can't see the device at all.

## Using the script

You need Python 3.9 or newer. Nothing to install.

```bash
python usb_cable_tester.py
```

For each cable:

1. Type a name for it (e.g. "blue braided"), or press Enter for "Cable 1", "Cable 2"...
2. Plug the cable into the phone, but **not** the computer, and press Enter.
3. Plug it into the computer. The script waits up to 15 seconds for a new USB device.
4. Answer whether the phone shows it's charging.

Type `q` when you're done. You get a summary table, and every result is also added to
`usb_cable_results.csv`.

Options:

```bash
python usb_cable_tester.py --wiggle 8   # after each good cable, wiggle it for 8 s to catch loose wires
python usb_cable_tester.py --list       # check the script can see your USB devices
python usb_cable_tester.py --timeout 30 # wait longer for slow devices
```

### Speed (Linux and macOS)

The script also shows the speed the cable connected at:

- **USB 3 (5 Gbps or more)**: the cable has the extra high-speed wires.
- **USB 2 (480 Mbps)**: a USB 2 cable, **or** the phone or port only does USB 2
  (most phones, including non-Pro iPhones, are USB 2 only). Test with a USB 3
  device such as a fast USB-C SSD to be sure.

Windows doesn't report the speed this way, so it shows as unknown there.

## Tips

- Use a phone that **isn't at 100%**. Some phones don't show charging when full.
- Plug **straight into the computer**. Hubs and adapters can hide faults or slow things down.
- For **USB-C to USB-C** cables you need a USB-C port on the computer.
- A phone set to "charging only" / "no data transfer" usually still shows up as a
  USB device, so you don't need to change that setting.

## Without the script

Same idea, by hand:

- **Windows**: you hear the "device connected" sound, and the phone appears in File Explorer
  or Device Manager.
- **macOS**: an iPhone appears in the Finder sidebar. Any device appears in
  System Information > USB.
- **Linux**: run `lsusb` before and after plugging in. A new line means data works.

## Testing lots of cables

If you have a big pile, a **USB cable tester board** (roughly £10-25 / $15-30 online) checks every
wire in a cable in a second, with no phone or computer needed. A **USB power meter**
(an inline dongle with a screen) shows how fast a cable actually charges.
