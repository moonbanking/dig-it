<p align="center">
<img src="images/nm-cyd/logo.png" width="300" alt="Dig It logo: a shovel inside a hash rate gauge">
</p>

# Dig It

Solo Bitcoin mining at home, all the way down: **your own node, your own pool, and a tiny miner on your desk.**

Dig It is firmware for the **NMMiner NM-CYD**, a 2.8" touch screen Bitcoin "lottery" miner with an ESP32. It is made for people who run a **local Bitcoin node with a local mining pool**. Your AI assistant can install and run it, you can change it over your network while it mines, and it is fast.

<p>
<img src="images/nm-cyd/main.png" width="400" alt="Main screen: hash rate, Bitcoin price, block height, fee, minutes since the last block and mining counters">
<img src="images/nm-cyd/clock.png" width="400" alt="Clock screen: 12-hour clock with the date written out">
</p>

*(Sample values.)*

## What makes it different

### 🤖 Your AI assistant runs it

Claude Code, or any assistant that can run commands, can install it, set it up, check on it and change it. Just say what you want:

> Install this firmware on my miner and set it up.

> How is my miner doing?

> Call it "Lucky", dim the screen at night, and turn off the light on the back.

It works from clear instructions ([AGENTS.md](AGENTS.md)) and one script that checks every value, reads it back, and says what to do when something is wrong. Your Wi-Fi password never passes through the assistant.

### 📡 Controlled over your network, while it mines

No cable, no buttons, no web page needed:

```
python tools/nmcyd.py configure --host 192.168.1.50 name="Lucky" brightness=120
```

Only what you name changes, and it goes on mining. (Turning the picture around or inverting its colors restarts it.) There is a JSON API behind it (`/api/settings` and `/api/status`), so your own scripts and Home Assistant can use it too.

### ⚡ Faster: about 1,013 KH/s, sustained

That is the average over more than half an hour on a real NM-CYD, with the price and fee refreshing every 30 seconds. [NerdMiner Modded](https://github.com/HenrysCat/NerdMiner-Modded), which this is based on, lists about 990 KH/s. Two things did it:

- **The mining hardware never waits.** Internet requests no longer pause it or keep it from getting new work: it stood idle for about 1 second in 37 minutes.
- **A tighter mining loop**, 242 clock cycles per hash instead of 247. It gets about 1 try in 4,000 wrong, which costs far less than it gains, and never sends a wrong one: every hit is recomputed in software before it goes to your pool.

### And on the screen

- Mining and market data together, with the minutes since the network's last block, and a clock screen
- Block height and time since the last block from your own node, through your pool
- Your own name at the top left
- 12-hour clock, date as "Wednesday, Dec. 23, 2026", US time zones with automatic daylight saving

Your wallet address goes to your pool and nowhere else.

Be clear about the odds: even at this speed, one miner this size will almost certainly never find a block. But if it does, your node checked the chain, your pool built the block, and the whole reward goes to your address, with nobody in between to trust.

## The setup it is made for

```
Bitcoin network  <->  your node  <->  your pool  <->  Dig It
                      (pruned)       (port 3333)     (on your Wi-Fi)
```

This is what we run it with. Node and pool share one always-on computer.

**The node: [Bitcoin Core](https://bitcoincore.org/en/download/), pruned.** A pruned node checks every block but keeps only the latest ones, and that is all solo mining needs. Ours takes about 24 GB of disk instead of the whole chain. The first sync still downloads all of it once (several hundred GB; 9.5 hours here). The settings that matter in `bitcoin.conf`:

```
server=1           # lets the pool talk to the node
prune=10000        # keep about 10 GB of blocks
dbcache=1000       # MB; more makes the first sync faster
disablewallet=1    # the node needs no wallet, only your address goes in the miner
```

**The pool: [Public Pool](https://github.com/benjamin-wilson/public-pool), self-hosted**, in Docker on the same computer. It is open source, and it is the software behind public-pool.io. In its `.env`:

- point `BITCOIN_RPC_URL` at your node, with a login made just for the pool
- leave `DEV_FEE_ADDRESS` empty, so the whole reward is yours
- leave the ZeroMQ line out if your build of Bitcoin Core lacks it (the Arch package does); the pool then asks the node for new blocks instead

**The network.** Give that computer a fixed address in your router. Open port 3333 in its firewall to your home network only, and keep the node's RPC port (8332) and the pool's API port (3334) closed to other machines. Never forward any of them from the internet.

**The miner.** Set its pool to that computer, for example `192.168.1.10:3333`. Use a Bitcoin address from a wallet whose keys you hold.

The price, fee and network hash rate on the screen still come from the internet (Coinbase and mempool.space). Those requests don't include your wallet address.

Other pools that speak plain Stratum should work too, but that isn't what this is made for, and it isn't tested.

### Especially fun with Omarchy

All of this runs on [Omarchy](https://omarchy.org), the Arch-based Linux by DHH, and it's a great match: `bitcoin-daemon` and `docker` are in the package repositories, and it's made for working with AI agents. Ask yours to set up the node, then the pool, then the miner.

## Install it with an AI assistant

```
git clone https://github.com/moonbanking/dig-it
```

Plug the miner into your computer, open the `dig-it` folder in Claude Code (or another assistant that can run commands) and say:

> Install this firmware on my miner and set it up.

It follows [AGENTS.md](AGENTS.md): it backs up the miner, installs the firmware, asks for your Bitcoin address and your pool, and checks that it is mining. Your Wi-Fi password stays between you and the miner.

## Install it by hand

```
pip install "esptool>=5,<6" pyserial
curl -fL --create-dirs -o firmware/release/NM-CYD_factory.bin https://github.com/moonbanking/dig-it/releases/latest/download/NM-CYD_factory.bin
python tools/nmcyd.py backup
python tools/nmcyd.py flash
python tools/nmcyd.py configure wallet=<your address> pool=<your pool's address>:3333 timezone=central
python tools/nmcyd.py wifi
python tools/nmcyd.py status
```

`flash` keeps the Wi-Fi network the miner already knows; then `wifi` isn't needed. `restore` puts the backup, and with it the original firmware, back.

To build it yourself instead of downloading it: `pip install platformio`, then `pio run -e NM-CYD` in place of the `curl` line. The first build downloads about 1.5 GB of tools.

## Using it

- **Change a setting** by asking your assistant, or with `configure --host` as above. The miner's address is at the top of the screen, and `python tools/nmcyd.py settings` lists everything there is.
- **In a browser**, `http://<miner's address>/` shows it live and `/settings` has the same settings. The login is `admin` and `MineYourCoins`; change the password at the bottom of the page.
- **Start over**: hold the BOOT button for 5 seconds. This erases all settings and the Wi-Fi network. The miner then opens its own Wi-Fi network, `NerdMinerAP`, as it also does when it can't join yours.

## Credits

Based on [NerdMiner Modded](https://github.com/HenrysCat/NerdMiner-Modded) by HenrysCat, itself a fork of [NerdMiner_v2](https://github.com/BitMaker-hub/NerdMiner_v2) by BitMaker-hub. Most of the work, the fast mining loop included, is theirs. For other boards, go there. MIT license, see [LICENSE](LICENSE).
