# Missing Sentinel-1 bursts over Galápagos, descending track 128

Checked 2026-11-28 with `asf_search` (bursts and SLCs) and the Copernicus Data Space (CDSE) OData catalogue.

## Summary

- Area: `POLYGON((-91.65 -1.03, -90.9 -1.03, -90.9 0.15, -91.65 0.15, -91.65 -1.03))`, relative orbit 128, descending, VV, 2023-11-01 to 2026-11-01.
- 82 of 87 acquisition dates have the same 17 bursts (burst IDs 128_273863 to 128_273871).
- 5 dates have only 10 or 4 of these bursts.
- On each of these 5 dates the missing bursts all belong to the second SLC slice of the pass, and that SLC is absent too, both at ASF and at CDSE. The burst archive is consistent with the SLC archive; the southern part of the pass has no SLC product.
- Question for ASF / ESA: was the southern part of these passes not acquired (shortened datatake), or was the SLC slice not produced or not delivered?

## Complete acquisition (reference)

The 17 VV bursts come from two consecutive SLCs:

| Bursts | SLC slice | Example S1A 2025-04-19 | Example S1D 2026-10-30 |
|---|---|---|---|
| 128_273863 to 128_273867, IW1 + IW2 (10 bursts) | first (north) | `S1A_IW_SLC__1SDV_20250419T115017_20250419T115047_058825_074A26_A470` | `S1D_IW_SLC__1SDV_20261030T114923_20261030T114954_005244_009F6D_F2A8` |
| 128_273868 to 128_273870, IW1 + IW2, and 128_273871_IW1 (7 bursts) | second (south) | `S1A_IW_SLC__1SDV_20250419T115045_20250419T115103_058825_074A26_C6DC` | `S1D_IW_SLC__1SDV_20261030T114952_20261030T115015_005244_009F6D_B374` |

The S1A acquisitions on 2025-06-30 and 2025-08-05, before and after the two affected S1A dates, are complete.

## Affected dates

| Date | Sat. | Bursts found | Missing bursts (VV) | Only SLC at ASF and CDSE |
|---|---|---|---|---|
| 2025-07-12 | S1A | 10 of 17 | 128_273868_IW1, 128_273868_IW2, 128_273869_IW1, 128_273869_IW2, 128_273870_IW1, 128_273870_IW2, 128_273871_IW1 | `S1A_IW_SLC__1SDV_20250712T115014_20250712T115044_060050_0775F0_37EF` |
| 2025-07-24 | S1A | 10 of 17 | same 7 bursts as 2025-07-12 | `S1A_IW_SLC__1SDV_20250724T115014_20250724T115043_060225_077BFB_F5FE` |
| 2026-09-24 | S1D | 4 of 17 | 128_273865 to 128_273870, IW1 + IW2, and 128_273871_IW1 (13 bursts) | `S1D_IW_SLC__1SDV_20260924T114924_20260924T114948_004719_008D46_3715` |
| 2026-10-06 | S1D | 4 of 17 | same 13 bursts as 2026-09-24 | `S1D_IW_SLC__1SDV_20261006T114924_20261006T114948_004894_00935F_2847` |
| 2026-10-18 | S1D | 4 of 17 | same 13 bursts as 2026-09-24 | `S1D_IW_SLC__1SDV_20261018T114924_20261018T114948_005069_009974_7376` |

Timing:

- S1A, 2025-07-12 and 2025-07-24: the IW datatake ends at 11:50:44 / 11:50:43. On complete dates it ends at about 11:51:00 to 11:51:03.
- S1D, 2026-09-24, 2026-10-06, 2026-10-18: the IW datatake ends at 11:49:48. On 2026-10-30 it ends at 11:50:15. The single SLC is 24 s long (31 s for the first slice on 2026-10-30).
- On all dates, complete or not, the next product on the track is a WV SLC starting at 11:51:07 (S1A) or 11:50:23 (S1D).

## ASF Vertex links

### 2025-07-12 (S1A)

- Bursts: https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1%20BURSTS&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2025-07-12T00:00:00Z&end=2025-07-12T23:59:59Z
- SLCs: https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1&productTypes=SLC&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2025-07-12T00:00:00Z&end=2025-07-12T23:59:59Z

### 2025-07-24 (S1A)

- Bursts: https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1%20BURSTS&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2025-07-24T00:00:00Z&end=2025-07-24T23:59:59Z
- SLCs: https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1&productTypes=SLC&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2025-07-24T00:00:00Z&end=2025-07-24T23:59:59Z

### 2026-09-24 (S1D)

- Bursts: https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1%20BURSTS&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2026-09-24T00:00:00Z&end=2026-09-24T23:59:59Z
- SLCs: https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1&productTypes=SLC&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2026-09-24T00:00:00Z&end=2026-09-24T23:59:59Z

### 2026-10-06 (S1D)

- Bursts: https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1%20BURSTS&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2026-10-06T00:00:00Z&end=2026-10-06T23:59:59Z
- SLCs: https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1&productTypes=SLC&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2026-10-06T00:00:00Z&end=2026-10-06T23:59:59Z

### 2026-10-18 (S1D)

- Bursts: https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1%20BURSTS&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2026-10-18T00:00:00Z&end=2026-10-18T23:59:59Z
- SLCs: https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1&productTypes=SLC&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2026-10-18T00:00:00Z&end=2026-10-18T23:59:59Z

### Complete dates for comparison

- Bursts 2025-08-05 (S1A, 17 bursts): https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1%20BURSTS&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2025-08-05T00:00:00Z&end=2025-08-05T23:59:59Z
- SLCs 2025-08-05 (S1A, 2 SLCs): https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1&productTypes=SLC&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2025-08-05T00:00:00Z&end=2025-08-05T23:59:59Z
- Bursts 2026-10-30 (S1D, 17 bursts): https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1%20BURSTS&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2026-10-30T00:00:00Z&end=2026-10-30T23:59:59Z
- SLCs 2026-10-30 (S1D, 2 SLCs): https://search.asf.alaska.edu/#/?zoom=9.1&center=-91.275,-0.440&polygon=POLYGON((-91.65%20-1.03,-90.9%20-1.03,-90.9%200.15,-91.65%200.15,-91.65%20-1.03))&dataset=SENTINEL-1&productTypes=SLC&maxResults=250&resultsLoaded=true&relativeOrbit=128&path=128-&start=2026-10-30T00:00:00Z&end=2026-10-30T23:59:59Z

## How to reproduce

`asf_search.search(platform=['SENTINEL-1'], processingLevel='BURST', relativeOrbit=128, intersectsWith=<polygon>, start='2025-07-12T00:00:00Z', end='2025-07-12T23:59:59Z')` returns 20 results (10 VV + 10 VH); the same search with `processingLevel='SLC'` returns one SLC. For 2025-08-05 the results are 34 bursts and two SLCs.
