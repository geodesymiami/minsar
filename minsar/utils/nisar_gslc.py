"""NISAR GSLC HDF5 helpers: grid, AOI window, georeferenced VRT for dolphin, wavelength.

A GSLC in data/ is either the whole frame or an AOI subset; both have the product's layout,
so everything here reads them the same way.
"""

from __future__ import annotations

import re
from pathlib import Path

GSLC_GLOB = "NISAR_L2_*_GSLC_*.h5"
GRIDS = "/science/LSAR/GSLC/grids"
METADATA = "/science/LSAR/GSLC/metadata"
IDENTIFICATION = "/science/LSAR/identification"
FREQUENCY = "A"
POLARIZATION = "HH"
SPEED_OF_LIGHT = 299792458.0
_NAME_RE = re.compile(r"_(\d{8})T(\d{6})_\d{8}T\d{6}_")


def gslc_files(data_dir: Path) -> list[Path]:
    """GSLC HDF5s in data_dir, sorted by acquisition date."""
    return sorted(Path(data_dir).glob(GSLC_GLOB), key=lambda path: (gslc_date(path), path.name))


def gslc_date(path: Path) -> str:
    """Acquisition date YYYYMMDD from the file name."""
    match = _NAME_RE.search(Path(path).name)
    if not match:
        raise ValueError(f"No acquisition time in NISAR file name: {Path(path).name}")
    return match.group(1)


def gslc_datetime(path: Path) -> str:
    """Acquisition start YYYYMMDDTHHMMSS (UTC) from the file name."""
    match = _NAME_RE.search(Path(path).name)
    if not match:
        raise ValueError(f"No acquisition time in NISAR file name: {Path(path).name}")
    return f"{match.group(1)}T{match.group(2)}"


def frequency_group(hf, frequency: str = FREQUENCY):
    """The grids/frequency<X> group of an open GSLC."""
    path = f"{GRIDS}/frequency{frequency}"
    if path not in hf:
        raise ValueError(f"No {path} in {hf.filename}")
    return hf[path]


def grid_info(hf, frequency: str = FREQUENCY) -> dict:
    """x and y pixel-center coordinates, spacing (dy negative) and EPSG of an open GSLC."""
    group = frequency_group(hf, frequency)
    x = group["xCoordinates"][:]
    y = group["yCoordinates"][:]
    return {"x": x, "y": y, "dx": float(x[1] - x[0]), "dy": float(y[1] - y[0]), "epsg": int(group["projection"][()])}


def aoi_window(grid: dict, bbox: tuple[float, float, float, float]) -> tuple[slice, slice]:
    """Row and column slices of the grid that cover bbox (west, south, east, north in degrees)."""
    from pyproj import Transformer

    west, south, east, north = bbox
    to_grid = Transformer.from_crs("EPSG:4326", f"EPSG:{grid['epsg']}", always_xy=True)
    xs, ys = to_grid.transform([west, west, east, east], [south, north, south, north])
    x, y, dx, dy = grid["x"], grid["y"], grid["dx"], grid["dy"]
    col_start = max(int((min(xs) - x[0]) // dx), 0)
    col_stop = min(int((max(xs) - x[0]) // dx) + 2, len(x))
    row_start = max(int((max(ys) - y[0]) // dy), 0)
    row_stop = min(int((min(ys) - y[0]) // dy) + 2, len(y))
    if col_start >= col_stop or row_start >= row_stop:
        raise ValueError(f"AOI {bbox} is outside the GSLC grid")
    return slice(row_start, row_stop), slice(col_start, col_stop)


def wavelength(h5_path: Path, frequency: str = FREQUENCY) -> float:
    """Radar wavelength in m from centerFrequency."""
    import h5py

    with h5py.File(h5_path, "r") as hf:
        return SPEED_OF_LIGHT / float(frequency_group(hf, frequency)["centerFrequency"][()])


def vrt_path(h5_path: Path, frequency: str = FREQUENCY, polarization: str = POLARIZATION) -> Path:
    """<h5 stem>.<POL>.vrt for frequency A, <h5 stem>.freq<X>.<POL>.vrt for another frequency."""
    tag = "" if frequency == FREQUENCY else f"freq{frequency}."
    return Path(h5_path).with_suffix(f".{tag}{polarization}.vrt")


def write_vrt(h5_path: Path, bbox: tuple[float, float, float, float], frequency: str = FREQUENCY, polarization: str = POLARIZATION) -> Path:
    """Write vrt_path(): the AOI window of one frequency and polarization with its georeferencing.

    GDAL reads a NISAR HDF5 subdataset with an identity geotransform; dolphin needs the real one.
    """
    import h5py
    from osgeo import osr

    # a --stack link: the VRT goes next to the link, the source is the parent's file
    out = vrt_path(Path(h5_path).absolute(), frequency, polarization)
    h5_path = Path(h5_path).resolve()
    with h5py.File(h5_path, "r") as hf:
        if polarization not in frequency_group(hf, frequency):
            raise ValueError(f"No {polarization} in frequency{frequency} of {h5_path.name}")
        grid = grid_info(hf, frequency)
    rows, cols = aoi_window(grid, bbox)
    n_rows, n_cols = rows.stop - rows.start, cols.stop - cols.start
    x_origin = float(grid["x"][cols.start]) - grid["dx"] / 2
    y_origin = float(grid["y"][rows.start]) - grid["dy"] / 2
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(grid["epsg"])
    out.write_text(
        f'<VRTDataset rasterXSize="{n_cols}" rasterYSize="{n_rows}">\n'
        f"  <SRS>{srs.ExportToWkt()}</SRS>\n"
        f"  <GeoTransform>{x_origin}, {grid['dx']}, 0.0, {y_origin}, 0.0, {grid['dy']}</GeoTransform>\n"
        '  <VRTRasterBand dataType="CFloat32" band="1">\n'
        "    <SimpleSource>\n"
        f'      <SourceFilename relativeToVRT="0">HDF5:"{h5_path}":/{GRIDS}/frequency{frequency}/{polarization}</SourceFilename>\n'
        "      <SourceBand>1</SourceBand>\n"
        f'      <SrcRect xOff="{cols.start}" yOff="{rows.start}" xSize="{n_cols}" ySize="{n_rows}"/>\n'
        f'      <DstRect xOff="0" yOff="0" xSize="{n_cols}" ySize="{n_rows}"/>\n'
        "    </SimpleSource>\n"
        "  </VRTRasterBand>\n"
        "</VRTDataset>\n"
    )
    return out


# gzip HDF5 reads are serialized by the HDF5 library; ZSTD GeoTIFF tiles read 2.5x faster per thread and in parallel
TIF_OPTIONS = ["TILED=YES", "BLOCKXSIZE=512", "BLOCKYSIZE=512", "BIGTIFF=YES", "COMPRESS=ZSTD", "ZSTD_LEVEL=1"]


def write_tif(h5_path: Path, bbox: tuple[float, float, float, float], frequency: str = FREQUENCY, polarization: str = POLARIZATION) -> Path:
    """Copy the AOI window of one frequency and polarization to <vrt_path() stem>.tif (ZSTD) and point vrt_path() at it; returns the VRT.

    Kept when the GeoTIFF is newer than the HDF5.
    """
    from osgeo import gdal

    gdal.UseExceptions()
    vrt = vrt_path(Path(h5_path).absolute(), frequency, polarization)
    tif = vrt.with_suffix(".tif")
    if not (tif.is_file() and tif.stat().st_mtime > Path(h5_path).resolve().stat().st_mtime):
        write_vrt(h5_path, bbox, frequency, polarization)
        partial = tif.with_name(tif.name + ".partial")
        gdal.Translate(str(partial), str(vrt), format="GTiff", creationOptions=TIF_OPTIONS)
        partial.replace(tif)
    gdal.Translate(str(vrt), str(tif), format="VRT")
    return vrt
