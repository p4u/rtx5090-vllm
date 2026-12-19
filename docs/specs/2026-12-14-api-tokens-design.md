# API tokens: design

Status: audited (2026-12-14)   Class: architectural
Owner decisions so far (2026-12-14):
- The model's direct port gets an internal key that only the UI knows. Every
  client goes through the proxy. The current token is migrated as an
  unrestricted token.
- Tokens are stored in plaintext in `ui/data/state.json` and can be shown
  again from the UI, as today.
- Restrictions are expiry, time windows and an enable switch, plus a rate
  limit (requests per minute), a token quota (per day or month) and a cap on
  concurrent requests. There is no IP allowlist.
- 2026-12-14: owner said "go ahead" on the design summary; audit findings F1–F18 folded in, none changes owner intent.

## Problem

The OpenAI proxy accepts exactly one bearer token (`ui/app.py:102-106`,
`state.json["api_token"]`). Every client shares it, so the owner has these
problems:
- They cannot give someone access for a limited time or for certain hours.
- They cannot revoke one client without breaking all of them (renewing is
  all or nothing, `ui/app.py:490-493`).
- They cannot see who uses the API, or how much.

The same token is also the model container's own API key (`ui/app.py:388`,
`up.sh:102`). Anyone holding it can call the model's direct port, which
bypasses the proxy.

## Goals

1. **Tokens.** The UI can hold any number of named tokens. Each one can be
   created, edited, enabled or disabled, rotated (new secret, same identity
   and stats) and deleted from a new **Tokens** tab.
2. **Restrictions.** Each token can carry any combination of these, all
   enforced by the `/v1` proxy:
   - an expiry time;
   - time windows: sets of weekdays plus an hour range, in a named IANA
     timezone (presets "Always", "Weekends", "Weekdays");
   - a rate limit in requests per minute;
   - a cap on concurrent requests;
   - a quota of LLM tokens per day or per month.
3. **Monitoring.** The Tokens tab shows the following:
   - each token's status (active, disabled, expired, outside its hours,
     quota exhausted);
   - its totals: requests, prompt tokens, completion tokens, errors and
     denials by reason;
   - when it was last used, and from which IP;
   - hourly usage charts for 24 hours, 7 days and 30 days;
   - a log of recent requests.
4. **No bypass for UI-managed models.** A model container created by the UI or by
   `make`/`up.sh` after the upgrade accepts only `upstream_key` on its direct port.
   Containers created before the upgrade keep their old key until they are re-created
   by `run.sh` (a `docker restart`, the watchdog and a reboot do not re-create them).
   Manual `./run.sh` launches are out of scope: they use `VLLM_API_KEY` from `.env`, or
   no key, as today.
5. **Seamless upgrade.** Existing clients keep working through the proxy
   without any change.

## Non-goals

- An IP or CIDR allowlist; the owner chose not to have one.
- Hashing tokens; the owner chose plaintext so tokens can be shown again.
- Per-token model scopes. Only one model is served at a time.
- Usage accounting for the session-gated Chat tab (`/api/chat`). It uses the
  login session, not a token.
- Storing or logging request or response bodies. The request log records
  metadata only.
- A time-series database. Hourly buckets are kept for 31 days in a JSON
  file.
- Exact token counts for a stream that ends without the engine's usage (client abort,
  upstream error). Such a request is charged a floor estimate, see "Usage capture".

## Current state

**The token gate and the API token**
- `ui/app.py:102-106`: `require_token` compares the bearer token against
  `state.load()["api_token"]` with `hmac.compare_digest`. It reads
  `state.json` from disk on every `/v1` request.
- `ui/app.py:484-493`: `GET /api/token` returns the token and
  `POST /api/token/renew` replaces it. Both are session-gated.
- `ui/static/app.js:517-601` and `ui/static/index.html:55-77`: the "API
  access" panel on the Manage tab (show, copy and renew the token, plus a
  curl example).
- `ui/state.py:29-35`: `api_token` is generated on first boot (`_default_state`).
  `load()` (`ui/state.py:38-55`) fills in missing keys. `update()`
  (`ui/state.py:70-75`) does load, modify and save in separate lock
  acquisitions, so two concurrent updates can lose one write.

**How the token reaches the model container**
- `ui/app.py:388`: `launcher.start(..., api_key=st["api_token"])`. run.sh
  forwards that key into the container (`VLLM_API_KEY`, `LLAMA_API_KEY` or
  `BASALT_API_KEY`).
- `up.sh:102` reads `api_token` from `state.json` for `make`-launched
  models.
- `ui/app.py:140-146`: the proxy authenticates upstream with the key the
  container was launched with, read through `docker inspect`. This is
  independent of the UI token.

**The proxy**
- `ui/app.py:962-996`: the `/v1/{path}` proxy streams bytes through
  untouched (`aiter_raw`). The one exception is POSTs to strict engines,
  whose `model` field `_pin_model` rewrites after reading the whole body.

**Process model and existing UI patterns**
- The UI is one uvicorn process (`ui/serve.py:88-100`), so per-process
  in-memory counters are authoritative.
- The UI container has tzdata (`zoneinfo.ZoneInfo("Europe/Madrid")` resolves
  inside `vllm-ui`).
- The Monitor tab draws its charts by hand in SVG (`ui/static/app.js:618+`),
  with no chart library. The UI must work on an isolated VPN.

**How the engines report usage in a stream (measured 2026-12-14)**
- Basalt puts `usage` in its last chunk even when the client does not ask
  for it.
- With `stream_options.include_usage: true`, Basalt and vLLM send an extra
  chunk with `"choices": []` and `usage` set.
- vLLM sends no usage in a stream unless the client asks for it.
- A non-streamed response has `usage` in its JSON body.

## Design

### Modules

- **`ui/tokens.py`** (new): the token store, validation, the access
  decision, the limiters and usage accounting. It is pure logic with no
  FastAPI imports, so `unittest` can test it.
- **`ui/state.py`**:
  - adds `mutate(fn)`, which runs a read-modify-write under one lock
    acquisition;
  - honours the `VLLM_UI_DATA_DIR` env override, so tests never touch the
    real `ui/data`;
  - runs the migration described below.
- **`ui/app.py`**:
  - `require_token` is replaced by the token store's access check;
  - the proxy records usage and handles `include_usage`;
  - the new `/api/tokens*` endpoints are added;
  - `/api/token` and `/api/token/renew` are removed.
- **`ui/serve.py`**: the TLS demux records the real peer for each spliced connection in
  a module-level dict `PEERS[local_port_of_the_upstream_socket] = peer_ip`
  (`up_w.get_extra_info("sockname")[1]` → `writer.get_extra_info("peername")[0]`),
  removed when the splice ends. serve.py and the app share one process.
- **`ui/static/*`**: the new Tokens tab. The Manage tab's API access panel
  keeps the URL and curl example, and links to the Tokens tab in place of
  the token row.
- **`up.sh`**: reads `upstream_key`, and falls back to `api_token` when the state has no
  `upstream_key` (a UI still running the old code). When it finds neither and
  `VLLM_API_KEY` is empty, it stops before starting a model and says to restart the UI
  (`make ui`); it no longer starts a tokenless model with a warning.
- **Documentation and comments**: README (API access, security section, `make`
  paragraph) and CLAUDE.md ("Web UI" contracts); the help text in `index.html` about the
  direct port; the comments at `ui/app.py:1-12` and `:141-144`, `ui/state.py:1-14`,
  `ui/vllm_mgr.py:353-357`, `run.sh:887-888` and `up.sh:98-103`, which describe the
  shared token. `showTab` (`ui/static/app.js:606`) gains the new tab name.

### Persisted format (`ui/data/state.json`)

Two keys are added and one is removed:

```jsonc
{
  "upstream_key": "<token_urlsafe(32)>",   // the model container's API key; never shown in the UI
  "tokens": [ Token, ... ],
  // "api_token" is removed by the migration
  "session_secret": "...", "overrides": {...}, "last_model": "...", "serve_bind": {...}
}
```

```jsonc
Token = {
  "id": "tok_<8 hex>",                // stable; usage is keyed by it
  "name": "pi laptop",                // 1–64 chars, any text
  "secret": "sk-vl-<token_urlsafe(32)>",  // migrated token keeps its old value (no prefix)
  "created": 1797285160,              // epoch seconds
  "enabled": true,
  "expires": null | 1800000000,       // epoch seconds, UTC; denied at or after it
  "tz": "Europe/Madrid",              // IANA zone for windows and quota periods; default "UTC"
  "windows": null | [                 // null or [] = any time; else allowed if ANY window matches
    {"days": [5, 6], "start": "00:00", "end": "24:00"}   // days: 0=Mon … 6=Sun
  ],
  "rate_per_min": null | 1..10000,
  "max_concurrent": null | 1..64,
  "quota": null | {"period": "day" | "month", "tokens": 1..10^12},
  "note": ""                          // ≤ 500 chars
}
```

**Window semantics**
- `start` and `end` are `"HH:MM"` in the token's timezone. `start` is
  inclusive and `end` is exclusive.
- `"24:00"` is allowed only as an end time. Equal start and end times are
  invalid.
- When `end < start`, the window crosses midnight. Its `days` are the days
  it starts on: Friday 22:00–02:00 covers Friday 22:00 to Saturday 02:00.
- Daylight-saving time follows the zone's rules through `zoneinfo`.

**Usage** is stored in its own file, `ui/data/usage.json`, so that frequent
writes never touch `state.json`:

```jsonc
{ "<token id>": {
    "requests": 0, "ok": 0, "errors": 0,          // errors = upstream status >= 400 or upstream unreachable
    "denied": {"<reason>": 0},
    "prompt_tokens": 0, "completion_tokens": 0,
    "last_used": null | epoch, "last_ip": "", "last_ua": "",   // ua truncated to 200 chars
    "hours": {"<UTC hour epoch>": [requests, prompt, completion]},   // pruned to the last 31 days
    "period": {"key": "2026-12-14" | "2026-12", "tokens": 0}         // quota counter, key in the token's tz
} }
```

- The file is written atomically (a tmp file, then `os.replace`) at most
  every 30 s while it has unsaved changes, and once more on shutdown.
  Losing up to 30 s of counters in a crash is acceptable.
- Deleting a token deletes its usage. Rotating a token keeps its usage.
- When the token's timezone has moved into a new period (day or month), the
  `period.key` changes and the quota counter resets.
- `requests` and the hour buckets count accepted requests only; denials are counted in
  `denied` alone. `ok` + `errors` = `requests` once every request has finished.
- Usage is charged when the request finishes, to the hour and the quota period current
  at that moment.
- A request in flight when its token is disabled, rotated or deleted runs to the end.
  It is charged if the token id still exists and dropped otherwise.
- One task started from the app's start-up hook writes the file. The write on shutdown
  is best effort: a container killed while a stream is open loses up to 30 s.

The request log is two in-memory rings, cleared when the UI restarts, like `HISTORY`:
the last 1,000 requests that named a known token, and the last 100 that did not
(`token_id` null). Each entry holds
`ts, token_id, method, path, status, prompt, completion, estimated, ms, ip, reason`.
`path` is the URL path without the query string, truncated to 200 characters. The
bearer of an unknown-token request is never stored, in whole or in part.
`reason` is the denial reason or null.

**Client IP.** `ip` is `serve.PEERS.get(request.client.port)` when
`request.client.host` is loopback and TLS is active, else `request.client.host`.
`X-Forwarded-For` is never read: it is client-controlled. Behind a fronting reverse
proxy the IP is therefore the proxy's; that is a documented limit.

### Access decision (`/v1/*`)

The check runs in this order, and the first failure wins:

| check | response |
|---|---|
| missing bearer, or it matches no token's `secret` | 401 `invalid_api_key` |
| `enabled` is false | 403 `token_disabled` |
| now ≥ `expires` | 403 `token_expired` |
| `windows` is set and none matches now in `tz` | 403 `outside_allowed_hours` |
| the quota counter for the current period ≥ `quota.tokens` | 429 `quota_exceeded`, with `Retry-After` set to the seconds until the period resets |
| the requests accepted in the last 60 s ≥ `rate_per_min` | 429 `rate_limited`, with `Retry-After` set to the seconds until the oldest of them leaves the window |
| the requests in flight ≥ `max_concurrent` | 429 `too_many_concurrent`, with `Retry-After: 1` |

**Error bodies** use OpenAI's shape:
`{"error": {"message": <human text>, "type": "invalid_request_error" | "rate_limit_error", "code": <code above>}}`.
- 401 responses also carry `WWW-Authenticate: Bearer`.
- Messages name the limit, for example "allowed Mon–Fri 18:00–21:00
  Europe/Madrid", but never another token's data.

**Token lookup.** A bearer longer than 256 characters is 401 without comparison.
Otherwise it is compared as UTF-8 bytes with `hmac.compare_digest` against **every**
token's secret, with no early exit, so the time taken doesn't reveal which tokens
exist. The store holds at most 200 tokens; creating more returns 422.

**What counts toward each limit.**
- An accepted request counts toward the rate limit and the in-flight count.
- A denied request is logged and counted under `denied[reason]` on the
  token it named. An unknown bearer isn't attributed to any token; it goes
  in the log with a null `token_id`.
- Each accepted request gets one `release()` callable from the token store. It is
  idempotent (a second call does nothing), synchronous, and does three things: it
  decrements the in-flight count, charges usage, and appends the log entry.
  It is called from exactly these places:
  1. an `except BaseException` around everything in the handler between the access
     check and `return StreamingResponse(...)` (covers `ClientDisconnect` while reading
     the body, an unreachable upstream, and the 503 returns), which re-raises;
  2. the `finally` of the body generator (normal end, upstream read error, cancellation
     on client disconnect). No `await` may appear in that `finally`: it runs inside a
     cancelled scope;
  3. the response's `BackgroundTask`, after `upstream.aclose()`, as the backstop for a
     generator that was never started.
  `upstream.aclose()` stays in the `BackgroundTask`, as today.
- A client that disconnects while a non-streamed request is still generating keeps its
  slot until the engine answers: the handler is not cancelled and the GPU is still busy.
- The quota is checked before a request and charged after it. Requests
  already in flight can therefore overshoot the quota by their own usage,
  as in LiteLLM. Tokens are charged as `prompt_tokens + completion_tokens`
  from the response's `usage`.

**Every path counts.** All `/v1/*` paths go through the same check,
including `GET /v1/models`.

### Usage capture in the proxy

**One parse decides.** For every POST the proxy reads the whole body and tries
`json.loads` on it, whatever the `Content-Type`. If it parses to an object:
- `stream` must be absent, `null`, `true` or `false`; `stream_options` must be absent,
  `null` or an object. Anything else is answered by the proxy with 400
  `invalid_request_error` (code `invalid_stream_flag`) and counts as a request.
- if `stream` is `true` and the path is `chat/completions` or `completions`, the proxy
  sets `stream_options.include_usage = true`, and remembers whether the client had
  already set it (`client_asked`).
- the proxy forwards `json.dumps(payload)` (never the original bytes) and drops
  `Content-Length`. `_pin_model` works on the same parsed object, so the body is
  parsed and serialized once.
A body that is not a JSON object is forwarded byte-exact, as today, and is accounted from
the response alone.

**Upstream encoding.** Every `/v1` request is sent upstream with
`Accept-Encoding: identity`, replacing the client's header (httpx would otherwise add
`gzip, deflate, br`). A response that still carries `Content-Encoding` is forwarded
unparsed and charged the floor estimate below.

**Reading the response.** The response `Content-Type` decides, not the request:
- `text/event-stream`: parsed as SSE (see "SSE parsing"). The last `usage` object seen
  is remembered. If `client_asked` is false, an event whose JSON has `"choices": []` and
  a non-null `usage` is dropped; every other event is forwarded unchanged.
- `application/json`: forwarded as it arrives. The proxy keeps the first 8 MiB and
  always the last 64 KiB. `usage` is read from the full copy when it fits, else from the
  last `"usage":{...}` object in the tail.
- anything else: forwarded unparsed, 0 tokens (not a completion).

**SSE parsing.**
- An event ends at the first of `\n\n`, `\r\n\r\n` or `\r\r`. Bytes are forwarded
  exactly as received, one whole event per write; nothing is re-encoded.
- An event's payload is the `data:` lines joined with `\n`. A payload that is not a
  JSON object (`[DONE]`, a comment, anything unparsable) is forwarded unchanged.
- If the buffered partial event passes 1 MiB, the proxy flushes the buffer and forwards
  the rest of the response as raw bytes, unparsed; the request is charged the floor
  estimate.
- Parsing applies to every SSE response, injected or not. Only the drop rule depends on
  `client_asked`.
- Usage is read as `prompt_tokens` or `input_tokens`, and `completion_tokens` or
  `output_tokens`; a missing side is 0. For the Responses API the object is at
  `response.usage` of the `response.completed` event.
- Injection is limited to paths ending in `/chat/completions` or `/completions`.
  llama-server's streaming usage shape is re-measured and recorded here before any
  `RUNTIME=llamacpp` entry is added.

**Floor estimate.** When a completion response (2xx on a POST) ends, for any reason,
without a usable `usage`, the request is charged
`prompt = request_body_bytes // 4` and `completion = number of SSE data events
forwarded` (0 for a non-streamed response), and its log entry carries
`"estimated": true`. Usage values that are not non-negative integers are treated as
missing.

### Management API (session-gated, JSON)

| method | path | does |
|---|---|---|
| GET | `/api/tokens` | Lists the tokens **without** `secret`. Each has a `prefix` (its first 10 chars), a computed `status` (`active`, `disabled`, `expired`, `outside_hours`, `quota_exhausted`), `in_flight`, its usage totals, 24 h totals and the quota period's usage. |
| POST | `/api/tokens` | Creates a token and returns the full token with `secret`. |
| GET | `/api/tokens/{id}/secret` | Returns `{"secret": ...}`. |
| PATCH | `/api/tokens/{id}` | Updates any field except `id`, `secret` and `created`, and returns the token without `secret`. |
| POST | `/api/tokens/{id}/rotate` | Generates a new `secret` and returns it. The old secret stops working immediately. |
| DELETE | `/api/tokens/{id}` | Removes the token and its usage. |
| GET | `/api/tokens/usage?range=24h\|7d\|30d[&token=id]` | Returns `{"buckets": [[hour_epoch, requests, prompt, completion], ...]}`, filling empty hours with zeros. |
| GET | `/api/tokens/requests?[token=id&]limit=1..1000` | Returns the newest log entries first. |

**Validation.** Input is validated on the server. A bad value returns 422
with the field name. The rules are:
- `name` must be between 1 and 64 characters.
- `tz` must be in `zoneinfo.available_timezones()`, excluding `localtime`, `Factory`
  and names without a `/` other than `UTC`. `GET /api/tokens` returns that list as
  `timezones`; the form's selector is filled from it and defaults to the browser's zone
  when listed, else `UTC`.
- `days` must be a non-empty subset of 0 to 6.
- Times use `HH:MM` 24-hour notation.
- Integers must stay within the bounds above.
- `expires` is an integer or null.
- Unknown fields are rejected.
- PATCH is a shallow merge: a key that is present replaces the stored value whole
  (`windows` and `quota` are replaced, never merged); an absent key is left alone.
- Integers are JSON integers; booleans and floats are rejected where an integer is
  expected, and integers where a boolean is expected.
- `name` is stripped and must then be 1-64 characters with no control characters;
  names need not be unique. `note` is a string of at most 500 characters.
- `windows` holds at most 16 entries. `start` is `00:00`-`23:59`, `end` is
  `00:01`-`24:00`.
- `expires` may be any integer from 0 to 4102444800 (2100-01-01); a past value is
  accepted and the token shows as expired.
- Changing `tz` or `quota.period` changes the period key, which resets the quota
  counter. Changing only `quota.tokens` does not.

**Concurrency.** Every change goes through `state.mutate`, and the
in-memory token store is swapped in only after the save succeeds.

### Frontend: Tokens tab

The new tab sits between Monitor and Chat. It uses the existing CSS and
tokens and the hand-rolled SVG chart code, with no new library. It contains:

**Token table.** Each row shows:
- the name and a masked prefix, with Show and Copy (the secret is fetched
  on demand);
- a status badge, with an icon and text, never color alone;
- a one-line summary of the restrictions, for example "Weekends · 60/min ·
  1M tokens/day · expires 2027-01-31";
- requests and tokens over 24 hours, and a quota bar when a quota is set;
- when it was last used (relative time and IP);
- the actions Edit, Enable/Disable, Rotate and Delete. Rotate and Delete ask
  for confirmation and say the old secret stops working at once.

**Create and edit form.**
- A name and a note.
- The expiry, picked as a local date and time and sent as epoch seconds; or
  "never".
- A timezone selector, defaulting to the browser's zone when listed, else UTC.
- A time-window editor:
  - presets Always, Weekends, Weekdays, Weekday evenings 18:00–21:00 and
    Custom;
  - weekday chips plus from and to times;
  - more than one window allowed.
- Rate per minute, maximum concurrent requests, and a quota with its period
  and number of tokens.

On create, the full secret is shown with a Copy button.

**Usage section.**
- Range buttons for 24 h, 7 d and 30 d, and a token filter (all tokens or
  one).
- Two charts, one series each: requests per hour, and LLM tokens per hour
  (prompt plus completion).
- The recent-requests table, filterable by token: time, token, path,
  status, tokens, duration, IP and denial reason.

**Rendering.** Every value from the API (`name`, `note`, `path`, `ip`, `last_ua`,
`reason`) reaches the DOM through `textContent` or `setAttribute` only. The Tokens tab
adds no `innerHTML` with API data.

### Migration (in `state.load()`)

`_default_state()` loses `api_token` and gains `upstream_key` (a random
`token_urlsafe(32)`) and `tokens` (`[]`). `load()` then works in this order, under the
lock:
1. Read the file. If the file is missing, the state is `{}` (fresh install).
2. If the state has no `tokens` key:
   a. if the file existed, copy it to `state.json.bak-pre-tokens` (mode 0600) unless
      that file already exists;
   b. if `api_token` is present and non-empty, set `tokens` to one token
      `{name: "default (migrated)", secret: <api_token>, enabled: true, tz: "UTC"}`
      with no restrictions; otherwise set `tokens` to one new unrestricted token
      named "default", so a fresh install can still be used from the first screen;
   c. delete `api_token`.
3. Fill missing default keys (this creates `upstream_key`).
4. Save atomically if anything changed.

A state that already has `tokens` is never migrated again; a stray `api_token` in it is
ignored and left alone.

`ui/app.py:388` passes `api_key=st["upstream_key"]`; `state.renew_token()` is deleted.

### Alternatives considered

| Option | Why not |
|---|---|
| A separate gateway (LiteLLM proxy) in front of the model | A new container, a database and its own UI. That duplicates the proxy and the UI's session model. Restrictions on time windows are not built in. |
| Enforcing restrictions at the engine | vLLM, Basalt and llama.cpp accept one static key. None of them has per-key policy. |
| Always forwarding injected usage chunks, never stripping them | Clients that never asked for an empty-`choices` chunk can crash on `choices[0]`. |
| Counting usage from the engine's `/metrics` | Metrics are totals for the whole server. They can't be attributed to a token. |
| Keeping usage in `state.json` | Every request would rewrite the file that holds the secrets, and it would race with token edits. |

## Compatibility and rollout

**Clients.**
- Proxy clients using the old token keep working; it becomes "default
  (migrated)".
- Clients of the direct port keep working until the model container is re-created by a
  UI or `make` launch. After that the port accepts only `upstream_key`. That loss is
  intended (owner decision). To rotate `upstream_key`, delete the key from `state.json`
  with the UI stopped; `load()` generates a new one, which applies at the next launch.

**Behavior that changes.**
- The `/v1` proxy is no longer byte-exact for POSTs whose body is a JSON object: the
  body is re-serialized, and for streaming requests that don't ask for usage one
  injected chunk is removed from the response, every other event being forwarded
  unchanged.
- CLAUDE.md's contract text about the proxy and about `VLLM_API_KEY` is
  updated to say this.

**Removed endpoints.** `/api/token` and `/api/token/renew` are removed. Only
`app.js` used them.

**Rollout.**
1. Merge.
2. `docker restart vllm-ui`. The migration runs on first load.
3. Check in the Tokens tab that the migrated token is listed and that a
   proxy call with it succeeds.
4. Restart the model so the direct port takes `upstream_key`. The owner
   approves this step separately.

**Rollback.**
1. With the UI still running the new code, write the token clients use back as
   `api_token`: `python3 -c "import json;p='ui/data/state.json';s=json.load(open(p));
   s['api_token']=s['tokens'][0]['secret'];json.dump(s,open(p,'w'),indent=2)"`
   (pick the token by name if the first is not the one in use).
2. Revert the commit and `docker restart vllm-ui`. The old code ignores `tokens` and
   `upstream_key`. The model keeps answering through the proxy: the proxy reads the
   container's key from `docker inspect`.
3. `state.json.bak-pre-tokens` is the fallback if step 1 was skipped. It restores the
   settings of the migration moment, including the serving bind.

Tokens other than the one written back stop working. Usage data is lost. Both are
acceptable. Delete `state.json.bak-pre-tokens` once the upgrade is confirmed.

## Failure modes and security

- **Untrusted input.** The bearer header, the request body and the upstream
  response are untrusted.
  - When the body is not a JSON object, the proxy doesn't inject anything.
  - When the SSE parse fails, the event is forwarded unchanged; a request that
    ends with no usable usage is charged the floor estimate.
  - The response copy is capped at 8 MiB (plus the last 64 KiB).
  - Nothing parsed from the upstream response can raise into the response
    stream. All parsing is wrapped, and the stream must still complete.
- **Timing.** Comparing the bearer against every token keeps the time taken
  independent of which token matched.
- **Secrets.**
  - Tokens and `upstream_key` never appear in logs, the request log,
    `/api/tokens` list output, or error messages.
  - `upstream_key` has no endpoint that returns it.
  - `state.json`, its tmp file and `state.json.bak-pre-tokens` are created with mode
    0600 (`os.open(..., 0o600)`), and an existing `state.json` is chmod-ed to 0600 by
    the migration.
  - `GET /api/tokens/{id}/secret`, and the create and rotate responses, carry
    `Cache-Control: no-store`.
- **Damaged state.** If `state.json` exists but cannot be read or parsed, or `tokens` is
  not a list, `load()` raises and writes nothing. At start-up that stops the UI with a
  message naming the file; at runtime the in-memory token store keeps serving and the
  management endpoint returns 500. A missing file is the only case treated as a fresh
  install. `usage.json` is different: if it cannot be parsed it is renamed to
  `usage.json.corrupt` and counting starts from zero.
- **Zone data.** If a stored `tz` no longer loads, the token is denied with 403
  `outside_allowed_hours` when it has windows, and its quota period falls back to UTC;
  the Tokens tab shows the error on the token.
- **Concurrency.**
  - The single process and the asyncio event loop make the in-memory
    counters consistent without locks, but nothing may `await` between
    reading a limiter and updating it.
  - State changes are serialized by `state.mutate`.
- **Restarts.** The rate windows, in-flight counts and request log reset.
  The quota and usage counters survive, minus at most 30 s.
- **Clock.** Decisions use `time.time()` and zoneinfo. A clock jump can
  open or close a window early, which is acceptable.
- **Lost secret.** Rotating issues a new secret; there is no recovery path.
  Plaintext storage was the owner's choice.

## Acceptance criteria

Unit tests live in `ui/tests/test_tokens.py` (stdlib `unittest`) and run in a throwaway
container, never in the live one:
`docker run --rm --network none -e UI_PASSWORD=test -e VLLM_UI_DATA_DIR=/tmp/vllm-ui-test
 -v "$PWD/ui:/ui:ro" -w /ui vllm-ui python3 -m unittest discover -s tests -v`
(`make test-ui`). `--network none` and the absent docker socket make it impossible for
a test to reach the model. Tests that import `app` replace `app._upstream` with a stub
returning a fixed base URL and a fake inspect dict, and `app.client` with an
`httpx.AsyncClient(transport=httpx.MockTransport(...))`; they do not enter the
`TestClient` context manager, so start-up tasks never run. `VLLM_UI_DATA_DIR` is read
once, at import of `state`. The tests cover AC1-AC9 and AC13-AC16.

- [ ] **AC1:** Window matching is correct for:
  - Weekends in Europe/Madrid, at Sat 00:00, Sun 23:59 and Mon 00:00;
  - Mon–Fri 18:00–21:00, at 17:59, 18:00, 20:59 and 21:00;
  - an overnight window, Fri 22:00–02:00, on Saturday at 01:59 and 02:00;
  - Europe/Madrid on 2027-03-28 (02:00 CET → 03:00 CEST), window Sun 01:00–04:00:
    00:59 CET denied, 01:59 CET allowed, 03:00 CEST allowed, 03:59 CEST allowed,
    04:00 CEST denied.
- [ ] **AC2:** The access check returns the reasons in the order of the
  table above. Each check is tested on its own.
- [ ] **AC3:** The rate limiter admits N requests per 60 s and denies
  request N+1, and its `Retry-After` is ≤ 60 and > 0.
- [ ] **AC4:** Driving the ASGI app directly (scope `asgi.spec_version` "2.3" and
  "2.4", with the app's http middleware installed), in-flight returns to 0 and exactly
  one log entry is written after: normal completion; an upstream that raises mid-body;
  `http.disconnect` before the first chunk; `http.disconnect` mid-stream; a `send` that
  raises `OSError`; `ClientDisconnect` while the request body is read; upstream
  unreachable (503).
- [ ] **AC5:** The quota resets when the period key changes in the token's
  timezone, and the deny/admit boundary sits at `quota.tokens`.
- [ ] **AC6:** Migration:
  - a state with `api_token` yields one unrestricted token with that
    secret, a new `upstream_key`, no `api_token`, and a backup file;
  - running it twice changes nothing;
  - a missing state file yields one unrestricted token named "default" and no backup file; a second `load()` leaves the file byte-identical;
  - a state file holding `{` makes `load()` raise and leaves the file byte-identical.
- [ ] **AC7:** Validation rejects each invalid field with 422 and the field
  name: a bad timezone, `25:00`, empty days, start equal to end, an unknown
  field, and a negative rate.
- [ ] **AC8:** Proxy behaviour, tested with FastAPI `TestClient` and an
  httpx `MockTransport` upstream:
  - a streamed request with no `include_usage` is forwarded upstream with
    it set;
  - the client receives every event except the injected usage chunk;
  - the usage is recorded against the token;
  - a request that already asks for usage passes through byte-exact in its
    response events and its usage is recorded;
  - a non-streamed response has its usage recorded;
  - a stream closed by the client after 3 events is charged 3 completion tokens plus the
    prompt estimate and logged with `estimated: true`; `"stream": 1` gets 400; a body
    with a duplicate `stream_options` key reaches the mock upstream with exactly one,
    `include_usage: true`; the mock upstream always receives `Accept-Encoding: identity`;
  - a CRLF-delimited stream is forwarded event by event and its usage recorded; a 2 MiB
    event with no boundary is forwarded intact; a streamed POST to `/v1/responses`
    reaches the mock upstream with no `stream_options`.
- [ ] **AC9:**
  - `/api/tokens` never returns `secret`, and no response anywhere returns
    `upstream_key`;
  - a rotated token's old secret gets 401;
  - a deleted token's secret gets 401;
  - a request to `/v1/<img src=x onerror=alert(1)>?k=secret` with an unknown bearer
    appears in `/api/tokens/requests` with the path truncated, no query string and no
    bearer, and the Playwright run shows it as literal text.
- [ ] **AC10:** (a) In the test container, `state.load()` on a copy of the real
  `state.json` yields one unrestricted token with the old secret and leaves every other
  key unchanged. (b) After the owner-approved `docker restart vllm-ui`, a real request
  to the running model through the proxy with the old token, streamed and not, returns
  200 and shows its usage and the caller's real address, not 127.0.0.1, in the Tokens tab.
- [ ] **AC11:** In the browser, checked with Playwright screenshots:
  - create a token with a Weekends window; it shows `outside_hours` on a
    weekday, and a curl request with it gets 403 `outside_allowed_hours`;
  - disable one and get 403;
  - rate-limit one to 2/min and get 429 on the third request;
  - the charts and request log update.
- [ ] **AC12:** `up.sh` and UI launches give the model container
  `upstream_key`. After a model start, the migrated token gets 401 on the
  direct port and 200 through the proxy. With a pre-migration `state.json`, `up.sh`
  hands the model `api_token`; with a state holding neither key and no `VLLM_API_KEY`,
  `up.sh` exits non-zero before `run.sh`. `docker inspect vllm` after a UI launch shows
  the engine's key variable equal to `upstream_key` and different from every token secret.
- [ ] **AC13:** Rotating a token keeps its `id`, `name`, restrictions and usage totals;
  only `secret` changes.
- [ ] **AC14:** Usage: with the clock injected, counters changed at t are on disk by
  t+30 s and not rewritten while unchanged; a store rebuilt from `usage.json` reports
  the same totals and quota counter; an hour bucket older than 31 days is gone after
  the next write; usage of a deleted token is not re-created by a request that
  finishes after the delete.
- [ ] **AC15:** `quota_exceeded` carries `Retry-After` equal to the seconds until the
  next local midnight (day) or the first of next month 00:00 (month) in the token's
  timezone; a request at `expires - 1` is admitted and at `expires` is denied.
- [ ] **AC16:** A token that is disabled, expired and over quota reports status
  `disabled`: status follows the order of the access table.

## Constraints

- No new dependencies. The UI image is code-free (FastAPI, httpx,
  itsdangerous and the stdlib), and there is no build step. The frontend
  stays vanilla JS, CSS and SVG.
- The UI runs from the mounted `ui/` directory. A `docker restart vllm-ui`
  applies a change; no image rebuild is needed.
- No host-specific or private data in tracked files. Examples use
  placeholders (`vllm.example.com`, RFC 5737 addresses).
- Tests never touch the real `ui/data/`.
- Tests run only with `make test-ui` (a throwaway `vllm-ui` container, `--network none`, no docker socket); never inside the live `vllm-ui` container.
- Keep the existing contracts in CLAUDE.md:
  - the UI executes `./run.sh` and never re-implements launch flags;
  - the proxy authenticates upstream with the key from `docker inspect`;
  - `_pin_model` still applies to strict engines.
- Conventional commits authored as `Pau <pau@dabax.net>`, with no AI
  attribution or co-author trailers. Commit with explicit paths, and never
  push.
- Comments are 1–3 lines and explain why (see the house rules on comments).

## Open questions

None.
