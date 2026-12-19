### Troubleshooting downloading data 

There are occasional errors with data download. The most coomon is that the NASA URS authentication is down. If that happens you get a *zip file of  short length (1568 bytes) that tells you that there was an authenticatin problem.

If download does not work run `download_ssara.py` and `download_asfserial.py` independently.  `download_asfserial.py` is more reliable but much slower (is it serial).  I don't understand why it is more reliable. 

See this issue for suggested imporvements:
https://github.com/geodesymiami/rsmas_insar/issues/244

### NISAR GSLC download: speed and parallel downloads (Dec 2026)

`nisar_download.py` (without `--whole-frame`) reads only the AOI rows and columns of each GSLC over HTTPS. Benchmark with `testDownBench/bench_download.sh` (31 dates, 2025-10-01 to 2026-12-14, track 151 frame 11). A round is one batch of files downloaded at once: dates / parallel, rounded up.

HawaiiNisarA151 (-155.8:-154.8, 19.27:19.6), about 770 MB per date:

| Host | Parallel | Dates | Rounds | Seconds | Seconds per round | MB/s | Peak memory (GB) |
|---|---|---|---|---|---|---|---|
| compute (c551-006) | 32 | 31 | 1 | 659 | 659 | 36.2 | 59.1 |
| compute | 16 | 31 | 2 | 1338 | 669 | 17.8 | 37.3 |
| compute | 8 | 31 | 4 | 2659 | 665 | 9.0 | 26.2 |
| login3 | 4 | 5 | 2 | 1328 | 664 | 2.9 | 8.2 |

HawaiiKilaueaNisarA151 (-155.355:-155.2, 19.28:19.4), about 56 MB per date, 31 dates:

| Host | Parallel | Rounds | Seconds | Seconds per round | MB/s | Peak memory (GB) |
|---|---|---|---|---|---|---|
| compute | 32 | 1 | 237 | 237 | 7.4 | 20.5 |
| compute | 16 | 2 | 430 | 215 | 4.1 | 18.9 |
| compute | 8 | 4 | 824 | 206 | 2.1 | 12.0 |
| compute | 4 | 8 | 1630 | 204 | 1.1 | 13.0 |
| login3 | 8 | 4 | 881 | 220 | 2.0 | 12.0 |

Conclusions:

- Each file takes the same time however many download at once: about 665 s for a Hawaii subset (1.2 MB/s per file) and 210 s for Kilauea. Total time = rounds x time per file, so up to 32 at once the network is not the limit.
- Login and compute nodes download at the same speed. Memory is about 2 GB per parallel download for Hawaii (59 GB at 32), so stay at 8 or below on a login node.
- Use a compute node with `--parallel` at least the number of dates: everything downloads in one round, about 11 min for Hawaii. More slots than dates do nothing, so 48 on skx-dev or more on pvc only help once there are more dates.
- A small AOI is slow per MB (56 MB in 210 s): most of the time goes to the many small HTTPS reads of the HDF5 file, not to the data. With one round, only the time per file matters; a larger `REMOTE_BLOCK_SIZE` (4 MB now) is the next thing to test.
- Kilauea at parallel 4 peaked at 13 GB, more than Hawaii at parallel 4 on 5 dates (8.2 GB). Memory may build up over many dates; not confirmed.
- Whether more than 32 at once still scales is open. Two copies at 32 (62 at once) failed on 2026-12-14 15:08 to 15:15, when Earthdata (`urs.earthdata.nasa.gov`: SSL handshake failure, connection reset) and the ASF login (`502 Bad Gateway`) were down for single connections too.

Since then `nisar_download.py` retries network and Earthdata failures: every 1 min for 2 h, every 5 min until 6 h, every 15 min until 2 days, then it stops. Each retry prints one line with the file and the error. A wrong password (4xx) or a missing `~/.netrc` login fails at once. To check whether Earthdata answers: `curl -s -o /dev/null -w "%{http_code}\n" https://urs.earthdata.nasa.gov/` (200 = up).

The 62-at-once test, once Earthdata is up:

`bench_download.sh HawaiiNisarA151 testDownHawaii_2x31_a 32 2025-10-01 2026-12-14 & bench_download.sh HawaiiNisarA151 testDownHawaii_2x31_b 32 2025-10-01 2026-12-14 & wait`

If both take about 660 s, more than 32 at once pays off once there are more dates; if both take about 1300 s, 32 is the useful maximum.
