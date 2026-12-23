# Setting up and running an NM-CYD miner: instructions for AI assistants

You are helping someone install this firmware on their own miner and set it up.
Everything is done with one script, `tools/nmcyd.py`: over the USB cable for the
installation, and over the network for later changes. There is no need to join the
miner's setup Wi-Fi or to open a web page. Go through the
steps in order. Each command says what to do next, and ends with `ERROR:` and
exit code 1 when something needs attention.

Is it running already, and the owner wants to know how it is doing or to change
something? Go straight to "Changing something later, over the network".

(Working on the code instead? See "For developers" at the end.)

## Rules

- **Never handle the Wi-Fi password.** Don't ask for it in the chat, don't put it
  in a command, don't open the file it is in. Step 5 has two ways around it. If
  the owner pastes it anyway, tell them it is now in the chat's history.
- **Back up before the first flash.** It is the only way back to the firmware
  the miner came with. Backups hold the Wi-Fi password: never upload, commit or
  print them.
- **The wallet address comes from the owner, by copy and paste.** Never invent
  one, take one from an example, or fix one that is refused. The script checks its
  checksum, but not whose it is: show it to them and have it confirmed. A
  miner never needs a private key or a recovery phrase; don't accept one.
- **Ask before `flash`, `flash --erase` and `restore`.** They replace what is on
  the board.
- Be honest about the odds. This is about 1 MH/s: a lottery ticket that will almost
  certainly never find a block.

## What it is for

Mining on the owner's **own pool, fed by their own Bitcoin node**, both at home. The
README describes the setup it is made for: a pruned Bitcoin Core and a self-hosted
Public Pool. Ask first whether they have that running, and at which address.

- *They do:* check from this computer that the pool answers on its port (3333 for
  Public Pool) before you set up the miner. Use the address the pool's computer has on
  the home network; `localhost` or `127.0.0.1` would be the miner itself. Its firewall has to
  let the miner in.
- *They don't:* offer to help with it first, following the README. It takes a computer
  that stays on, about 25 GB of disk, and hours for the first sync. Installing
  software and opening firewall ports there needs their agreement. The miner can be
  installed meanwhile and pointed at the pool later.

Don't point the miner at a public pool unless the owner asks for one. It should work,
but it isn't tested.

## Which boards

The NMMiner **NM-CYD**: a 2.8" touch screen board with an ESP32 (not S3 or C3) and
4 MB of flash. The common "Cheap Yellow Display" ESP32-2432S028 is nearly the
same board, but it is not tested with this build. For any other board use the
[upstream project](https://github.com/HenrysCat/NerdMiner-Modded).

## 1. Prepare the computer

Python 3.9 or newer, in the folder of this repository:

```
python3 -m venv .venv
.venv/bin/pip install "esptool>=5,<6" pyserial        # Windows: .venv\Scripts\pip
```

Below, `python` means `.venv/bin/python` (Windows: `.venv\Scripts\python`). With
[uv](https://docs.astral.sh/uv/) no preparation is needed: `uv run tools/nmcyd.py ...`.

## 2. Find the miner

Have the owner plug it in with a USB **data** cable, then:

```
python tools/nmcyd.py ports
```

It should say `ESP32-...` and `4 MB flash`. If it finds nothing: another cable,
another USB socket, no hub. On Linux it may print a command that gives access to
the port; it needs sudo, so the owner runs it.

## 3. Back up

```
python tools/nmcyd.py backup
```

This takes a few minutes and writes to `backups/`, which git ignores.

## 4. Get the firmware and install it

Download the current release. `flash` uses the newest image in `firmware/`:

```
curl -fL --create-dirs -o firmware/release/NM-CYD_factory.bin https://github.com/moonbanking/dig-it/releases/latest/download/NM-CYD_factory.bin
```

Building it is only needed for changed code (the first time downloads about 1.5 GB of
tools and takes several minutes):

```
.venv/bin/pip install platformio
.venv/bin/pio run -e NM-CYD
```

Then, with the owner's agreement:

```
python tools/nmcyd.py flash
```

The Wi-Fi network the miner already knew is kept, also when it ran NMMiner before.
The other settings are kept when it already ran this firmware.

## 5. Set it up

Ask the owner for:

| What | Setting | If they don't know |
|---|---|---|
| Bitcoin address for the reward | `wallet` | They need a wallet of their own; an exchange's deposit address can change |
| Their own pool | `pool` | The home network address of the computer it runs on, with port 3333: `192.168.1.10:3333`. See "What it is for" |
| Time zone | `timezone` | `eastern`, `central`, `mountain`, `pacific`, `alaska`, `hawaii`, or the winter UTC offset in whole hours |
| Name on the screen | `name` | `Dig It` is the default |

**If `flash` or `status` says a Wi-Fi network is saved**, no password is needed:

```
python tools/nmcyd.py configure wallet=<address> pool=192.168.1.10:3333 timezone=central name="Dig It"
```

**If not**, the owner picks one of these, so that you never see the password:

- *In their own terminal:* run the `configure` command above, then they run
  `python tools/nmcyd.py wifi`, which asks for the name and the password without
  showing it.
- *With a file:* copy `tools/secrets.example.json` to `secrets.local.json` (git
  ignores it), the owner fills it in with their editor, and you add
  `--secrets secrets.local.json` to the `configure` command without opening the file.
  Delete it afterwards.

The network must be 2.4 GHz.

`configure` changes only what you name, restarts the miner, and waits until the
pool has accepted it. `python tools/nmcyd.py settings` lists everything else that
can be set (LED, brightness, night dimming, backup pool, MQTT and more), and
`settings --current` shows the miner's values, with passwords as `***`.

Two things to know about time zones: daylight saving follows the US rules and is
applied to every zone from -5 to -9, so Arizona and other places there without
it are an hour off in summer; and zones outside that range have no automatic
daylight saving.

## 6. Check it, and have the owner look at the screen

```
python tools/nmcyd.py status
```

Good: `mining`, about 1,000 KH/s (less in the first minute), `accepted the wallet`, and after a minute or
two some accepted shares. You can't see the screen, so ask what it looks like:

| The owner says | Do |
|---|---|
| Upside down | `configure flip=on` (or `off`) |
| Colours like a photo negative | `configure invert=on` (or `off`) |
| Mirrored, or red and blue swapped | Download `NM-CYD-ST7789_factory.bin` from the same release the same way, then `flash --env NM-CYD-ST7789` (not tried on a miner yet) |
| Black, but `status` is fine | `configure brightness=250`, then touch the screen |

The settings page's password starts as `MineYourCoins`, the same on every miner.
Suggest a change: the owner runs `python tools/nmcyd.py wifi --web-password`, or
fills in `web_password` in the secrets file.

When all is well, the miner can be unplugged and moved to any USB charger.

## Changing something later, over the network

No cable needed. The address is at the top of the miner's screen:

```
python tools/nmcyd.py status --host 192.168.1.50
python tools/nmcyd.py settings --host 192.168.1.50
python tools/nmcyd.py configure --host 192.168.1.50 name="Lucky" brightness=120
```

It goes on mining, and only what you name changes. (`flip` and `invert` restart it,
and a new pool or wallet makes it reconnect.) If the owner has set a password for
the settings page, they run the command in their own terminal, which asks for it, or
it comes from `web_password` in the secrets file. The Wi-Fi network can only be
changed over USB, because a mistake would cut the miner off.

Without the script: `GET` and `POST /api/settings`, JSON, basic login `admin`. The
keys are the ones `GET` returns. This is plain HTTP, for a network you trust.

## When something goes wrong

| Message | Meaning |
|---|---|
| `can't join the Wi-Fi network` | Wrong name or password, or a 5 GHz network. Set it again |
| `the pool has not accepted it` | The pool or the node isn't running, a firewall on that computer blocks port 3333, its address has changed, or the wallet address is refused |
| `No answer from` an address | It has another address now, see its screen, or this computer is on another network |
| `does not answer` | Another firmware, or it is not starting: `python tools/nmcyd.py log 20 --restart` |
| `esptool failed` | Port in use, or a poor cable: try `--baud 115200` |

`log` shows the miner's own messages, without passwords but with the wallet
address and the pool. To go back to the old firmware, with its settings:
`python tools/nmcyd.py restore backups/<file>.bin`.

## For developers

- The NM-CYD's features are switched on by build flags in `[env:NM-CYD]` of
  `platformio.ini`, explained there. Keep them behind flags: the other boards must
  build as upstream has them.
- Tests on the computer: `pio test -e native`.
- The USB protocol is described at the top of `src/serialConfig.cpp`. A new setting
  goes in `storage.h`, `nvMemory.cpp`, `settingsMerge.h` (limits) and `SETTINGS`
  in `tools/nmcyd.py`.
- Never commit `backups/`, `secrets.local.json`, or a real wallet address, network
  name or home IP address, also not inside a screenshot.
