# The real-money trial: setup steps
Favourites only, $10 a bet. It can lose $150 at most and stops after 200 bets. It also stops for the day after losing $30, but several
bets can be open at once, so one bad quarter hour can lose more than $30. It never bets until you type START. The rules are in
[Revision 3g](superpowers/specs/2026-12-30-natgas-weather-strategies-design.md).

**Never paste your Kalshi key into a chat, an email or this repository.** It goes only on the server, in step 4.

## 1. Rent a small server
Any basic Ubuntu 24.04 server works: 1 GB of memory, in a US region. DigitalOcean calls it a Droplet. Use its web console to type commands.

## 2. Install
Paste this into the server's console:

```bash
curl -fsSL https://raw.githubusercontent.com/HoldenCole/NatGas-WeatherTrading/claude/intelligent-hopper-cw8p4e/deploy/server-setup.sh | sudo bash
```

## 3. Practise with pretend money
1. Sign up at [demo.kalshi.co](https://demo.kalshi.co). It is separate from your real account.
2. In the account settings, find **API Keys** and create one. Keep the Key ID and the private key text; the private key is shown only once.
3. Move some pretend money to the **crypto** shard, number 2, under Account, Exchange Indexes. Orders sent by a program can only use money that is there.
4. On the server, run this, answer `demo`, and paste both:

```bash
ngwx-real setup
```

5. Check that it says `Shard 2 ... ready`, then send two 1c practice orders, a Yes and a No. Each should say `filled` and then `Kalshi's record: checked`:

```bash
ngwx-real test
```

`filled 0.0` is fine: nobody was selling at 1c. `refused` or `unknown` is not, so stop there and say what it printed.

## 4. Switch to your real account
1. Put the trial money in Kalshi.
2. At [kalshi.com/account/exchange-indexes](https://kalshi.com/account/exchange-indexes), move it to the **crypto** shard, number 2. Crypto and commodity contracts trade
   there, and orders sent by a program can only use money that is already on it.
3. Create an API key in your real account. If it asks about permissions, allow reading and trading only, not transfers.
4. Run setup again and answer `live`:

```bash
ngwx-real setup
```

It should say `Shard 2 ... ready`. Currency contracts trade on shard 0 and are skipped if there is no money there, which is fine.

## 5. Start and stop
```bash
ngwx-real on
```
```bash
ngwx-real off
```

`off` stops new bets; any already open settle by themselves within 10 minutes. Deleting the API key on Kalshi's site also stops it.

## Watching it
| Command | Shows |
|---|---|
| `ngwx-real status` | on or off, bets, profit, and the room left before the limit |
| `ngwx-real report` | real bets against the paper version of the same bets |
| `ngwx-real log` | the latest activity |
| `ngwx-real update` | gets the newest version, and switches off until you turn it on again |

Results stay on the server, because this repository is public. The $150 limit is counted from the record on that server, so a new
server starts the count again.
