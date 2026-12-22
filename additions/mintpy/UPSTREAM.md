# MintPy overlays

`setup/install_additions.bash` links the files of this directory into `tools/MintPy/src/mintpy`. Per overlay `X`:

| File | Content |
|---|---|
| `X.py` | MinSAR version, linked into MintPy |
| `X_orig.py` | upstream MintPy file `X.py` is merged with; `minsar/utils/check_mintpy_overlay_drift.py` compares it with `tools/MintPy` HEAD |
| `X_vA.B.C.py` | MinSAR version `X.py` had at MinSAR tag vA.B.C, kept when a merge or a MinSAR change replaced it; never removed |

`diff X_orig.py X.py` shows MinSAR's changes; `diff X_vA.B.C.py X.py` shows what changed since that tag.

## Upstream of each overlay

MintPy v1.6.4-7-gb9bc6214. Commit and date: the last upstream commit to the file.

| Overlay | Upstream commit | Old versions |
|---|---|---|
| `view.py` | b9bc6214 2026-11-07 | `view_v0.19.0.py` |
| `cli/view.py` | b656901a 2025-11-12 | |
| `cli/geocode.py` | 86a07edb 2025-07-07 | |
| `save_qgis.py` | bfe8dd9f 2025-01-14 | |
| `cli/save_qgis.py` | f641b90f 2023-05-15 | |
| `save_explorer.py` | 57e5f02b 2025-07-06 | |
| `cli/save_explorer.py` | 57e5f02b 2025-07-06 | |
| `save_hdfeos5.py` | 98449478 2024-07-16 | `save_hdfeos5_v0.19.0.py`, `save_hdfeos5_v0.20.0.py` |
| `cli/save_hdfeos5.py` | 7ff149b7 2023-08-30 | `cli/save_hdfeos5_v0.19.0.py` |
| `plot_network.py` | 53030ef4 2026-07-20 | `plot_network_v0.19.0.py` |
| `prep_isce.py` | 44b179a9 2026-07-12 | |
| `utils/plot.py` | 53030ef4 2026-07-20 | |
| `diff.py` | 004a5cbc 2026-02-25 | |

- `cli/geocode.py` is a wrapper: `.he5` input goes to `hdfeos5_geocode_helper.py`, everything else to `cli/geocode_orig.py` (upstream, unchanged), so it has nothing to merge.
- `utils/isce_utils.py`, `utils/web_basemap.py` and `hdfeos5_geocode_helper.py` have no pin.
- Not taken from upstream: the `Input file ... is NOT geocoded!` check of `cli/save_hdfeos5.py` (#1050). MiaplPy writes HDF-EOS5 from radar-coded time series (`save_miaplpy_hdfeos5.bash`).

## Merge after a MintPy update

When `check_mintpy_overlay_drift.py` reports a pin that differs from HEAD:

```bash
cp X.py X_vA.B.C.py
git -C $MINSAR_HOME/tools/MintPy show HEAD:src/mintpy/X.py > /path/to/X_upstream.py
git merge-file -L minsar -L orig -L upstream X.py X_orig.py /path/to/X_upstream.py
cp /path/to/X_upstream.py X_orig.py
```

`vA.B.C` is the last MinSAR tag (`git describe --tags --abbrev=0`). `X_orig.py` is the merge base, so it is replaced only after the merge. Resolve each conflict, keep MinSAR's block where MinSAR replaced the upstream code, and update the table above. One commit per overlay.

## Use an old version

```bash
ln -sf $MINSAR_HOME/additions/mintpy/save_hdfeos5_v0.19.0.py $MINSAR_HOME/tools/MintPy/src/mintpy/save_hdfeos5.py
ln -sf $MINSAR_HOME/additions/mintpy/cli/save_hdfeos5_v0.19.0.py $MINSAR_HOME/tools/MintPy/src/mintpy/cli/save_hdfeos5.py
```

`setup/install_additions.bash` links the current versions again. Link the module and its `cli/` file of the same version together.
