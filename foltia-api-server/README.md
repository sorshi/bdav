# foltia API v1 (for bdav integration)

This is a small set of PHP endpoints that exposes foltia ANIME LOCKER's
recording metadata + CM-cut data so the `bdav` CLI can pull it over HTTP.

- **PHP 5.3.3 compatible** (CentOS 6 default). No PHP 7/8 features used.
- Reuses foltia's existing `m_connect()` and Basic Auth machinery
  (`$useenvironmentpolicy == 1` → requires `PHP_AUTH_USER` / `PHP_AUTH_PW`).
- PostgreSQL via PDO.

## Deployment

Copy `api/` into foltia's PHP tree at the same level as `recorded/`:

```
foltia/php/
├── phpcommon/
│   └── foltialib.php             (existing)
├── recorded/
│   └── showcminfo.php            (existing)
└── api/v1/                       (NEW — drop the files in here)
    ├── _common.php               (shared bootstrap)
    ├── recordings.php
    ├── cminfo.php
    └── health.php
```

When foltia's web server has `foltia/php/` as the document root (the standard
ANIME LOCKER setup), the endpoints are reachable at:

```
http://foltia.local/api/v1/recordings.php?filename=...
http://foltia.local/api/v1/cminfo.php?pid=...
http://foltia.local/api/v1/health.php
```

Then on the bdav side, you can pass **just the host**:

```bash
bdav author \
  --foltia-url http://foltia.local \
  --input-dir /mnt/recordings/7784/ \
  --output    /work/disc1
```

`bdav` auto-appends `/api/v1/` to the given URL when it isn't already there.
If your foltia instance is mounted at a non-root path (e.g.
`http://foltia.local/foltia/php/`), pass the full base URL including the
trailing `/api/v1/`:

```bash
bdav author --foltia-url http://foltia.local/foltia/php/api/v1/ ...
```

If foltia has Basic Auth enabled (`$useenvironmentpolicy = 1` in config):

```bash
bdav author --foltia-url http://foltia.local \
  --foltia-user admin --foltia-pass <password> \
  ...
```

## Endpoint reference

### `GET /api/v1/recordings.php?filename={basename}`

Lookup a recording by its basename (the bare filename as stored in
`foltia_subtitle.m2pfilename`, e.g. `7784-1-20260414-2300-333.m2t`).

**Response (200)**:

```json
{
  "pid": 697991,
  "filename": "7784-1-20260414-2300-333.m2t",
  "tid": 7784,
  "countno": 1,
  "subtitle": "まさかの上京！ どうなる芽衣子!?",
  "startdatetime": "2026-04-14T23:00:00+09:00",
  "enddatetime":   "2026-04-14T23:30:00+09:00",
  "lengthmin": 30,
  "syobocal_rev": 17,
  "station": {
    "stationid": 333,
    "name": "AT-X",
    "remote_no": 333,
    "band": 2,
    "band_name": "CS",
    "network_id": 7,
    "callsign": "...",
    "cm_expected": false
  },
  "cminfo": [
    {"start_sec": 0.16,    "stop_sec": 34.76,   "sectiontype": 0},
    {"start_sec": 34.76,   "stop_sec": 429.12,  "sectiontype": 1},
    ...
  ],
  "chapters_sec": [0.16, 34.76, 429.12, 499.36, 886.05, 917.81, 1828.86, 1838.57]
}
```

**404** when the filename has no match in `foltia_subtitle`.

### `GET /api/v1/cminfo.php?pid={pid}`

Same `cminfo` + `chapters_sec` payload as the recordings endpoint, but
keyed by `pid` directly. Use this when you already know the PID.

### `GET /api/v1/health.php`

Liveness check. Returns `{"status":"ok",...}` so `bdav` can confirm the
server is reachable. When foltia Basic Auth is enabled, this endpoint requires
the same credentials as the other API endpoints.

## Notes on data shape

- `cminfo[].sectiontype`: `0` = CM, `1` = 本編 (program content)
- `chapters_sec`: sorted, deduplicated union of all `start_sec` + `stop_sec`
  values from `cminfo`. Suitable for direct use as BDAV chapter mark
  timestamps. For a typical 30-minute anime with 3 ad breaks, this gives
  8 chapter points (intro CM start, 本編 starts, 本編 ends, outro CM end).
- `startdatetime` / `enddatetime`: ISO 8601 with `+09:00` (JST hardcoded —
  foltia stores `bigint` `YYYYMMDDHHMMSS`).
- `station.network_id`: convenience derivation from `band`
  (BS→4, CS→7, terrestrial→null since it varies per MUX).
- `station.cm_expected`: `true` if `cmeditdetectthreshold >= 1`. When
  `false` (AT-X, WOWOW, etc.), an empty `cminfo` is **normal**, not an
  indication of missing data.

## Quick test

```bash
# Health
curl http://foltia.local/api/v1/health.php

# Lookup
curl 'http://foltia.local/api/v1/recordings.php?filename=7784-1-20260414-2300-333.m2t'

# With Basic Auth
curl -u admin:password http://foltia.local/api/v1/health.php
curl -u admin:password 'http://foltia.local/api/v1/recordings.php?filename=...'
```
