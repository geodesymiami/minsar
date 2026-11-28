# overlay.html Architecture Documentation

**Last updated:** 2026-11-28 (Profile: insarmaps' line A–A′ with its horizontal and vertical arrows carries from one dataset to the others by the display channel, every map draws the arrows of the Horizontal and Vertical datasets, and the line is in the overlay URL; see §6, §8, §21)

## Overview

`overlay.html` is a multi-dataset InSAR map viewer. It embeds one **insarmaps** iframe per dataset (Descending, Ascending, Horizontal, Vertical) and keeps their **view state** in sync: map position, color scale, colormap, time period, pixel size, contours, time-series point, custom reference point, and the profile line A–A′ whose horizontal and vertical motion insarmaps draws as arrows (§21). With **Auto Pixel Resize** on (§20), the Horizontal and Vertical maps draw their points larger than the Pixel Size where it would leave white space between them.

The overlay page is served from the **data server** (e.g. `http://149.165.154.65/data/HDF5EOS/.../overlay.html`). Each iframe loads **insarmaps** from a separate origin (e.g. `http://149.165.153.50`). That cross-origin split is central to the design.

**Primary source file:** `minsar/html/overlay.html`  
**Companion insarmaps changes:** `tools/insarmaps/public/js/mainPage.js`, `mainMap.js`, `GraphsController.js` (required for custom ref + narrowed dates on dataset switch).

---

## 1. High-level architecture

```
┌─────────────────────────────────────────────────────────────────────────┐
│  overlay.html  (data server origin, e.g. 149.165.154.65)               │
│                                                                         │
│  State: currentMapParams, userNarrowedDateRange, iframeSynced, ...     │
│                                                                         │
│  ┌─────────┐  ┌─────────┐  ┌─────────┐  ┌─────────┐                    │
│  │ iframe0 │  │ iframe1 │  │ iframe2 │  │ iframe3 │   one per dataset  │
│  │  desc   │  │   asc   │  │  horz   │  │  vert   │                    │
│  └────┬────┘  └────┬────┘  └────┬────┘  └────┬────┘                    │
│       │            │            │            │                          │
│       └────────────┴────────────┴────────────┘                          │
│                         │                                               │
│              postMessage (both directions)                                │
│                         │                                               │
└─────────────────────────┼───────────────────────────────────────────────┘
                          ▼
              insarmaps (separate origin, e.g. 149.165.153.50)
```

### Two sync mechanisms (do not conflate them)

| Mechanism | When used | What it can set |
|-----------|-----------|-----------------|
| **URL reload** (`iframe.src = buildInsarmapsUrl(...)`) | Background first load, dataset switch to a stale target, fallback when insarmaps does not answer a postMessage (older server) | Everything insarmaps reads from URL: view, scales, dates, point, ref, pixelSize, contour, colorscale, colormap |
| **postMessage** | Background sync of view (pan/zoom), colorscale, scale, display, dates, point and ref (§8); acks; chart dot clicks | Only what insarmaps explicitly handles in `mainPage.js` listeners |

**Critical rule:** The overlay **cannot** call `iframe.contentWindow.myMap...` (cross-origin `SecurityError`). All in-iframe control after load must go through **postMessage** or a **new URL reload**.

---

## 2. Data sources and URL building

### insarmaps.log

Read at page load. Two line types (see `minsar/html/README.md`):

1. **Full URL** — template for map options (lat/lon/zoom, scales, dates, point, etc.).
2. **Dataset name only** — expanded via `expandDatasetNameLine()` using the first full URL.

Datasets are sorted: **desc → asc → horz → vert**.

### expandDatasetNameLine — mintpy pitfall

Mintpy logs often put **descending-only** params on the first URL line (`colorscale=velocity`, `startDate`, `endDate`, `pointLat`/`pointLon`). Name-only lines (e.g. `S1_asc_...`) must **not** inherit those.

`TEMPLATE_PARAMS_STRIP_ON_EXPAND` deletes before building asc/horz/vert URLs:

`pointLat`, `pointLon`, `refPointLat`, `refPointLon`, `colorscale`, `startDate`, `endDate`

| Param in ascending iframe URL | sarvey-style log | mintpy-style log (before strip) |
|------------------------------|------------------|----------------------------------|
| `refPointLat`/`refPointLon` | when user sets ref | when user sets ref |
| `colorscale=velocity` | usually absent | was copied from desc — **strip** |
| `startDate`/`endDate` | usually absent | was copied from desc — **strip on expand** |
| `pointLat`/`pointLon` | usually absent | was copied from desc — **strip on expand** |

### buildInsarmapsUrl()

Builds `/start/{lat}/{lon}/{zoom}?flyToDatasetCenter=false&startDataset=...&{params}&_t=...`

- `_t` — cache-bust on every intentional reload.
- `mapParamsForIframeLoad(mapParams, loadKind)` may strip params per load kind (see §5).

### Overlay URL (bookmarkable)

Hash-based (preferred):

```
overlay.html#/start/0.7480/-77.9687/9.8000?startDataset=S1_desc_...&minScale=-3&maxScale=3&startDate=...&endDate=...
```

`minScale` and `maxScale` give every map that fixed color scale unless `autoColorScale=true` is there too, as in
insarmaps; a link without them takes them from the first insarmaps.log line, if it has them.
`autoPixelResize=true` is there while Auto Pixel Resize is on (§20); a page loaded with it starts with the button on.
`colormap` and `reverseColormap=true` are there when the maps' colormap is not Jet, or is reversed (insarmaps' names, §6),
and every map loads with them. `profile` (with `profileWidth` and `profileTopography=false` when the map has them) is
there while a profile line is drawn (§21), and every map loads with it.

---

## Debug Table Workflow

`overlay.html` has an optional inlined switch-debug table maintained from fragment files:

- `minsar/html/debug_table_overlay/debug_table_overlay.css`
- `minsar/html/debug_table_overlay/debug_table_overlay.html`
- `minsar/html/debug_table_overlay/debug_table_overlay.inline.js`
- `minsar/html/debug_table_overlay/apply_debug_table.py`

### AI command (recommended)

Use this exact prompt:

> **append debug table to overlay**  
> Update `minsar/html/debug_table_overlay/{debug_table_overlay.css,debug_table_overlay.html,debug_table_overlay.inline.js}` as needed, then run:  
> `python3 minsar/html/debug_table_overlay/apply_debug_table.py sync minsar/html/overlay.html`  
> Finally deploy `minsar/html/overlay.html`.

### Commands

```bash
# Insert debug regions
python3 minsar/html/debug_table_overlay/apply_debug_table.py append minsar/html/overlay.html

# Sync fragment edits into overlay
python3 minsar/html/debug_table_overlay/apply_debug_table.py sync minsar/html/overlay.html

# Remove debug regions
python3 minsar/html/debug_table_overlay/apply_debug_table.py remove minsar/html/overlay.html
```

### Example screenshot

Latest debug-table example (from this debugging session):  
`/home/exouser/.cursor/projects/home-exouser-code-minsar/assets/image-64d6932d-0f66-400f-8484-447981064b5c.png`

---

## 3. In-memory state (what a rewrite must preserve)

| Variable | Purpose |
|----------|---------|
| `currentMapParams` | Authoritative overlay state: view, scales, dates, point, ref, pixelSize, contour, colorscale, background, opacity, `autoColorScale`, colormap, `reverseColormap`, `profile`, `profileWidth`, `profileTopography` |
| `userNarrowedDateRange` | User's intentionally narrowed period; survives iframe "widen" noise during refSwitch |
| `periodSelectionSource` | How period was set: `'slider'`, `'chart-dot'`, `'iframe-sync'`, or null |
| `baselineMissionDateRange` | Mission-wide first/last date (union of all datasets); used to detect "full period" vs narrowed |
| `datasetDateRanges` | Per-dataset `first_date`/`last_date` from insarmaps postMessages |
| `iframeLoadInFlight` | index → `{ url, at }` — canonical URL of an in-flight iframe load (cleared on onload; entries older than `BG_LOAD_STUCK_MS` treated as dead) |
| `iframeLiveUrl` | index → last URL the iframe posted via `insarmaps-url-update` (absolute). `iframe.src` freezes at load time while the user interacts inside the iframe; staleness checks use `iframeEffectiveUrl()` = live URL ?? src. Cleared on reload; bare early-life URLs (no `startDataset`) are never recorded. `canonicalInsarmapsUrl()` normalizes insarmaps URL conventions (`autoColorScale=true` explicit, `minScale`/`maxScale` omitted at defaults, number formatting) so live URLs compare equal to overlay-built URLs |
| `bgAppliedDates` | index → `{ startDate, endDate }` last applied to that iframe via `insarmaps-set-dates` (cleared on any reload of that iframe) |
| `bgAppliedScale` | index → `{ autoColorScale, minScale, maxScale }` last sent via `insarmaps-set-auto-color-scale` (cleared on reload). Scale params are ignored in URL staleness compares; changes propagate as a repaint postMessage, never a reload |
| `bgAppliedDisplay` | index → `{ pixelSize, opacity, contour, background, colormap, reverseColormap, profile, profileWidth, profileTopography }` last sent via `insarmaps-set-pixelSize`/`-opacity`/`-contour`/`-background`/`-colormap`/`-profile` (cleared on reload). Same rule as scale: ignored in URL compares, synced by in-page postMessages |
| `autoPixelResize` (2026-11) | The Auto Pixel Resize button (§20); in the overlay URL as `autoPixelResize=true` |
| `bgAppliedAutoPixelSize` (2026-11) | index → `autoPixelSize` last sent via `insarmaps-set-auto-pixel-size` (cleared on reload: the load URL's `autoPixelSize=true` says it then, `autoPixelSizeOnIframe`). Wanted: on for a Horizontal or Vertical map while the button is on (`wantAutoPixelSize`) |
| `bgAppliedView` | index → `{ lat, lon, zoom, acked }` last view sent via `insarmaps-set-view` (cleared on reload, and for the active iframe on each of its own posts: the user moves it). The view is ignored in URL compares and compared numerically (`viewsClose`, one unit of insarmaps' 4th decimal). The switch path counts a sent view only once acked (`viewOnIframe`): a target with a set-view still unanswered is reloaded, not revealed |
| `setViewSupport` | `'unknown'` → `'yes'` on the first `insarmaps-set-view-applied` ack, `'no'` when the first set-view gets none within `SET_VIEW_ACK_TIMEOUT_MS` (8 s): an insarmaps server without the handler, so views sync by reloads again. Per iframe, `setViewNotReadyByIndex` counts `not-ready` answers (retried every second, up to 30) and `setViewFallbackByIndex` marks iframes to reload |
| (colorscale) | No record of what was sent: the colorscale an iframe shows is read from its own URL (`colorscaleOnIframe`; insarmaps always writes `colorscale=` into the URLs it posts) |
| `pendingDateSyncByIndex` | Awaiting `insarmaps-set-dates-applied` ack for narrowed dates |
| `moviePlayingIdx` (2026-11) | The dataset iframe whose movie (insarmaps' Movie) is playing, or -1: set by its `insarmaps-movie` posts, cleared by its `playing: false` post or when the overlay stops it (`stopMovieInIframe`) |
| `refAppliedForDateSyncByIndex` | Custom ref confirmed on iframe; gates date postMessage |
| `activeSwitchTracking` | Per-switch debug outcome: refOk, datesOk (see §12) |

### Staleness detection (no sync keys)

There is no sync-key bookkeeping anymore. `iframe.src` is the source of truth for what a
background iframe shows (the reconciler is the only writer), plus `bgAppliedDates` for dates
applied via postMessage:

```javascript
insarmapsUrlsEquivalent(a, b)               // canonical compare (sorted params, _t stripped, contour normalized)
insarmapsUrlsEquivalentIgnoringDates(a, b)  // same but ignoring startDate/endDate (set-dates fast path)
insarmapsUrlsEquivalentIgnoringChannels(a, b) // same page: ignores the view and everything the postMessage channels sync
viewsClose(a, b) / viewOnIframe(index)      // the view, compared numerically; last set-view (acked) or the URL's
colorscaleOnIframe(index)                   // colorscale from the iframe's own URL
getSyncKey(params)                          // still used for lastSyncedKey message dedup only
getPointKey(params)                         // pointLat/Lon + refPointLat/Lon only
```

---

## 4. Page load and iframe lifecycle

1. Fetch `insarmaps.log` (10s timeout; error → redirect back).
2. Parse, sort, seed `baselineMissionDateRange` from template URLs.
3. Create one `.panel` + iframe per dataset; only **active** iframe gets `src` immediately.
4. On active `onload` → `scheduleBackgroundSync(..., { immediate: true })` preloads all background iframes in parallel.
5. Loading overlay hidden on first `insarmaps-url-update` or 15s timeout.

Background iframes (dataset panels and TC period panels) are **occluded, never hidden**:
`visibility: visible` + `z-index: -1` + `pointer-events: none`, stacked under the opaque active
panel (`sendPanelToBack()`). Browsers render-throttle `visibility:hidden` cross-origin iframes
(no `requestAnimationFrame` → Mapbox never fires `render` → tile loading and the
`onceRendered`-based point/ref machinery stall until shown). Occluded-visible iframes keep
rendering and finish loads/ref/point application in the background. During a switch that waits
for a target load, the **previous** panel stays on top (pointer-events off) until
`revealSelectedPanel()` swaps them (20s fallback reveal).

---

## 5. Dataset switch — the critical path

`selectDataset(index)`:

1. Show/hide panels (instant).
2. **If custom ref** (`hasCustomRefPoint`): first try the **`ref-warm-fast`** path — if the
   target background already confirmed this ref (`backgroundRefWarmQualified`, §8), just
   reveal + `insarmaps-set-dates`, no reload. Otherwise
   `reloadDatasetIframe(index, 'switch-dataset-ref', 'refSwitch')` — force reload (two-phase).
3. **Else**: `syncDatasetIframeOnSwitch(index)` — skip / set-dates / await-preload / reload (§8 table).
4. postMessage `insarmaps-set-contour` to newly visible iframe.
5. `beginSwitchTracking(from, to)` for debug logging.

### mapParamsForIframeLoad — load kinds

When **custom ref** is set:

| loadKind | Stripped from URL | Kept |
|----------|-------------------|------|
| `refSwitch` | `colorscale`, **`startDate`**, **`endDate`** | `pointLat`/`pointLon`, `refPointLat`/`refPointLon`, scales, view, pixelSize, contour |
| `crossDataset` | `colorscale` only | dates, point, ref, everything else |
| `dateAfterRef` | `colorscale`, `contour`, `pixelSize` | dates + ref (sarvey full-period only; see below) |

**Why refSwitch drops dates:** Loading custom ref + narrowed dates in one URL makes insarmaps run date recolor **before** custom ref recolor applies → map shows default-referenced data with a custom ref marker. Fix: phase 1 = ref only; phase 2 = dates via postMessage.

### Two-phase flow (custom ref + narrowed period)

```
User on Desc: custom ref + narrowed period
        │
        ▼
selectDataset(Asc)
        │
        ▼
Phase 1: refSwitch reload
  URL: point + ref + scales + view  (NO startDate/endDate)
        │
        ▼
insarmaps applies ref from URL → postMessage insarmaps-ref-applied
        │
        ▼
Phase 2: overlay postMessage insarmaps-set-dates { startDate, endDate }
        │
        ▼
insarmaps applies dates → postMessage insarmaps-set-dates-applied
        │
        ▼
Done: Asc has custom ref + narrowed period
```

`scheduleNarrowedDateSync()` / `maybeStartDateSyncAfterRef()` orchestrate phase 2. Phase 2 waits for `insarmaps-ref-applied` when `awaitRef` is true.

### dateAfterRef (legacy second URL load)

`shouldRunDateAfterRef()` — only for **non-mintpy** datasets when period is **full mission** (`isFullMissionDateRange()`). Mintpy always skips; narrowed periods always use postMessage instead.

---

## 6. postMessage protocol

### iframe → overlay (insarmaps sends)

| type | Purpose |
|------|---------|
| `insarmaps-url-update` | Any URL change (pan, zoom, slider, scales, ref, point). Includes `url`, optional `firstDate`/`lastDate`. Debounced 1500ms for background sync. |
| `insarmaps-ref-applied` | Custom ref recolor succeeded. `{ refPointLat, refPointLon }`. Triggers phase-2 date sync. |
| `insarmaps-ref-failed` | Ref application failed; overlay may auto-retry refSwitch. |
| `insarmaps-set-dates-applied` | Ack that dates were applied inside iframe. |
| `insarmaps-timeseries-date` | User clicked a date on the displacement chart (Time Controls period selection). |
| `insarmaps-movie` (2026-11) | A movie of the Timeseries Window (insarmaps' Movie, `DateWindowMovie.js`): `{ playing: true, frame, frames, startDate, endDate, windowStart, windowEnd }` for each date window (startDate/endDate YYYYMMDD: the acquisitions the map colors), `{ playing: false, reason }` when it stops. A drag of the map's time slider holds its movie and nothing is posted until the release; then the window the slider was left at comes as the next window, and the movie goes on from there (frame and frames change). The movie's own address waits until it stops (one `insarmaps-url-update` then). From the active iframe each window becomes the overlay's period (`userNarrowedDateRange`, `currentMapParams`) and goes to the other dataset iframes at once (`scheduleBackgroundSync('movie', { immediate: true })`: `insarmaps-set-dates`, no 250 ms debounce), so that they play along; from any other iframe (still playing after a dataset switch), or during a switch or Time Controls, the overlay answers with `insarmaps-movie-stop`. |

### overlay → iframe (overlay sends)

| type | Purpose | Handler in insarmaps |
|------|---------|---------------------|
| `insarmaps-set-contour` | `{ value: true/false }` — no reload | `mainPage.js` |
| `insarmaps-set-dates` | `{ startDate, endDate }` YYYYMMDD — cross-origin date apply | `mainPage.js` → `GraphsController.applyInsarDateRangeFromYyyymmdd()` |
| `insarmaps-set-auto-color-scale` | `{ mode: 'true'\|'false', minScale?, maxScale? }` — URL `autoColorScale=true` when auto on; manual mode uses only `minScale`/`maxScale` (no `autoColorScale=false`) | `mainMap.setAutoColorScaleMode()` / `disableAutoColorScaleWithLimits()` |
| `insarmaps-set-opacity` (2026-07) | `{ value }` 0-100 (URL/slider scale) — paint-property opacity update on all insar layers, no reload; no-op when unchanged | `mainPage.js` → `opacitySlideFunction(null, { value })` |
| `insarmaps-set-background` (2026-07) | `{ value: 'streets'\|'satellite'\|'hillshade' }` — in-page basemap swap, insar layers carried over; no-op when unchanged | `mainPage.js` → `switchLayer({ target: { id } })` |
| `insarmaps-set-colormap` (2026-11) | `{ colormap, reverseColormap: 'true'\|'false' }` — the Colormap menu's value and the Reverse Colormap box, as insarmaps' URL has them (`colormap` absent at Jet): in-page recolor; no-op when unchanged; no ack (the iframe's next `insarmaps-url-update` carries them, except at their defaults). Rides the display channel. An insarmaps without the handler ignores it: its map keeps its own colormap | `mainPage.js` → `chooseInsarColormap(colormap, reversed)` |
| `insarmaps-set-profile` (2026-11) | `{ profile, profileWidth, profileTopography }` — the profile line A–A′ (`latA,lonA,latB,lonB`), the corridor's width typed in and `'false'` for arrows on a flat line, as insarmaps' URL has them (absent: no line, the automatic width, the topography shown): the map draws the line and its arrows; no-op when unchanged; no ack (the iframe's next `insarmaps-url-update` carries them). Rides the display channel (§21). An insarmaps without the handler ignores it | `mainPage.js` → `ProfileVectors.setFromParent()` |
| `insarmaps-set-point` (2026-07) | `{ pointLat, pointLon }` — apply time-series point on the loaded map, no reload. Ack: `insarmaps-set-point-applied` `{ ok, reason }` (`not-ready` → overlay retries; no ack → overlay marks server unsupported and falls back to URL reloads) | `mainPage.js` → `mainMap.applyOverlayPointSelection(lat, lon, false)` |
| `insarmaps-set-ref` (2026-07) | `{ refPointLat, refPointLon }` — apply custom ref on the loaded map (warm tiles, so more reliable than load-time URL ref). Receipt: `insarmaps-set-ref-received`; outcome via existing `insarmaps-ref-applied` / `insarmaps-ref-failed`. No receipt within 20s → overlay falls back to a URL reload | `mainPage.js` → `mainMap.applyOverlayPointSelection(lat, lon, true)` |
| `insarmaps-set-view` (2026-11) | `{ lat, lon, zoom }` — the `/start/` path's values: move the loaded map there (camera jump, no reload). Ack: `insarmaps-set-view-applied` `{ lat, lon, zoom, ok, reason }` (`not-ready` while the dataset load has not started → overlay retries every second; no ack within 8 s → overlay marks the server unsupported, or that iframe unresponsive, and reloads at the new view) | `mainPage.js` → `mainMap.applyOverlayView(lat, lon, zoom)` (ends in `afterDoneMoving` like a user's pan: address + `insarmaps-url-update`; zoom-out limit set as a load at that zoom would) |
| `insarmaps-set-colorscale` | `{ colorscale: 'velocity'\|'displacement' }` — recolor in place; no-op when unchanged; no ack (the iframe's next `insarmaps-url-update` carries `colorscale=`) | `mainPage.js` → `colorDatasetOnVelocity` / `colorDatasetOnDisplacement` |
| `insarmaps-movie-stop` (2026-11) | `{}` — stop the iframe's movie: sent by `selectDataset` to the iframe the user switches away from (before `insarmaps-query-switch-state`, whose reply then has the window the movie stopped at), and to an iframe whose movie plays while it is not the active one. insarmaps also stops a movie on `insarmaps-set-dates` and on `insarmaps-query-switch-state`, so older overlay copies stop it at a switch too | `mainPage.js` → `DateWindowMovie.stop()` (the window shown stays; address + `insarmaps-url-update`) |
| `insarmaps-set-auto-pixel-size` (2026-11) | `{ value: true/false }` — Auto Pixel Resize (§20): the map's auto pixel size on or off, no reload, no ack; no-op when unchanged. Sent with every display-channel push (`sendDisplayChannelToIframe`), by the reconciler when only it differs, and by the button to every map (and Time Controls' period maps), once at the click and again at each map's next load. Horizontal/Vertical maps also load with `autoPixelSize=true` in their URL while the button is on (never in shareable links; `canonicalInsarmapsUrl` drops it, so it never causes a reload) | `mainPage.js` → `mainMap.setAutoPixelSize(on)` → `RecolorStoreLayer.setFill(on)` |

Point, ref and view also still load via the **iframe URL** (initial warm loads and all fallbacks).

---

## 7. Narrowed time period — capture and resolve

### Problem this solves

After `refSwitch`, the iframe loads without dates and temporarily reports the **full dataset span** in `insarmaps-url-update`. Without guards, overlay would overwrite the user's narrowed period.

### captureUserNarrowedDateRange()

Records `{ startDate, endDate }` when the user narrows via slider or chart. Rejects:

- Log-template full-span dates from `insarmaps.log`
- Dataset full-span (`first_date`–`last_date`)
- Widen attempts relative to stored narrow range

### resolveDatesFromIframeUpdate()

For each incoming date update, returns an **action**:

| action | Meaning |
|--------|---------|
| `captured-user-narrow` | New user narrow accepted |
| `rejected-widen-kept-user` | Iframe tried to widen; kept `userNarrowedDateRange` |
| `rejected-dataset-full-kept-user` | Iframe reported full dataset span during refSwitch load |
| `rejected-log-template-kept-user` | Iframe echoed insarmaps.log template dates |
| `rejected-iframe-drift-kept-slider-narrow` | Default ref only: insarmaps acquisition snap on `active-postMessage`; kept `userNarrowedDateRange` from slider |
| `accepted-active` | Normal active iframe date change |
| `ignored-background` | Background iframe widen ignored |

### reassertNarrowedDatesToIframe — do not over-use

Sends another `insarmaps-set-dates` when overlay rejects a widen. **Over-aggressive reassert caused slider snap-back** (post-fix32): reassert fired during user slider drags and redundant set-dates triggered map refresh.

`shouldReassertAfterDateReject()` now skips:

- `path === 'url-update-debounced'` (user dragging)
- Within 2.5s of last slider capture
- All `rejected-widen-kept-user` (expected during refSwitch)

---

## 8. Background iframe sync — the reconciler (2026-07 rewrite)

All pre-warm scheduling (`scheduleWarmAll`, `warmAllBackgroundIframes`, period warms,
catch-up warms, urgent-warm reason strings, `iframeSynced`/`iframePointSynced` sync keys)
was **removed** and replaced by a single reconciler:

```
any change to currentMapParams
        │
        ▼
scheduleBackgroundSync(reason)          // one timer, 250ms debounce
        │
        ▼
reconcileBackgroundIframes(reason)      // idempotent
   for each non-active dataset iframe:
     desiredUrl = buildInsarmapsUrl(desiredBackgroundParams())
     1. in-flight load already = desiredUrl        → leave it
     2. in-flight load stale                       → restart with desiredUrl (not for a movie's
                                                     window, reason 'movie': a load restarted for
                                                     every window might never end; its onload
                                                     reconcile sends the latest dates)
     3. another page (URL compare ignoring the view
        and everything the channels below sync)    → reload with desiredUrl
     4. otherwise, seven postMessage channels:
        ref     — set-ref → wait insarmaps-ref-applied → complete recolor + dates
                  (completeBackgroundRefWarm); tracked in bgRefAppliedByIndex
        view    — set-view (ack insarmaps-set-view-applied; no ack in 8 s or repeated
                  not-ready → reload); tracked in bgAppliedView, compared with viewsClose.
                  Waits while a ref is being applied (insarmaps picks the ref point among
                  the points drawn in view); a set-ref waits for the view's ack (the ack
                  re-runs the reconciler); set-point follows it in the same pass. Also sent
                  while a failed ref backs off (no reload: it was tried at this view)
        point   — set-point (ack insarmaps-set-point-applied); tracked in bgAppliedPoint
        colorscale — set-colorscale (default ref only; fire-and-forget, the child no-ops
                  when unchanged); the iframe's own URL is the record. Before scale:
                  insarmaps rescales its limits when the colorscale changes
        scale   — set-auto-color-scale (fire-and-forget; child no-ops when unchanged);
                  tracked in bgAppliedScale; scaleStatesClose (2% relative) absorbs
                  per-dataset flavors (permissible rounding, displacement yearsDiff)
        display — set-pixelSize + set-opacity + set-contour + set-background
                  + set-colormap + set-profile (fire-and-forget in-page updates; child no-ops
                  when unchanged); tracked in bgAppliedDisplay; absent URL params
                  compare as INSARMAP defaults; background swaps the basemap style
                  in-page (setBaseMapLayer carries insar layers over), the colormap
                  recolors in place. set-auto-pixel-size
                  rides along (per map: on for Horizontal/Vertical with Auto Pixel
                  Resize on), and is sent alone when only it differs
                  (bgAppliedAutoPixelSize, §20)
        dates   — set-dates (narrow AND widen-to-full); tracked in bgAppliedDates
   each onload → reconcile again (chases state changed during the load)
```

Channel ordering invariant: while a ref is pending on an iframe, no view/scale/display/dates/
point messages are sent to it (`insarmaps-set-dates` before ref breaks the recolor — §19; a
camera move can take the ref point out of view while insarmaps picks it). A set-ref waits until
the iframe acked its set-view to the overlay's view, where the ref was picked
(`setRefAfterViewByIndex`).
Ref/point/dates/view degrade gracefully to URL reloads on servers without the insarmaps
handlers; scale and display have no acks, but dataset switches re-broadcast them
(`broadcastMapDisplayStateAfterSwitch` / `broadcastDisplayChannelToIframe`), so a lost
send self-heals at the next switch.

Scale echoes are pinned like point/ref/date echoes: insarmaps snaps manual limits to
"permissible" rounded values and displacement coloring rescales them by each dataset's time
span, so the same visual scale posts back as different numbers per dataset. Both merge paths
keep the overlay's values when the incoming scale is `scaleStatesClose`, and only the ACTIVE
iframe may change the scale at all — without this, every dataset switch re-asserted the new
active's scale flavor and reloaded all backgrounds, every switch.

Key properties:

- **Never drops a change.** The old code skipped warms while a preload was in flight and
  relied on catch-up warms; the reconciler restarts stale in-flight loads and re-runs on
  every onload, so backgrounds always converge to the latest state.
- **Date-only changes never reload.** Slider/period changes propagate to backgrounds via
  `insarmaps-set-dates` postMessage (insarmaps snaps per dataset). `bgAppliedDates` records
  what was sent so the reconciler and switch path know dates are already applied.
- **Pan/zoom and velocity/displacement never reload** (on insarmaps servers that answer
  `insarmaps-set-view`). Before 2026-11 the URL compare kept the `/start/lat/lon/zoom` path, so
  every pan or zoom of the active iframe reloaded every background (several times per drag:
  with auto color scale the active iframe posts its URL after each store round), and under the
  default ref so did a colorscale switch. Views are compared numerically, so a log's
  5-decimal coordinates no longer reload the backgrounds a second time at boot when the active
  iframe echoes them with 4.
- **Deferrals instead of skips.** During `switchOpInFlight` the reconciler reschedules
  itself (`BG_SYNC_RETRY_AFTER_SWITCH_MS`) instead of dropping the work; during Time
  Controls it stays off (TC owns the period iframes; `restoreToBaselineState` reconciles
  on exit).
- **Custom ref**: backgrounds converge to the ref via `insarmaps-set-ref` (or refSwitch-kind
  URL loads on first load / fallback). When a background posts `insarmaps-ref-applied`, the
  overlay finishes the deferred recolor + period on it (`completeBackgroundRefWarm`) and
  records it in `bgRefAppliedByIndex`. A dataset switch to a qualified target
  (`backgroundRefWarmQualified`: ref ack coords match, view matches, point applied) skips
  the refSwitch force reload entirely — path `ref-warm-fast`, instant reveal + set-dates.
  Unqualified targets use the classic two-phase refSwitch reload (§5/§19).
- `desiredBackgroundParams()` = `mapParamsForPeriodSync(mapParamsWithOverlayUserDisplay(currentMapParams))`
  + canonical user ref coords + `mapParamsForIframeLoad(refSwitch|crossDataset)`.

### Dataset switch (default ref) — `syncDatasetIframeOnSwitch`

| Target state | Action | Path |
|---|---|---|
| Preload with current params in flight | reveal when it loads (+ set-dates after load) | `await-preload` |
| View matches (page by URL ignoring the channels; view via `viewOnIframe`; default-ref colorscale via `colorscaleOnIframe`), ref state OK, dates applied | nothing — instant show/hide | `skip-synced` |
| View + ref OK, dates differ | `insarmaps-set-dates` postMessage | `set-dates` |
| Anything else (view/display changed, or stale custom ref) | full reload | `crossDataset-reload` |

Point and ref are judged via **channel state** (`bgAppliedPoint`/`bgRefAppliedByIndex` with
`coordsClose` tolerance), never via URL strings — set-point/set-ref coords get snapped per
dataset, so URL string equality would mark every postMessage-synced iframe stale. A stale
point alone never forces a reload at switch: `syncPointToIframeIfStale` re-sends set-point
right after the sync decision.

Because the reconciler keeps backgrounds current continuously, the common case is
`skip-synced` (instant) or `set-dates` (no reload flash).

## 8b. Default-ref narrowed period — drift pin and set-dates (history)

### Problem (2026 debug)

With **default ref** and a slider-narrowed period, Desc→Asc switch showed: narrowed period → full period flash → reload → narrowed period. After several toggles it became seamless.

**Root causes:**

1. **Acquisition snap drift** — After the user stops dragging, insarmaps keeps posting slightly different `startDate`/`endDate` (nearest SAR acquisitions). Overlay `currentMapParams` drifted ~10 days from what background pre-warm had loaded.
2. **URL date mismatch** — Active Desc iframe often has **no** `startDate`/`endDate` in `iframe.src` after slider use (dates live in insarmaps internal state only). `syncDatasetIframeOnSwitch` compared sync keys but not URL dates, or skipped reload while content was stale.
3. **Cross-dataset calendar dates** — The same calendar range does not mean the same URL dates on Desc vs Asc; insarmaps snaps per dataset inside `applyInsarDateRangeFromYyyymmdd()`.

### Current mechanism (post 2026-07 rewrite)

| Layer | Mechanism | Purpose |
|-------|-----------|---------|
| **Pin intent** | `rejected-acquisition-snap-kept-user` in `resolveDatesFromIframeUpdate()` | After slider capture (`periodSelectionSource === 'slider'`), reject acquisition snap on non-user paths; keep `userNarrowedDateRange` |
| **Background sync** | reconciler (§8) | Date-only diffs propagate to backgrounds via `insarmaps-set-dates` postMessage; anything else reloads with `mapParamsForPeriodSync()` dates in the URL |
| **Switch** | `syncDatasetIframeOnSwitch()` (§8 table) | `skip-synced` when `bgAppliedDates` already matches; else set-dates postMessage; else reload |

**Custom ref is unchanged** — still `refSwitch` reload → wait `insarmaps-ref-applied` → `insarmaps-set-dates`. Drift pin and set-dates fast path are gated on `!hasCustomRefPoint()`.

### Active-iframe postMessage flow

When the **active** iframe changes pan/zoom/scales/dates:

1. **Immediate path** (`active-postMessage`): merge params (dates through `resolveDatesFromIframeUpdate()`, display through `recordOverlayUserDisplayFromMerge()`/`preserveDisplayParamsFromUntrustedPost()`), update `currentMapParams` + overlay URL, then `scheduleBackgroundSync()` (250ms).
2. **Debounced path** (1500ms `SYNC_DEBOUNCE_MS`): full processing (dataset date ranges, TC period iframes) plus a safety-net `scheduleBackgroundSync()` — idempotent when already in sync.
3. Active iframe is **never** reloaded for period-only changes (default ref).

**Cooldown:** Non-active iframe messages ignored for 3s after a sync (`SYNC_COOLDOWN_MS`). Active iframe bypasses cooldown.

**Only the active iframe moves the view or the colorscale:** a background's `insarmaps-url-update`
never changes `currentMapParams.lat/lon/zoom` or `colorscale` (like point, ref and scale).
Backgrounds post after every `insarmaps-set-view` and `insarmaps-set-colorscale` (echoes of the
overlay's state), and one still booting posts the state it was loaded with: processed as user
intent, that would move every background (and the next dataset switch) back to an older view or
colorscale. The sender counts as active by its status when the post arrived, since a dataset
switch can make it active before the debounced handler runs.

**Per-post trust (settled handshake — replaced the 3s switch-suppress window):** every
`insarmaps-url-update` carries `settled` — `false` while the child document is still booting
(dataset loading, starting URL params being applied; latch set in `loadDatasetFromFeature`'s
completion, reset when a new dataset load starts). Display params (`recordOverlayUserDisplayFromMerge`,
`preserveDisplayParamsFromUntrustedPost`, `maybeReapplyDisplayParamsToActiveIframe`) and dates
(`resolveDatesFromIframeUpdate`, `captureUserNarrowedDateRange`) from unsettled posts are
treated as boot defaults, never as user intent — per post, no clocks. `userDisplayChange: true`
(set on genuine user scale interactions) marks a post trusted for display params even mid-boot.
Posts without the marker (older insarmaps) are treated as settled.

### Key helpers

| Function | Role |
|----------|------|
| `mapParamsForPeriodSync()` | Overlay `currentMapParams` with pinned `userNarrowedDateRange` dates |
| `desiredBackgroundParams()` | Params every background iframe converges to (§8) |
| `applyDatesToIframeOnSwitch()` | postMessage `insarmaps-set-dates` (switch fast path and background date sync) |
| `bgLoadInFlightEntry()` | Live in-flight load entry for an iframe (dead entries auto-cleared) |

---

## 9. What must transfer on dataset switch (checklist for rewrites)

When switching Desc ↔ Asc ↔ Horz ↔ Vert, these should persist:

| State | How it transfers | Common failure |
|-------|------------------|----------------|
| Map view (lat/lon/zoom) | `insarmaps-set-view` keeps backgrounds at the overlay's view; reload URL on first load and fallback | Usually OK |
| minScale / maxScale | In reload URL | Usually OK |
| **Custom ref** (`refPointLat`/`refPointLon`) | `refSwitch` URL + insarmaps ref recolor | Marker shows but **data not re-referenced** if dates/colorscale race ref |
| **Time-series point** (`pointLat`/`pointLon`) | In reload URL | Lost if `mapParamsForIframeLoad` strips point |
| **Narrowed period (custom ref)** | Phase 2 `insarmaps-set-dates` postMessage after ref | Lost if dates in refSwitch URL; lost if cross-origin slider access attempted |
| **Narrowed period (default ref)** | Pre-warm backgrounds + set-dates on switch | Drift if acquisition snap overwrites slider intent; flash if full URL reload used when only dates differ |
| pixelSize | In reload URL (refSwitch keeps it) | Lost if stripped in `dateAfterRef` |
| contours | display channel (`insarmaps-set-contour` via reconciler + switch re-broadcast) | Timing: hidden iframe may miss contour message (self-heals at switch) |
| colormap (`colormap`, `reverseColormap`) | display channel (`insarmaps-set-colormap` via reconciler + switch re-broadcast); in every load URL, custom ref or not | Only the active iframe's posts change it; an absent `colormap` there is Jet (insarmaps leaves its defaults out), not "unchanged" |
| profile (`profile`, `profileWidth`, `profileTopography`) | display channel (`insarmaps-set-profile` via reconciler + switch re-broadcast); in every load URL | Only the active iframe's posts change it; an absent `profile` there is no line, not "unchanged" |
| colorscale | Stripped on cross-dataset when custom ref | Intentional — `colorscale=velocity` races ref recolor on mintpy |

---

## 10. Bug history — lessons for a clean rewrite

These bugs were found during 2026 debugging (mintpy/qChiles, testChiles, testMiami/sarvey). A rewrite should implement the **correct behaviour** without repeating the trial-and-error fixes.

### 10.1 Custom ref not applied on switched dataset

**Symptom:** Ref marker correct; displacement data still default-referenced.

**Causes (layered):**

1. **URL param races** — `colorscale=velocity` + `startDate`/`endDate` in same load as `refPointLat`/`refPointLon` → insarmaps date recolor runs before ref recolor.
2. **False "already synced"** — `iframeSynced` matched but insarmaps never applied ref internally.
3. **Tile timing in insarmaps** — `refreshDatasetWithNewReferencePoint()` before tiles rendered → silent no-op.
4. **expandDatasetNameLine** — mintpy asc inherited desc-only params from template URL.

**Fix pattern:** `refSwitch` = minimal URL (ref + point + scales, no dates/colorscale); wait for `insarmaps-ref-applied`; then `insarmaps-set-dates`.

**Full detail on waiting, user messages, watchdogs, and what remains broken:** see **§19**.

### 10.2 Time period lost on switch

**Symptom:** After switch, slider shows full dataset span.

**Causes:**

1. Dates stripped from switch URL (correct for ref) but phase 2 never ran.
2. Cross-origin attempt to set slider via `iframe.contentWindow.myMap.graphsController` — **blocked**.
3. `reassertNarrowedDatesToIframe` fighting user slider drags.
4. `mainPage.js` calling `refreshDatasetWithNewReferencePoint` on every `insarmaps-set-dates` even when dates unchanged → slider reset.

**Fix pattern:** postMessage dates only; `datesChanged` guard before map refresh; conservative reassert.

### 10.3 Time-series graph lost on switch

**Symptom:** No displacement chart after switch.

**Cause:** `mapParamsForIframeLoad` stripped `pointLat`/`pointLon` while fixing ref.

**Fix:** Always keep point in refSwitch/crossDataset URLs.

### 10.4 Slider snap-back after ref + switch

**Symptom:** Slider works without custom ref; breaks after ref + Desc→Asc or Asc→Desc.

**Cause:** Feedback loop — overlay reassert + insarmaps redundant refresh on unchanged dates.

**Fix (post-fix32):** `shouldReassertAfterDateReject()` + `datesChanged` check in `mainPage.js` `insarmaps-set-dates` handler.

### 10.5 Background warm with partial ref

**Symptom:** Asc preloaded with `refPointLat` only, `refPointLon` null.

**Fix:** `hasPartialCustomRef()` — do not warm until both coords present.

### 10.6 Default-ref narrowed period not seamless on switch

**Symptom:** First Desc→Asc after narrowing shows full period, reload flicker, or wrong dates; improves after repeated toggles.

**Causes:**

1. Background warm used dates that drifted after slider stopped (insarmaps acquisition snap).
2. `iframeSynced` set before iframe onload → false "already synced".
3. Switch compared sync keys only; `iframe.src` often missing date query params on active dataset.
4. Full iframe reload shows insarmaps full-span load before dates apply.

**Fix pattern (default ref only):** Pin slider intent → pre-warm with `mapParamsForPeriodSync()` → on switch use `insarmaps-set-dates` when view matches (§8). Does **not** apply to custom-ref switch path.

---

## 11. Insarmaps companion requirements

Overlay alone is insufficient for custom ref + narrowed dates. Insarmaps must provide:

| Feature | File | Notes |
|---------|------|-------|
| `insarmaps-set-dates` handler | `mainPage.js` | Applies dates; replies `insarmaps-set-dates-applied`. Only `refreshDatasetWithNewReferencePoint` when **dates actually changed**. |
| `insarmaps-ref-applied` postMessage | `mainMap.js` | After custom ref recolor verified. |
| `applyInsarDateRangeFromYyyymmdd()` | `GraphsController.js` | Slider + chart navigator sync; `_programmaticDateSync` flag to avoid feedback loops. |
| Deferred ref until tiles loaded | `mainMap.js` | `applyStartingDatasetPointSelections` (waits for `queryRenderedFeatures` before synthetic click). |
| `insarmaps-ref-failed` postMessage | `mainMap.js` | When URL ref apply exhausts retries. |
| `applyOverlayPointSelection(lat, lon, isRef, cb)` (2026-07) | `mainMap.js` | Synthetic click on the loaded map for `insarmaps-set-point` / `insarmaps-set-ref`. |
| `insarmaps-set-point` / `insarmaps-set-ref` handlers (2026-07) | `mainPage.js` | Point/ref sync without reload; acks `insarmaps-set-point-applied` / `insarmaps-set-ref-received`. |
| `insarmaps-set-view` handler, `applyOverlayView(lat, lon, zoom)` (2026-11) | `mainPage.js`, `mainMap.js` | View sync without reload; acks `insarmaps-set-view-applied`. Older servers never ack: the overlay then reloads, as before. |
| `insarmaps-set-auto-pixel-size` handler, `autoPixelSize=true` URL parameter, `setAutoPixelSize(on)` (2026-11) | `mainPage.js`, `mainMap.js`, `helperFunctions.js`, `RecolorStoreLayer.js` | Auto Pixel Resize (§20). Older servers ignore both: their maps draw the Pixel Size, as with the button off. |
| `colormap`/`reverseColormap` in the URLs it reads and writes, `insarmaps-set-colormap` handler (2026-11) | `helperFunctions.js`, `mainPage.js` | The colormap carries from one dataset to the others. Older servers ignore both: every map shows Jet (or what the user picks in it, kept only there). |
| `profile`/`profileWidth`/`profileTopography` in the URLs it reads and writes, `profileHorizontal`/`profileVertical` read at load, `insarmaps-set-profile` handler (2026-11) | `ProfileVectors.js`, `helperFunctions.js`, `mainPage.js` | The profile and its arrows in every map (§21). Older servers ignore all of them: no map has the Profile button. |

Deploy overlay to **data server**; deploy insarmaps JS to **insarmaps server** (different hosts).

---

## 12. Debugging — switch-result table and session instrumentation

### 12.1 On-page switch debug panel (removed 2026-06)

A collapsible table (`#switch-debug-panel`) at the bottom of the page was used during Horz/Vert ref debugging. It was **removed** after verification; switch logic still uses internal `activeSwitchTracking` / `beginSwitchTracking` / `logSwitchOutcomePart` (no UI).

To restore the panel, recover from git history or re-add HTML/CSS plus `switchDebugRows`, `renderSwitchDebugTable`, and related functions documented in §12.2 log sites (table columns matched those log fields).

### 12.2 Removed session instrumentation (2026-06, session `b4a2c9`)

During Horz/Vert ref debugging, temporary **NDJSON logging** was added to `overlay.html` and removed after verification. The on-page table (§12.1) stayed.

**Mechanism**

- Function `dbgLog(location, message, data, hypothesisId)` in `overlay.html`.
- Each call: `fetch()` POST to a local debug ingest URL (Cursor debug mode), with headers `Content-Type: application/json`, `X-Debug-Session-Id: b4a2c9`.
- Payload fields: `sessionId`, `location`, `message`, `data`, `hypothesisId`, `timestamp`, `runId: 'ref-switch'`.
- Log file (workspace): `.cursor/debug-b4a2c9.log` — one JSON object per line (NDJSON).
- Each log block was wrapped in `// #region agent log` … `// #endregion` for editor folding.

**Instrumentation sites** (all removed; re-add at these functions if needed):

| `location` | `message` | `hypothesisId` | Purpose |
|------------|-----------|----------------|---------|
| `overlay.html:syncRefFromSwitchState` | `using canonical user ref` / `synced ref` / `ref sync failed` | A | Ref coords carried across switch |
| `overlay.html:switchDebugOnAttempt` | `switch attempt` | A,B | Switch start: period, ref, mapParams |
| `overlay.html:switchDebugOnOutcome` | `switch outcome` | A,C | `refOk`, `datesOk`, outcome |
| `overlay.html:switchDebugSnapshotAfterState` | `switch after snapshot` | A,D | Post-switch iframe state: ref, chart |
| `overlay.html:performDatasetSwitch` | `switch decision` / `refSwitch reload` | A,B | Reload URL and load kind |
| `overlay.html:reloadDatasetIframe` | `refSwitch url params` / `refSwitch onload` / `pointAfterRef url params` | B,H,I | URL params per load phase |
| `overlay.html:insarmaps-ref-applied` | `stored ref` / `pointAfterRef ref ack — date sync` | A,C,J | Ref postMessage handling |
| `overlay.html:insarmaps-ref-failed` | `ref apply failed` | — | Ref retry path |
| `overlay.html:completeRefRecolorOnIframe` | `sent complete-ref-recolor` | G | Map recolor postMessage |
| `overlay.html:maybeStartDateSyncAfterRef` | `ref ack follow-up` | G | Phase-2 date sync after ref |
| `overlay.html:scheduleNarrowedDateSync` | `ref-await watchdog — still pending ref` | B | 6 s ref-await watchdog |
| `overlay.html:captureUserNarrowedDateRange` | `pinned user period` | H | User narrowed period source |
| `overlay.html:logDateResolve` | `date resolve` | H | Widen reject / capture / suppress during switch |
| `overlay.html:applyDatesToIframeOnSwitch` | `set-dates on switch` | — | Default-ref set-dates path |
| `overlay.html:applyPointAfterRefSwitch` | `horz/vert point reload` | I | Start pointAfterRef phase |
| `overlay.html:completePointAfterRefPhase` | `horz/vert point restore done` | J | End pointAfterRef; chart + date follow-up |

**Hypothesis tags used in analysis**

| Id | Topic |
|----|--------|
| A | Ref coords / canonical ref / switch tracking |
| B | Ref-await, iframe onload, date defer |
| C | `insarmaps-ref-applied` acceptance |
| D | After-state snapshot (ref/chart mismatch) |
| G | Recolor + date sync after ref ack |
| H | Narrowed period / date resolve / URL dates |
| I | Horz/Vert `pointAfterRef` reload |
| J | `pointAfterRef` completion + date sync |

**What the logs proved (Horz/Vert, 2026-06)**

1. **Point-before-ref on cold Vert/Horz tiles** — insarmaps `applyStartingDatasetPointSelections` ran point first when both were in the URL; ref often never finished. Fix: `refSwitchNoPoint` (ref-only first load) + `pointAfterRef` second load; insarmaps overlay mode applies **ref before point** when both present (`mainMap.js`).
2. **Dates in `pointAfterRef` URL race recolor** — same as refSwitch; dates belong in postMessage after ref ack, not in the point-reload URL.
3. **Debug table “Chart: no” with visible chart** — detection/timing bug, not missing chart (§12.1).
4. **`insarmaps-ref-applied` ≠ map re-referenced** — marker can show while `_deferRefRecolorUntilSetDates` waits for `insarmaps-set-dates` (§19.2).

### 12.3 Re-enabling session logs

1. Restore `dbgLog()` and wrap calls at the sites in §12.2 (or use Cursor debug-mode ingest template). Optionally restore `#switch-debug-panel` from git (§12.1).
2. Clear `.cursor/debug-<sessionId>.log` before each reproduction run.
3. Pair `switch attempt` rows with `switch outcome` and `switch after snapshot` by `data.id`.
4. Do **not** conflate optional NDJSON session logs with the removed on-page panel — both were debug-only (§12.1–§12.2).

### 12.4 Switch-result table from logs (legacy format)

Build one row per completed switch from `switch attempt` + `switch outcome` pairs:

| # | Switch | Period (start → end) | pixel_size | contours | Ref | Dates | Outcome |
|---|--------|----------------------|------------|----------|-----|-------|---------|
| 1 | Desc → Asc | 20160525 → 20190820 | 6.5 | on | ✓ (`refIndex:1`, coords match) | ✓ (`onDateSyncApplied`) | **success** |
| 2 | Desc → Asc | 20150914 → 20260304 | 6.5 | on | ✗ (no `ref-applied` in time) | ✗ (`no-ack`) | **FAILED** |

**Column sources:**

- **Switch** — `fromLabel` → `toLabel` from `switch attempt`
- **Period** — `userNarrowedAtSwitch` or `currentMapParams` at switch time
- **pixel_size / contours** — `currentMapParams.pixelSize`, `currentMapParams.contour`
- **Ref** — `refOk` from `switch outcome`; verify with `insarmaps-ref-applied` + coord match
- **Dates** — `datesOk`; verify with `insarmaps-set-dates-applied` matching pending range
- **Outcome** — `outcome` field: `success`, `ref-failed`, `dates-failed`, `ref-and-dates-failed`

### 12.5 Example outcomes from test sessions (2026-06)

| Scenario | Custom ref | Narrowed period | Typical result after fixes |
|----------|------------|-----------------|---------------------------|
| Reload, no ref, slider on Desc+Asc | No | Any | ✓ both datasets |
| No ref, narrow slider, wait, Desc↔Asc switch | No | Yes | ✓ seamless (§8 set-dates path) |
| Ref on Desc, switch to Asc | Yes | No | ✓ ref transfers |
| Ref on Desc, narrow slider, switch to Asc | Yes | Yes | ✓ ref + period (post-fix32) |
| Switch to Vert/Horz with ref + point | Yes | Any | ✓ refSwitchNoPoint → dates → pointAfterRef (§19.7) |
| Full mission period | Yes | No (full) | ✓ sarvey may use dateAfterRef URL phase |

---

## 13. Time Controls mode

(Unchanged core behaviour; custom-ref sync above applies to main dataset iframes, not period iframes.)

- **Open Time Controls:** `loadPeriodsForDataset()` — one iframe per period for active dataset.
- **Change period (◀/▶/Play):** `showPeriod(idx)` — show/hide only, no reload.
- **Dataset switch with TC on:** `restoreToBaselineState()` for new dataset.

### Known limitation: Reference point in Time Controls mode (unresolved, 2026-02-13)

Changing ref in the visible period iframe does not re-reference other period iframes' data. Only the visible period applies the new ref. Documented for retry later.

---

## 14. Period Selection Mode (+/−)

Pure UI toggle for registering start/end dates from chart dot clicks. No reload on enter/exit. `insarmaps-timeseries-date` postMessage feeds the Start/End inputs. Sets `periodSelectionSource` to `'chart-dot'` (distinct from slider-driven period in §8).

---

## 15. Action summary table (current behaviour)

| User action | Overlay response | Iframes reloaded? |
|-------------|------------------|-----------------|
| Pan/zoom | reconciler (250ms) → `insarmaps-set-view` to **other** datasets | None (reload only as fallback: insarmaps without set-view) |
| Velocity/displacement (default ref) | reconciler → `insarmaps-set-colorscale` to others | None |
| Scales/background/opacity/contour/pixelSize/colormap | reconciler → `insarmaps-set-auto-color-scale` / display-channel postMessages | None |
| Period slider / chart period change (default ref) | reconciler → `insarmaps-set-dates` postMessage to others | None |
| Dataset switch, **no custom ref** | Show/hide; §8 table (`skip-synced` / `set-dates` / `await-preload` / reload) | Target only if stale |
| Dataset switch, **custom ref**, target ref-warmed | `ref-warm-fast`: reveal + `set-dates` postMessage | None |
| Dataset switch, **custom ref**, target not warmed | `refSwitch` reload → wait ref → `set-dates` postMessage | Target |
| Point click | reconciler → `insarmaps-set-point` postMessage to others | None (reload only as fallback) |
| Ref set/moved | reconciler → `insarmaps-set-ref` → ref-applied → recolor+dates on backgrounds | None (reload only as fallback) |
| Time Controls period step | Show/hide period panel | None |
| Auto Pixel Resize on/off | `insarmaps-set-auto-pixel-size` to every map (on for Horizontal/Vertical only), overlay URL `autoPixelResize=true` | None |
| Profile drawn, an end moved, removed, its width or topography changed (in the active map) | reconciler → `insarmaps-set-profile` to the others, overlay URL `profile=` | None |

---

## 16. Key functions (quick reference)

| Function | Role |
|----------|------|
| `parseInsarmapsLogUrls()` | Parse log; expand name-only lines |
| `expandDatasetNameLine()` | Build per-dataset URL; strip template params |
| `buildInsarmapsUrl()` | Full iframe URL with cache-bust |
| `mapParamsForIframeLoad()` | Strip params per load kind (refSwitch critical) |
| `selectDataset()` | Dataset switch orchestration |
| `reloadDatasetIframe()` | Force iframe reload with reason + loadKind |
| `syncDatasetIframeOnSwitch()` | Default ref: skip / set-dates / await-preload / reload (§8 table) |
| `scheduleBackgroundSync()` / `reconcileBackgroundIframes()` | Background sync reconciler (§8) |
| `loadBackgroundIframe()` | One background load towards the desired URL; onload re-reconciles |
| `desiredBackgroundParams()` | Params backgrounds converge to |
| `resolveDatesFromIframeUpdate()` | Accept/reject date changes from iframes |
| `captureUserNarrowedDateRange()` | Store user's narrowed period |
| `mapParamsForPeriodSync()` | Merge pinned `userNarrowedDateRange` into params for sync/switch |
| `applyDatesToIframeOnSwitch()` | postMessage dates without reload (switch + background date sync) |
| `scheduleNarrowedDateSync()` / `tryApplyNarrowedDatesToIframe()` | Custom-ref phase-2 date postMessage |
| `maybeStartDateSyncAfterRef()` | Start dates after `insarmaps-ref-applied` |
| `shouldReassertAfterDateReject()` | Guard against reassert feedback loops |
| `beginSwitchTracking()` / `logSwitchOutcomePart()` | Debug switch tables |
| `insarmapsUrlsEquivalent()` / `insarmapsUrlsEquivalentIgnoringDates()` | Staleness detection (canonical URL compare) |
| `insarmapsUrlsEquivalentIgnoringChannels()` | Same page (dataset/options) ignoring the view and every postMessage channel |
| `syncViewToIframe()` / `sendSetViewToIframe()` | View channel: set-view with ack timer, or reload when unsupported/failed |
| `viewsClose()` / `viewOnIframe()` / `colorscaleOnIframe()` | View and colorscale an iframe shows, for the reconciler and the switch path |
| `setAutoPixelResize()` / `wantAutoPixelSize()` / `autoPixelSizeOnIframe()` / `sendAutoPixelSizeToIframe()` | Auto Pixel Resize: the button, what each map should have and has, the send (§20) |
| `profileParams()` / `profileParamsEqual()` / `profilePair()` | The profile's URL params, normalized and compared; the Horizontal and Vertical datasets every map's load URL names (§21) |

---

## 17. Known limitations

### Contours may not show when switching frames

Contour is applied via postMessage without reload. Hidden iframes may not be ready when the message arrives. See historical analysis in git history of this file. Workaround: toggle contour again after switch.

### Cross-origin

Overlay and insarmaps are different origins. All in-iframe manipulation after load requires postMessage or URL reload.

### Mintpy vs sarvey log formats

Mintpy `insarmaps.log` first lines carry more query params. Any rewrite must treat **per-dataset URL building** and **template param stripping** as first-class, not an afterthought.

---

## 19. Reference point application — waiting, user messages, and recovery

**Rewrite priority.** This is the hardest unsolved part of overlay.html. The reference **marker** can appear while displacement **data** still uses the database default reference. Dataset switch with a narrowed period depends on ref finishing before date sync — if ref never completes, dates and slider also fail.

### 19.1 Symptom vs internal state

| What user sees | What may be true internally |
|----------------|----------------------------|
| Black ref marker at correct location | `addReferencePointSourceAndLayer` ran |
| Map colors look like default reference | `refreshDatasetWithNewReferencePoint` never ran or ran on empty tiles |
| Time series graph shows wrong reference | `/point` displacement fetch failed or used stale ref |
| Switch "succeeds" but map wrong on new dataset | `insarmaps-ref-applied` never received, or received from **wrong** iframe |
| Status banner "still loading" for 15+ s | Ref genuinely stuck, not merely slow |

### 19.2 Why ref application is asynchronous and fragile

Insarmaps was built for **user click** on a rendered InSAR point, not for overlay-driven cross-origin sync. On iframe load with `refPointLat`/`refPointLon` in the URL, `applyStartingDatasetPointSelections()` in `mainMap.js`:

1. Waits for `onceRendered` (map style loaded — **not** the same as InSAR tiles queryable).
2. Calls `map.queryRenderedFeatures(pt)` at the ref coordinates.
3. If no feature → retry up to **40** `onceRendered` cycles; else post `insarmaps-ref-failed` (`url-ref-retries-exhausted`).
4. On hit → `leftClickOnAPoint` → async `/point` fetch for displacements.
5. Waits up to **80** more `onceRendered` cycles for `nonDefaultReferencePoint()`; else `url-ref-wait-exhausted`.

**Failure modes:**

- Iframe loaded while **hidden** (background warm) — tiles may never become queryable.
- **Cold datasets** (especially Vert/Horz first switch) — tiles slow; retries exhaust.
- **Date recolor races ref** — if dates hit URL or `insarmaps-set-dates` before ref ready, `mainPage.js` logs `waitingForRef: true` and map stays default-referenced.
- **False success signal** — in overlay iframe mode, `addReferencePointFromClick` posts `insarmaps-ref-applied` when the **click path** completes but sets `_deferRefRecolorUntilSetDates = true`; map recolor waits for parent's `insarmaps-set-dates`. Overlay treats ref-applied as "phase 1 done" even though **map pixels may not be re-referenced yet**.

### 19.3 Two-phase switch depends on ref acknowledgment

```
refSwitch reload
    → insarmaps applyStartingDatasetPointSelections
    → (hopefully) insarmaps-ref-applied
    → overlay maybeStartDateSyncAfterRef
    → insarmaps-set-dates
    → insarmaps-set-dates-applied
```

If step 3 never happens, phase 2 is blocked (`pending.awaitRef === true`) or date sync returns `waitingForRef: true` and fails with `no-ack`.

**Horizontal / Vertical (three phases, 2026-06):** Cold Vert/Horz tiles often fail when point and ref are both in the first URL (insarmaps applies point before ref). Overlay uses:

```
refSwitchNoPoint reload (ref only, no dates in URL)
    → insarmaps-ref-applied
    → insarmaps-set-dates
    → pointAfterRef reload (point + ref, no dates in URL)
    → insarmaps-ref-applied (overlay: ref-before-point in iframe mode)
    → maybeStartDateSyncAfterRef + ensureChartsOpenOnIframe
```

Asc/Desc continue to use single `refSwitch` (point + ref in one URL).

**Waiting helps when ref is slow; waiting does not help when ref is stuck.** Session logs showed a Vert switch where the user waited **31 s** but `insarmaps-ref-applied` never arrived — only `url point applied`, not `url ref applied`.

### 19.4 User-facing messages (`#ref-status-indicator`)

Orange banner below the dataset dropdown (`aria-live="polite"`). Shown via `updateRefStatusIndicator(text, visible)`.

| When shown | Message text |
|------------|--------------|
| Date sync gave up retries but ref still pending (`shouldDeferDateSyncFailure`) | `Applying reference point on {label}… Map and time series may be incomplete until it finishes.` |
| **8 s** after switch with ref still pending (`REF_STATUS_ADVISE_MS`) | `Reference point is still loading on {label}. Switch to another view and back, or wait — we will retry automatically.` |
| **15 s** watchdog triggers auto-retry (`REF_STUCK_WATCHDOG_MS`) | `Retrying reference point load on {label}…` |
| Auto-retry exhausted (`MAX_REF_AUTO_RETRIES = 1`) | `Reference point did not load on {label}. Switch to another dataset and back to retry.` |
| `insarmaps-ref-failed` received from active iframe | `Reference point could not be applied on {label}. Retrying…` |

Banner clears when `insarmaps-ref-applied` is accepted and `clearRefRecoveryState()` runs.

### 19.5 postMessage contract (ref-specific)

**iframe → overlay**

| type | When sent | Payload |
|------|-----------|---------|
| `insarmaps-ref-applied` | Ref click + displacement fetch succeeded (overlay path may defer map recolor) | `{ refPointLat, refPointLon }` |
| `insarmaps-ref-failed` | URL ref apply exhausted retries or apply failed | `{ reason, isRef, refPointLat?, refPointLon? }` |

**`reason` values from insarmaps:**

| reason | Meaning |
|--------|---------|
| `url-ref-retries-exhausted` | No queryable InSAR feature at ref coords after 40 tile-wait cycles |
| `url-ref-wait-exhausted` | Click happened but `nonDefaultReferencePoint()` never became true after 80 cycles |
| `url-ref-apply-failed` | `clickAtLatLon` callback returned false |
| `url-point-retries-exhausted` | Time-series point click failed (point phase before ref) |

**overlay acceptance rules (`shouldAcceptRefAppliedForDateSync`):**

- Accept only from **active iframe** (`activeDatasetIdx`) or **current switch target** (`activeSwitchTracking.to`).
- **Ignore** ref-applied from background warm reloads (e.g. Desc finishing warm while user switched to Asc) — logged as `ignored background ref-applied`.

### 19.6 Overlay recovery mechanisms (what we built)

| Mechanism | Timing / trigger | Action |
|-----------|------------------|--------|
| `scheduleNarrowedDateSync` + `awaitRef` | On iframe load after refSwitch | Hold `insarmaps-set-dates` until ref-applied |
| `REF_AWAIT_WATCHDOG_MS` (6 s) | No ref-applied yet | Force `tryApplyNarrowedDatesToIframe` anyway (may still get `waitingForRef`) |
| `shouldDeferDateSyncFailure` | `no-ack` while ref pending | **Keep** pending; show "Applying reference point…"; do **not** mark switch dates failed |
| `reassert` with `awaitRef` | Iframe reports full-span widen | Update pending dates only; no set-dates until ref applied (post-fix28) |
| `scheduleRefRecoveryWatchdogs` | Switch + date-sync-deferred | 8 s advisory banner; 15 s auto `refSwitch` retry |
| `tryRefStuckRecovery` | 15 s watchdog or ref-failed | `reloadDatasetIframe(..., 'refSwitch')` once (`MAX_REF_AUTO_RETRIES = 1`) |
| `handleInsarmapsRefFailed` | `insarmaps-ref-failed` on active iframe | Banner + immediate `tryRefStuckRecovery` |
| `refAppliedForDateSyncByIndex` | Set on accepted ref-applied | Gates reassert and date-sync failure handling |

### 19.7 Chronology of fix attempts (2026)

| Iteration | What we tried | Result |
|-----------|---------------|--------|
| Early | Put ref + dates in one switch URL | Ref lost — date recolor races ref |
| post-fix9–11 | `refSwitch` without dates; postMessage dates | Correct architecture; ref still flaky inside insarmaps |
| insarmaps | `applyStartingDatasetPointSelections` waits for tiles | Better; still fails on hidden/cold iframes |
| insarmaps | `_deferRefRecolorUntilSetDates`; ref-applied before set-dates | Overlay can proceed to dates; map recolor lags |
| post-fix25 | `shouldAcceptRefAppliedForDateSync` | Fixed Desc background stealing Asc date sync |
| post-fix28 | `no-ack` keeps pending while ref expected; reassert awaits ref | Fixed premature date failure; watchdog can still fire |
| post-fix29 | 8 s / 15 s watchdogs, user banner, `insarmaps-ref-failed`, 1 auto-retry | User visibility; helps slow ref; **stuck ref still fails** after 1 retry |
| post-fix32 | Stop reassert fighting slider; `datesChanged` guard | Slider fixed after ref+switch; ref stuck unchanged |
| 2026-06 Horz/Vert | Three-phase switch: `refSwitchNoPoint` → set-dates → `pointAfterRef`; insarmaps ref-before-point in overlay iframe | Ref + chart on cold Vert/Horz; see §12.2 |
| 2026-06 chart debug | `chartsVisible` via `pointClicked` / `chartExists` in `insarmaps-query-switch-state` | Debug table Chart column matches UI |

### 19.8 What a rewrite should do differently

Problems in the current design that a clean implementation could address:

1. **Synthetic click is the wrong abstraction** — Simulate click only because insarmaps has no `insarmaps-set-ref` API. A rewrite should add an explicit server-side or API-level "re-reference dataset to lat/lon" that does not depend on `queryRenderedFeatures` on a hidden iframe. *(2026-07: partially addressed — `insarmaps-set-ref` now applies the ref via synthetic click on already-loaded (warm) tiles, avoiding the cold-load failure mode; a true server-side re-reference API remains future work.)*

2. **`insarmaps-ref-applied` semantics are ambiguous** — Today it means "click path finished", not "map tiles re-referenced". Split into `ref-displacements-ready` and `ref-map-recolored`, or block ref-applied until `refreshDatasetWithNewReferencePoint` confirms.

3. **Hidden iframe ref apply** — Background warm + ref in URL is unreliable. Options: do not warm with ref until user switches; or apply ref only when iframe becomes visible; or use a dedicated visible reload on switch (current `refSwitch` force reload).

4. **Stuck vs slow detection** — Distinguish tile-wait exhaustion (`ref-failed`) from slow load (extend retries when iframe visible). `MAX_REF_AUTO_RETRIES = 1` is minimal; cold Vert may need more or a user-triggered retry button.

5. **Date sync must never run before ref** — `waitingForRef` in insarmaps is correct; overlay must never spam set-dates (reassert guards, post-fix28/32). Keep this invariant in any rewrite.

6. **Do not use ref-applied from wrong iframe** — Any multi-iframe design needs switch-target gating from day one.

### 19.9 Debug log lines for ref-wait problems

**On-page table:** removed (§12.1). Internal switch tracking: `activeSwitchTracking`, `logSwitchOutcomePart`.

**Removed NDJSON session logs (2026-06):** see §12.2 for full `dbgLog` site list. High-signal `message` values:

| Log `message` | Interpretation |
|---------------|----------------|
| `switch attempt` | Switch started; check `switchPath`, `refAtSwitch`, period |
| `switch outcome` | `refOk` / `datesOk` / `outcome` |
| `switch after snapshot` | Iframe state after switch; `chartsAfter`, `refAfter` |
| `refSwitch reload` | Force reload URL and `loadKind` |
| `horz/vert point reload` | `pointAfterRef` phase started |
| `horz/vert point restore done` | `pointAfterRef` ref ack + date sync |
| `pointAfterRef ref ack — date sync` | Ref applied on point reload; triggers `maybeStartDateSyncAfterRef` |
| `sent complete-ref-recolor` | `insarmaps-complete-ref-recolor` posted |
| `ref ack follow-up` | Phase-2 dates after ref |
| `date resolve` | `resolved: rejected-unsettled-kept-user` — dates from a still-booting iframe kept out of user narrow |
| `ref apply failed` | `insarmaps-ref-failed` received |
| `ref-await watchdog — still pending ref` | 6 s passed, ref still not ack'd |

**Insarmaps console / behaviour (not overlay dbgLog):**

| Signal | Interpretation |
|--------|----------------|
| `insarmaps-ref-failed` reason `url-ref-retries-exhausted` | No tile at ref coords — stuck or hidden iframe |
| `url-ref-wait-exhausted` | Click worked but displacements never became non-default |
| `waitingForRef: true` (insarmaps) | set-dates arrived too early |
| `switch outcome` + `ref-failed` | Switch table Ref column = lost |

---

## 18. Recreating overlay.html — minimum viable design

If rebuilding from scratch with a new implementation:

1. **One iframe per dataset**; a single reconciler keeps backgrounds converged to `currentMapParams` (§8) — no per-reason warm scheduling.
2. **Single `currentMapParams` object** plus explicit `userNarrowedDateRange` for narrowed-period semantics.
3. **Two sync channels:** URL reload for the first load and as the fallback; postMessage for everything a loaded map can change in place (view, colorscale, scale, display, dates, point, ref).
4. **Custom ref switch = two phases:** ref URL without dates → wait `insarmaps-ref-applied` → `insarmaps-set-dates`.
5. **Never put dates + custom ref in the same refSwitch URL** when period is narrowed.
6. **Strip `colorscale` on cross-dataset loads** when custom ref is set.
7. **Strip template params** in `expandDatasetNameLine` for name-only log lines.
8. **Do not call iframe internals** — design for cross-origin from day one.
9. **Insarmaps must post `insarmaps-ref-applied` and handle `insarmaps-set-dates`** — contract, not optional.
10. **Add switch-result logging** from the start — optional NDJSON `dbgLog` (§12.2); on-page panel was debug-only and has been removed (§12.1).
11. **Read §19 before designing ref sync** — synthetic URL click + wait is the main fragility; plan explicit ref API or visible-only apply.

---

## 20. Auto Pixel Resize (2026-11)

The Horizontal and Vertical datasets often have far fewer points than the Descending and Ascending ones they come
from (Tambora: 47,914 against 425,032 and 561,295; insarmaps also thins every dataset's points at low zooms). The
Pixel Size that fills the space between Descending's points then leaves a mesh of white space between Vertical's,
which disappears again on a switch back to Descending.

The **Auto Pixel Resize** button (next to the Dataset list; shown only when insarmaps.log has a Horizontal or Vertical
dataset) is off by default: every map draws the Pixel Size, as before. On, it turns on insarmaps' auto pixel size in
the Horizontal and Vertical maps only. Such a map measures how far apart the points it draws in view are, after each
round of data, and draws them with the radius `max(Pixel Size, min(10, 0.8 × spacing + 0.5))` px, which follows the
zoom. So switching from Descending/Ascending to Horizontal/Vertical shows larger points, but only where the Pixel Size
would leave white space between them (at a low zoom, where the points are close on screen, it changes nothing), and
switching back shows the Pixel Size again. At Tambora's view at zoom 12.4 with Pixel Size 1.5, Vertical is drawn at
2.4; zoomed in to 12.85, at 3.0.

- **One Pixel Size.** The overlay keeps one `pixelSize` for every map (`currentMapParams`, the display channel, the
  URLs); the auto pixel size only changes the radius a map draws. insarmaps' slider and address keep the size asked
  for, and its label shows both, e.g. `Pixel Size: 1.5 (auto 2.4)`. A Pixel Size larger than the auto one wins.
- **No reloads.** The button sends `insarmaps-set-auto-pixel-size` to every map, once at the click and again at each
  map's next load (a document still loading may not listen yet, and a load URL built before the click has the old
  state); maps built afterwards load with `autoPixelSize=true` in their URL when they are Horizontal or Vertical
  (`buildInsarmapsUrl`; Time Controls' period maps of a Horizontal/Vertical dataset too). `canonicalInsarmapsUrl`
  drops the parameter, so it never makes a URL stale.
- **Kept in step** like the display channel (§8): `sendDisplayChannelToIframe` sends it with every push (dataset
  switches re-broadcast the display to the map switched to), and the reconciler sends it alone when only it differs
  (`bgAppliedAutoPixelSize`, cleared on reload, else the load URL: `autoPixelSizeOnIframe`).
- **Bookmarkable:** `autoPixelResize=true` in the overlay URL.
- **Older insarmaps** ignore the message and the parameter: the button then changes nothing.

Measured on the live site (2026-11-23, Tambora's quartet, both changes): with the button off, every map's canvas was
byte-identical to the overlay and insarmaps before them at boot, after a switch and after a zoom; on, only the
Horizontal and Vertical canvases changed, and off again restored them byte for byte; no step reloaded an iframe.

---

## 21. Profile A–A′ (2026-11)

insarmaps' **Profile** button (its Profile Window, GitHub insarmaps issue #151) draws a line A–A′ on a map and, in a
panel, the motion along it as arrows over the topography: each arrow's horizontal part is the east motion of the
Horizontal dataset along A–A′, its vertical part the motion of the Vertical dataset, both from the line's corridor of
points, over the dates the map colors and relative to the reference point in force (velocity, or displacement with
Color on displacement). See insarmaps' ARCHITECTURE.md, *Profile Window*.

- **Every map draws the same arrows.** `buildInsarmapsUrl` names the Horizontal and Vertical datasets of
  insarmaps.log in every map's load URL (`profileHorizontal`, `profileVertical`; `profilePair()`), so the Descending and
  Ascending maps have the button and draw the arrows of the pair too. insarmaps reads them once, at load, and leaves them
  out of the URLs it writes; `canonicalInsarmapsUrl` drops them, so they never make a URL stale. A map loaded with an
  insarmaps.log URL as it is (no view to build one from) gets them too (`withProfilePair`). Without both in the log
  no map gets them, and only a Horizontal or Vertical map has the button (insarmaps finds its pair by its name). A map
  of another dataset takes the pair's dates by insarmaps' time slider rule from the dates it was sent, and the pair's
  reference point nearest to the place it was sent, so its arrows equal those of the Horizontal and Vertical maps.
- **One profile for every map,** kept like the colormap by the display channel (§8): the line drawn, an end dragged,
  the line removed, the width typed in or the topography box in the active map comes in its `insarmaps-url-update`
  (`profile`, `profileWidth`, `profileTopography`), is recorded (`overlayUserDisplay`, `currentMapParams`), and goes to
  the other maps by `insarmaps-set-profile` (the reconciler, and the re-broadcast at a dataset switch), without
  reloading them. Only the active iframe's posts change it; an absent `profile` there is no line. `profileParams()`
  normalizes the values (5 decimals, the defaults left out) for the compares.
- **Bookmarkable:** `profile`, `profileWidth` and `profileTopography=false` in the overlay URL; every map loads with them.
  Only the overlay URL gives the profile: one in insarmaps.log's first line would come back after being removed.
- **Time Controls:** the period maps load with the profile, each drawing the arrows of its period. Their posts are not
  synced (that loops), except the point selection and the profile, which the message handler takes at once (before the
  debounce, which keeps only the last post of any map): a profile drawn, moved or removed in the period map shown becomes
  the overlay's (`currentMapParams`, `overlayUserDisplay`, the URL) and goes to the other period maps by
  `insarmaps-set-profile`, never by a reload; a period map that posts another profile (it missed one while it loaded) is
  sent the overlay's again. The dataset maps get it when Time Controls closes.
- **Older insarmaps** ignore the names, the message and the parameters: no map has the button.

Measured on the dev app with Tambora's four maps (2026-11-28): the line drawn in the Descending map went to the other
three without a reload; after a drag of the Descending map's time slider, a reference point set in it, a switch, a link
with the line and the matrix layout, all four maps drew the same arrows, each equal to a separate computation from the
two stores' files.

---

## Related files

| File | Role |
|------|------|
| `minsar/html/overlay.html` | Implementation |
| `minsar/html/README.md` | insarmaps.log format, template list |
| `tools/insarmaps/public/js/mainPage.js` | postMessage listeners |
| `tools/insarmaps/public/js/mainMap.js` | Ref point application, ref-applied message |
| `tools/insarmaps/public/js/GraphsController.js` | Date slider, chart navigator |
| `tools/insarmaps/public/js/RecolorStoreLayer.js` | Draws the points; the auto pixel size of Auto Pixel Resize (§20) |
| `tools/insarmaps/public/js/ProfileVectors.js` | The Profile: the line A–A′ and its arrows (§21) |
| `create_insarmaps_framepages.py` | Copies templates to project directory |
