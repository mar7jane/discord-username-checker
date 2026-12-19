# 🔎 Discord Username Checker

<p align="center">
  <img src="https://img.shields.io/badge/version-1.0.0--alpha-5865F2?style=for-the-badge" alt="version 1.0.0-alpha">
  <img src="https://img.shields.io/badge/python-3.10%2B-57F287?style=for-the-badge" alt="python 3.10+">
  <img src="https://img.shields.io/badge/license-MIT-FEE75C?style=for-the-badge" alt="license MIT">
  <img src="https://img.shields.io/badge/ui-rich-EB459E?style=for-the-badge" alt="ui rich">
</p>

<p align="center">
  <b>Pattern-based checker for short Discord usernames. Honest. Resumable. Beautiful.</b>
</p>

---

## ✨ What is this?

A console tool that finds short Discord usernames that are still free.
Describe a pattern such as `**id` or `CVCV`. The tool generates every matching
name, checks them **one at a time**, and saves the free ones to `available.txt`.
It can also post them to your Discord channel through a webhook.

> 🎓 This is an **educational project** in **alpha**. It works, but expect rough
> edges, and read [Rate Limits & Ethics](#-rate-limits--ethics) before you start.

<p align="center"><img src="docs/img/menu.png" alt="main menu" width="560"></p>

---

## 🚀 Quick Start

### Prerequisites

- **Windows** with **Python 3.10 or newer** ([python.org](https://www.python.org/downloads/))
- **Git** (or download the repository as a ZIP)

> ⚠ When installing Python, tick **"Add Python to PATH"**.

### Setup

```powershell
git clone https://github.com/mar7jane/discord-username-checker.git
cd discord-username-checker

py -3 -m venv .venv
.venv\Scripts\Activate.ps1        # cmd.exe: .venv\Scripts\activate.bat
pip install -r requirements.txt
```

> 💡 If PowerShell says *"running scripts is disabled on this system"*, run
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again.

### Run

```powershell
python main.py
```

| Key | Action |
|:---:|--------|
| `1` | Check usernames by pattern |
| `2` | Check your own list from `names.txt` (one name per line, `#` for comments) |
| `3` | Pattern help |
| `0` | Exit |

Press **Ctrl+C** at any time: progress is saved, and running the same pattern
again lets you resume where you stopped.

---

## 🔤 Pattern Syntax

Usernames contain only lowercase letters `a–z` and are 2–32 characters long.

| Symbol  | Meaning                             | Options |
|:-------:|-------------------------------------|--------:|
| `*`     | any letter                          | 26      |
| `C`     | any consonant                       | 21      |
| `V`     | any vowel: `a e i o u`              | 5       |
| `a`–`z` | exactly that letter                 | 1       |

| Pattern | Examples          | Candidates |
|---------|-------------------|-----------:|
| `*id`   | aid, bid, … zid   | 26         |
| `**id`  | abid, zoid, …     | 676        |
| `CVC`   | bab, mir, zuz, …  | 2,205      |
| `CVCV`  | miro, kola, …     | 11,025     |
| `p**z`  | paaz … pzzz       | 676        |

You can also **exclude letters** (for example `qxw`). They are removed from
`*`, `C` and `V`, but never from letters you typed yourself.

---

## 🖥 Live Dashboard

<p align="center"><img src="docs/img/settings.svg" alt="check settings" width="760"></p>
<p align="center"><img src="docs/img/dashboard.svg" alt="live dashboard" width="760"></p>
<p align="center"><img src="docs/img/summary.svg" alt="final summary" width="760"></p>

<p align="center"><sub><b>Sample data</b> for illustration. Everything on the tool's side is instant: candidates are counted and generated on the fly, already-checked names are skipped, and results hit the disk the moment they arrive. The only bottleneck is Discord's rate limit.</sub></p>

- Results are written to disk **immediately**, so nothing is lost on a crash.
- Names checked before are **skipped**, even if they came from another pattern.
- When Discord asks the tool to wait, the dashboard shows a countdown.

| File            | Contents                                            |
|-----------------|-----------------------------------------------------|
| `available.txt` | free usernames                                      |
| `checked.txt`   | every name with a definite answer                   |
| `errors.txt`    | names that failed after 5 attempts                  |
| `progress.json` | where to resume; deleted when the check finishes   |

---

## 🔔 Webhook (optional)

1. In Discord: *Channel settings → Integrations → Webhooks → New Webhook*, copy the URL.
2. Copy `.env.example` to `.env` and paste it: `DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...`
3. Test it with `python output.py`.

Found names are sent in batches, and a summary is posted when the check ends.

> ⚠ Never commit `.env`: anyone with the URL can post to your channel.
> It is already listed in `.gitignore`.

---

## 🐢 Rate Limits & Ethics

The tool uses an **unofficial, undocumented** endpoint, the same one Discord's
sign-up form calls:

```
POST https://discord.com/api/v9/unique-username/username-attempt-unauthed
```

|    | What the tool does                                                    |
|:--:|-----------------------------------------------------------------------|
| ✅ | No account token: **not a selfbot**                                   |
| ✅ | **One request at a time**, adaptive delay                             |
| ✅ | Always waits as long as Discord asks (`retry_after` on HTTP 429)      |
| ❌ | No proxies, no IP rotation, no VPN tricks                             |
| ❌ | No parallel requests                                                  |

<p align="center"><img src="docs/img/rate-limit.svg" alt="real rate limit" width="760"></p>
<p align="center"><sub>Values from a <b>real run</b>: Discord asked the tool to wait 14 minutes right after the first request.</sub></p>

**Be realistic about speed.** Discord limits this endpoint strictly: after a
short burst it can block for **15–30+ minutes**, and the blocks get longer if
you keep going. In practice you check **a few names per hour**, not thousands.
The tool is great for small, targeted patterns, not for mass sniping.

Discord may change or remove the endpoint at any time, and automated use of
undocumented endpoints may go against Discord's Terms of Service.
**Use it responsibly and at your own risk.** All endpoint-specific code lives in
`query_discord()` and `parse_response()` in `checker.py`.

---

## 📁 Project Structure

```
main.py        entry point: menu, flow, main check loop
generator.py   pattern → letter sets → candidates; names.txt loading
checker.py     one Discord request, 429/error handling, adaptive delay
output.py      result files and the webhook
progress.py    progress.json save/load
ui.py          everything visual (rich): banner, menu, tables, dashboard
config.py      all settings and .env loading
tests/         plain-assert tests, no network:  python tests/test_checker.py
```

---

## 📄 License

[MIT](LICENSE) © 2026 mar7jane
