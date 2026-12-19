# Discord Username Checker

**Version 1.0.0-alpha.** This is an early release: it works, but expect rough edges.

A console tool that checks which short Discord usernames are still available.
Describe a pattern such as `**id` or `CVCV`. The tool generates every matching
name, checks them one at a time, and saves the free ones to a file. It can also
post them to a Discord channel through a webhook.

<!--
  SCREENSHOT: save a screenshot of the live dashboard as docs/screenshot.png
  and uncomment the line below.
![Live dashboard](docs/screenshot.png)
-->
*Screenshot coming soon.*

## Features

- **Pattern language** for short names. The tool counts the candidates before it
  starts and generates them lazily, so large patterns don't fill up memory.
- **Custom lists**: check your own names from `names.txt`.
- **Adaptive speed.** The tool speeds up while Discord allows it and backs off
  when it gets HTTP 429.
- **Results are written right away.** Each free name is flushed to disk as soon
  as it is found. Names checked before are skipped, even names from other
  patterns.
- **Resume after Ctrl+C.** Progress is saved after every name. Run the same
  pattern again and choose to continue.
- **Optional webhook**: found names are sent in batches as embeds, and a summary
  is posted at the end.
- **Live dashboard** built with [rich]: progress bar, counters, current delay,
  ETA, found names and a feed of recent checks.

## Installation (Windows)

You need **Python 3.10 or newer** (developed on 3.14) from
[python.org](https://www.python.org/downloads/).

```powershell
git clone https://github.com/<your-username>/discord-username-checker.git
cd discord-username-checker

# Create and activate a virtual environment
py -3 -m venv .venv
.venv\Scripts\Activate.ps1

# Install dependencies
pip install -r requirements.txt
```

> If PowerShell says *"running scripts is disabled on this system"*, run this
> once and try again:
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`
>
> In `cmd.exe`, use `.venv\Scripts\activate.bat` instead.

## Usage

```powershell
python main.py
```

Choose **1** to check a pattern, **2** to check `names.txt`, or **3** to see
help on patterns. Before the check starts, the tool shows a confirmation table
with the number of candidates, how many were already checked, 10 sample names
and a time estimate.

Press **Ctrl+C** at any time to stop. Progress is saved, the webhook gets a
summary, and the final table is printed.

### Pattern syntax

Usernames contain only lowercase latin letters `a–z` and are 2–32 characters
long.

| Symbol | Meaning                          | Options |
|:------:|----------------------------------|--------:|
| `*`    | any letter                       | 26      |
| `C`    | any consonant (uppercase C)      | 21      |
| `V`    | any vowel: a e i o u (uppercase V) | 5     |
| `a`–`z`| exactly that letter (lowercase)  | 1       |

| Pattern | Examples           | Candidates |
|---------|--------------------|-----------:|
| `*id`   | aid, bid, … zid    | 26         |
| `**id`  | abid, zoid, …      | 676        |
| `CVCV`  | miro, kola, …      | 11 025     |
| `p**z`  | paaz … pzzz        | 676        |
| `CVC`   | bab, mir, zuz, …   | 2 205      |

You can also exclude letters, for example `qxw`. They are removed from `*`, `C`
and `V`, but never from letters you typed explicitly.

### Your own list

Create `names.txt` next to `main.py`, one name per line. Empty lines and lines
starting with `#` are ignored. Invalid names are reported with their line
numbers and skipped.

## Output files

All files are created next to `main.py`. Git ignores them.

| File            | Contents                                                       |
|-----------------|----------------------------------------------------------------|
| `available.txt` | Free usernames, one per line                                   |
| `checked.txt`   | Every name that got a definite answer: `name<TAB>result`       |
| `errors.txt`    | Names that could not be checked after 5 attempts, with a reason |
| `progress.json` | Where to resume the current pattern; deleted when it finishes  |

## Webhook (optional)

1. In Discord, open *Channel settings → Integrations → Webhooks → New Webhook*
   and copy its URL.
2. Copy `.env.example` to `.env` and paste the URL:
   ```
   DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
   ```
3. Test it: `python output.py` sends a sample message.

`.env` is listed in `.gitignore`. Never commit your webhook URL: anyone who has
it can post to your channel.

## About the endpoint and rate limits

This tool uses an **unofficial, undocumented Discord endpoint**, the one the
sign-up form calls to check whether a username is taken:

```
POST https://discord.com/api/v9/unique-username/username-attempt-unauthed
{"username": "<name>"}
```

- No account token is used, so this is **not a selfbot**.
- The tool **deliberately runs without proxies, IP rotation or parallel
  requests**. It sends one request at a time and always waits as long as Discord
  asks (`retry_after` on HTTP 429).
- Discord rate-limits this endpoint strictly. After a burst of requests it can
  ask you to wait **15 minutes or more**. The dashboard shows a countdown, and
  you can press Ctrl+C and resume later. Large patterns can take many hours.
- Discord may change or remove the endpoint at any time. All endpoint-specific
  code lives in `query_discord()` and `parse_response()` in `checker.py`.
- Automated use of undocumented endpoints may go against Discord's Terms of
  Service. Use the tool responsibly and at your own risk.

## Configuration

All delays, limits and file names live in [`config.py`](config.py). All colors
and icons live in the `THEME` block at the top of [`ui.py`](ui.py).

## Project structure

```
main.py        entry point: menu, flow and the main check loop
generator.py   pattern → letter sets → candidates; names.txt loading
checker.py     one Discord request, 429/error handling, adaptive delay
output.py      result files and the webhook
progress.py    progress.json save/load
ui.py          everything visual (rich): banner, menu, tables, live dashboard
config.py      settings and .env loading
tests/         plain-assert tests (no network)
```

## Running the tests

The tests don't make any network requests:

```powershell
python tests/test_generator.py
python tests/test_checker.py
python tests/test_output.py
python tests/test_progress.py
```

## License

[MIT](LICENSE)

[rich]: https://github.com/Textualize/rich
