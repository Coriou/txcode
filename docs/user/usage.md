# Usage and limits

Track token usage, cache hit rates, estimated API-equivalent costs, and pooled subscription quotas across all connected environments.

- **Open Usage**: Click **Usage** in the sidebar, press `mod+u` (web/desktop outside terminals), or pick **Usage** on mobile.
- **Quick shortcuts** (web/desktop on Usage): `C` (Cost), `T` (Tokens), `L` (Limits), `mod+Shift+1/2/3/4` (24h / 7d / 30d / 90d), `Esc` (back).

## Understand your usage

Usage aggregates history across Codex, Claude Code, Grok Build, OpenCode, Antigravity, Oh My Pi, Pi, and Muse Code from your selected environments. Estimates reflect API-equivalent rates (not your subscription bill); **Premium** shows Fast/Ultrafast surcharge, and **Other** shows unsplit provider-reported costs.

- **Cache savings** compare the price of cached input with the full input price. A provider can report the total charge even when those rates are missing. Usage then shows **Unavailable** for savings. A partial amount covers only the cached input with known rates.
- **Usage access**: Tx Code reads an agent's local history only for agents you have turned on and allowed. The first time you open Usage, it asks which agents to include; change your answer per agent in **Settings → Providers → Usage access** (web/desktop). Grok Build, OpenCode Go, and Antigravity limits, Claude reset credits, and matching Claude limits to your account read the agent's sign-in, so they also wait for this permission.
- **Retention**: Servers keep scanned usage history for **92 days** by default (preserving Claude history after Claude's 30-day cleanup). Change `usageHistoryRetentionDays` in `<t3-home>/userdata/settings.json` (e.g. `365` or `"unlimited"`; views show up to 90 days).
- **Legacy Grok Build ACP**: Usage history stays visible for instances previously granted usage access.
- **Custom data directories**: Honors `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `GROK_HOME`, `PI_CODING_AGENT_DIR` / `PI_CODING_AGENT_SESSION_DIR`, `OPENCODE_DATA_DIR`, `ANTIGRAVITY_DATA_DIR`, and `XDG_DATA_HOME` (Muse). Use absolute or `~/` paths. Set `T3CODE_HOST_ID` to pin a container's host identity.
- **Exclusions**: Codex and Claude Code 2.0.63+ text-generation runs (titles, commits, PR text, review guides) are not included.

Oh My Pi reads its native session history, including subagent sessions, from `~/.omp/agent/sessions`,
the `sessions` directory under `PI_CODING_AGENT_DIR`, or `$XDG_DATA_HOME/omp/sessions` once its data
has been migrated there. A `--profile` launch argument or `OMP_PROFILE` reads that profile's store,
`PI_CONFIG_DIR` renames the config directory, and `PI_CODING_AGENT_SESSION_DIR` (or a `--session-dir`
launch argument) overrides the session directory. Pointing Pi and Oh My Pi at one store with
`PI_CODING_AGENT_DIR` counts those sessions under both providers.

## Read usage from the CLI

Run these commands on the machine hosting your Tx Code server. Each prints one JSON object for the running local environment. Use `--base-dir /path/to/t3-home` or `T3CODE_HOME` to select another local server.

```sh
t3 usage limits
t3 usage tokens
t3 usage cost --since 2026-09-01 --until 2026-09-26
```

`limits` reads cached quotas, counts duplicate accounts once, and reports remaining percentages, reset times, and when each account was checked. HTTP quotas appear under `quotaSources`. Check `notices` for failed readings. The command never refreshes providers or spends reset credits.

`tokens` and `cost` report daily totals by model. Each date defaults to today in UTC. Both dates are inclusive. Token totals count reasoning tokens once. Costs estimate what the same usage would cost at API rates. In `cost`, check `cacheSavingsStatus` before using `cacheSavingsUsd`. Check `unpricedRecords` for records with no known price and `accessRequests` for providers awaiting usage access in the app.

## Custom model prices and filtering

- **Custom prices & model mapping**: Open the environment dropdown on **Usage → Model prices** (or click **Set price** on an unpriced model) to set USD per million input/output/cache tokens, or set **Map to** to merge a preview/alias model ID into a target model's totals.
- **Filter models**: Add `usageModelFilter` to `<t3-home>/userdata/settings.json` (applied before **Map to**):

```json
{
  "usageModelFilter": {
    "include": [{ "provider": "claude", "model": "orbit-1" }, { "model": "orbit-2" }],
    "exclude": [{ "model": "drift-9" }]
  }
}
```

## Subscription limits

**Usage → Limits** pools subscription quotas per provider across connected environments and hubs (deduplicating the same account signed in on multiple machines).

- **In chat**: Run `/usage-limits` in the composer to view the current model's snapshot without running the agent, or enable **Settings → Appearance → Thread details → Usage limits** (web/desktop). Drag the grip at an item's left edge to move it on the thread details card.
- **Reset credits**: Click an account segment/row to inspect plan details and redeem banked Codex/Claude reset credits via **Use reset** (Claude resets unavailable on macOS Keychain logins).
- **Provider notes**:
  - **OpenCode**: OpenCode 2 servers with usage reporting show Go allowances and Console budgets for the connected workspace. Local servers can also report Go usage from a Go API key (`OPENCODE_API_KEY`).
  - **Grok Build**: Reports monthly Auto + API quotas via `CURSOR_AUTH_TOKEN` or default-endpoint sign-in/`CURSOR_API_KEY`.
  - **Antigravity**: Google sign-ins report the Gemini and Claude/GPT 5-hour and weekly limits through `agy usage`, which needs Antigravity 1.5.22 or newer. The same Google account is not matched across environments, so it can appear once per environment.
  - **Muse Code**: Reports session/weekly limits after running in a thread (not persisted across restarts).
  - Pure API-key accounts generally do not report subscription limits.
- **Mobile widget**: Add the **Subscription usage** widget on iOS or Android to monitor Codex and Claude quotas from your home screen.

## Connect a CLIProxyAPI hub

Open **Settings → Providers → Usage providers → Add hub**, choose the environment, and enter the hub URL and management key. Pools Codex, Claude, and Grok accounts under **Usage → Limits** (including Codex **Use reset**). Configure the provider's endpoint to the same URL if you want threads to display that hub's limits.

## Connect an HTTP quota source

Open **Settings → Providers → Usage providers → Add HTTP source** with a GET endpoint (and optional bearer token) returning:

```json
{
  "version": 1,
  "accounts": [
    {
      "id": "primary",
      "label": "My coding plan",
      "providerInstanceId": "work-codex",
      "windows": [
        {
          "id": "monthly",
          "kind": "monthly",
          "label": "Monthly budget",
          "usedPercent": 35,
          "resetsAt": "2026-12-01T00:00:00Z"
        }
      ]
    }
  ]
}
```

`kind` is `session`, `weekly`, `monthly`, or `other`. Setting `providerInstanceId` binds the quota windows to that instance's thread details card.

## Usage feed

Tx Code serves your limits and the last 90 days of spend as read-only JSON, for a phone widget or script on your [Tailscale](https://tailscale.com) network. It covers the Mac it runs on, not connected environments. Share it once:

```sh
tailscale serve --bg --set-path /usage.json http://127.0.0.1:3770
```

Then read `https://<machine>.<tailnet>.ts.net/usage.json`. To turn it off, run `tailscale serve --https=443 --set-path=/usage.json off`.

- **Who can read it**: People signed in to your tailnet whose access rules reach this Mac, and anyone you share this Mac with in Tailscale. Tagged devices are refused. Do not use Tailscale Funnel; the feed refuses its requests.
- **When it answers**: The Mac must be awake with Tx Code running. Only the server using the default `~/.txcode` folder serves the feed.
- **How fresh it is**: The feed refreshes data older than 5 minutes when you request it. If a refresh is slow, you get the last known values and the next read has the new ones.
- **What it leaves out**: Emails, plans, file paths, and HTTP quota sources. It does include the names you give providers in **Settings → Providers**. A limit's label can name the model family it applies to.

```json
{
  "version": 1,
  "generatedAt": "2026-03-02T09:30:00.000Z",
  "timeZone": "Europe/Paris",
  "limits": [
    {
      "provider": "codex",
      "name": "Codex",
      "accounts": 1,
      "bankedResets": { "available": 1, "nextExpiresAt": "2026-03-20T00:00:00.000Z" },
      "checkedAt": "2026-03-02T09:28:00.000Z",
      "windows": [
        {
          "id": "weekly",
          "kind": "weekly",
          "label": "Weekly",
          "remainingPercent": 64,
          "pace": "under",
          "paceRemainingPercent": 42,
          "windowMinutes": 10080,
          "resetsAt": "2026-03-05T08:00:00.000Z",
          "resets": [{ "at": "2026-03-05T08:00:00.000Z", "restoresPercent": 36 }],
          "byAccount": [
            {
              "name": "Codex",
              "remainingPercent": 64,
              "pace": "under",
              "paceRemainingPercent": 42,
              "resetsAt": "2026-03-05T08:00:00.000Z",
              "bankedResets": { "available": 1, "nextExpiresAt": "2026-03-20T00:00:00.000Z" },
              "checkedAt": "2026-03-02T09:28:00.000Z"
            }
          ]
        }
      ]
    }
  ],
  "days": [
    {
      "day": "2026-03-02",
      "providers": [
        {
          "provider": "codex",
          "name": "Codex",
          "costUsd": 4.2,
          "tokens": 1250000,
          "inputTokens": 90000,
          "outputTokens": 10000,
          "cacheReadTokens": 1150000,
          "cacheWriteTokens": 0
        }
      ]
    }
  ]
}
```

Limits match **Usage → Limits**, with the accounts of one provider pooled:

- `pace` is `ahead` when you use quota faster than time passes, `under` when slower, and `on` within 5 points. `paceRemainingPercent` is what would be left at an even pace. Both are `null` when the provider reports no reset time or window length, and for a session blocked by a spent weekly limit.
- `resetsAt` is the next reset, preferring one that gives quota back. `resets` lists each account's reset with the share of the pool it restores. A time in the past means the reading predates that reset.
- `bankedResets` counts the reset credits you can redeem in Tx Code.
- `byAccount` gives the same figures for each account on its own, next reset first.

`days` runs oldest to newest, and is `null` while spend cannot be read. `tokens` is the sum of the four counts after it. `inputTokens` leaves out cached input, and `outputTokens` includes reasoning. Grok Build appears as `cursor`. Check `checkedAt` and `resetsAt` before trusting a limit: an old reading is still sent.

### Optional local network access on macOS

A reader on the same subnet can fetch the same JSON without Tailscale. Use a client that supports TLS 1.2 with `ECDHE-PSK-CHACHA20-POLY1305` and send `GET /` to the Mac’s private IPv4 address on port 3771.

Create `~/.txcode/usage-feed-lan` with mode `0600` under your own account. On the first line put the router’s LAN hardware address in colon-separated hex. Add one line per reader with an opaque ID (1–64 letters, digits, underscores or hyphens), one space and a unique, randomly generated 32-byte key encoded as 64 hex digits. Transfer the ID and key privately. The ID is visible during the handshake.

One invalid line or a busy port 3771 leaves the local feed off for all readers.

Remove a line to revoke access or delete the file to turn the listener off. Tx Code checks every five seconds and before sending data. The router address helps detect network changes, but another router can copy it. Keep keys private and never forward this port.
