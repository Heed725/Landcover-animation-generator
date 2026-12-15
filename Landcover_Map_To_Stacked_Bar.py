#!/usr/bin/env python3
"""Turn a real 2025 Esri land-cover map into a 23-second vertical video.

Setup with regular Python (use Python 3.12 for the tested setup):
    python -m pip install numpy pillow scipy rasterio imageio-ffmpeg arabic-reshaper python-bidi

On Windows, if you use the Python launcher, use "py -3.12" in place of "python".

Generate the Saudi Arabia and Brazil videos, or choose a region:
    python Landcover_Map_To_Stacked_Bar.py
    python Landcover_Map_To_Stacked_Bar.py "Saudi Arabia"
    python Landcover_Map_To_Stacked_Bar.py Brazil --preview-only
    python Landcover_Map_To_Stacked_Bar.py Africa

There are five steps below: fetch the map and boundary, clip and reproject,
count classes, animate the grains, and encode to MP4. Only the download step
requires Internet access. The cache keeps the downloaded data for reruns.
Use --font-dir to pick local font files. The script uses FFmpeg from the
imageio-ffmpeg package by default. Use --ffmpeg to choose another executable.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import re
import subprocess
from tempfile import TemporaryDirectory
import time
import unicodedata
from urllib.parse import urlencode
from urllib.request import urlopen

import imageio_ffmpeg
import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.features import bounds as geometry_bounds, rasterize
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject, transform_geom
from PIL import Image, ImageColor, ImageDraw, ImageFont, features as pillow_features
from scipy.ndimage import binary_dilation, gaussian_filter

WIDTH, HEIGHT, FPS, SECONDS = 1080, 1920, 24, 23
YEAR = 2025
MAX_BYTES = 10_000_000
BACKGROUND, INK, MUTED = "#F7F9F6", "#182522", "#53635D"
GRAIN_STEP = 3  # About one sampled origin per 3 × 3 display pixels per class.
BAR_X, BAR_W, BAR_TOP, BAR_BOTTOM = 899, 101, 552, 1368

# ArcGIS supplies integer class IDs. These are the custom bright display colors.
PALETTE = {
    11: ("Rangeland", "#EECFA8"),
    2: ("Trees", "#358221"),
    5: ("Crops", "#FFDB5C"),
    1: ("Water", "#1A5BAB"),
    7: ("Built area", "#ED022A"),
    4: ("Flooded vegetation", "#87D19E"),
    8: ("Bare ground", "#EDE9E4"),
}
KNOWN_CLASS_CODES = [*PALETTE, 9, 10]  # Snow/ice and clouds are valid source IDs.
TIMINGS = [(2.35, 2.87), (5.23, 2.34), (7.70, 2.12), (9.98, 2.05),
           (12.16, 1.64), (14.01, 1.40), (15.60, 1.40)]

BASE = "https://ic.imagery1.arcgis.com/arcgis/rest/services/Sentinel2_10m_LandCover/ImageServer/exportImage"
NE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_0_countries.geojson"
INSTANT = int(datetime(YEAR, 6, 1, tzinfo=timezone.utc).timestamp() * 1000)

# ISO3, LAEA center latitude/longitude, cell size in meters, expected
# boundary area in km², and download boxes (west, south, east, north).
# Brazil and Africa use overlapping tiles to stay within the server size limit.
# Africa has no single ISO3 code; the boundary is assembled from Natural Earth.
COUNTRIES = {
    "Saudi Arabia": ("SAU", 24.0, 45.0, 570, (1_900_000, 1_960_000),
                      [(33.85, 15.75, 56.50, 32.75)]),
    "Brazil": ("BRA", -14.0, -52.2, 950, (8_300_000, 8_700_000),
               [(w, s, e, n) for w, e in [(-75.0, -51.8), (-53.0, -27.7)]
                for s, n in [(-34.4, -11.8), (-13.1, 6.10)]]),
    "Uzbekistan": ("UZB", 41.4, 64.5, 335, (420_000, 470_000),
                   [(55.55, 36.80, 64.80, 46.00), (64.25, 36.80, 73.75, 46.00)]),
    "Africa": (None, 5.0, 20.0, 1_850, (29_000_000, 32_000_000),
               [(w, s, e, n) for w, e in [(-26.2, 3.2), (2.5, 32.5), (31.8, 58.2)]
                for s, n in [(-35.9, -9.5), (-10.2, 14.8), (14.1, 38.2)]]),
}
DEFAULT_REGIONS = ("Saudi Arabia", "Brazil")


# 1–2. Download class rasters and extract the national equal-area grid.
def get(url):
    for attempt in range(3):
        try:
            with urlopen(url,timeout=75) as response:
                return response.read()
        except (OSError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(2*(attempt+1))

def query(box):
    west,south,east,north = box
    aspect = .749*(east-west)/(north-south)
    w,h = (3900,round(3900/aspect)) if aspect>=1 else (round(3900*aspect),3900)
    params = {
        'f':'image','bbox':','.join(map(str,box)),'bboxSR':4326,'imageSR':6933,
        'size':f'{max(1, w)},{max(1, h)}','format':'tiff','pixelType':'U8','interpolation':'RSP_NearestNeighbor',
        'time':f'{INSTANT},{INSTANT}','renderingRule':json.dumps({'rasterFunction':'None'}),
        'mosaicRule':json.dumps({'mosaicMethod':'esriMosaicNorthwest','mosaicOperation':'MT_FIRST'}),
    }
    return BASE+'?'+urlencode(params)

def download_tile(cache, key, index, url):
    path = cache / f'{key}_2025_tile_{index}.tif'
    if path.is_file():
        with path.open("rb") as cached:
            if cached.read(4) in (b"II*\x00", b"MM\x00*"):
                return str(path)
    raw = get(url)
    if raw[:2] not in (b'II',b'MM'):
        raise RuntimeError(f'{key} raster {index}: {raw[:350]!r}')
    path.write_bytes(raw)
    print(f'Downloaded {key} tile {index}',flush=True)
    return str(path)

def region_geometry(iso, features):
    if iso is not None:
        return next(f["geometry"] for f in features
                    if f["properties"]["ADM0_A3"] == iso)

    # Keep mainland Africa, Madagascar and the regional islands. Natural Earth
    # assigns Seychelles and Mauritius to an open-ocean group, so add them here.
    # Retain France's western Indian Ocean islands and omit subantarctic islands.
    polygons = []
    for feature in features:
        props = feature["properties"]
        code = props["ADM0_A3"]
        if props["CONTINENT"] != "Africa" and code not in {"SYC", "MUS", "FRA"}:
            continue
        geometry = feature["geometry"]
        parts = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
        for coordinates in parts:
            polygon = {"type": "Polygon", "coordinates": coordinates}
            west, south, east, north = geometry_bounds(polygon)
            if code == "FRA" and not (42 <= west <= east <= 58 and -24 <= south <= north <= -10):
                continue
            if south >= -36:
                polygons.append(coordinates)
    if not polygons:
        raise RuntimeError("Natural Earth returned no African polygons.")
    return {"type": "MultiPolygon", "coordinates": polygons}


def equal_area_crs(lat, lon):
    return CRS.from_proj4(
        f"+proj=laea +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +no_defs"
    )


def country_key(value):
    ascii_name = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return "".join(char for char in ascii_name.casefold() if char.isalnum())


def country_filename(name):
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", ascii_name).strip("_")


def download_boxes(parts):
    """Cover separate land parts without requesting the ocean between them."""
    step_x, step_y, overlap = 18, 14, .18
    clipped = {}
    for west, south, east, north in parts:
        west, south = max(-180, west - overlap), max(-86, south - overlap)
        east, north = min(180, east + overlap), min(86, north + overlap)
        if west >= east or south >= north:
            continue
        for ix in range(math.floor(west / step_x), math.ceil(east / step_x)):
            for iy in range(math.floor(south / step_y), math.ceil(north / step_y)):
                x, y = ix * step_x, iy * step_y
                piece = (max(west, x - overlap), max(south, y - overlap),
                         min(east, x + step_x + overlap), min(north, y + step_y + overlap))
                key = (ix, iy)
                if key in clipped:
                    a, b, c, d = clipped[key]
                    piece = (min(a, piece[0]), min(b, piece[1]),
                             max(c, piece[2]), max(d, piece[3]))
                clipped[key] = piece
    return [clipped[key] for key in sorted(clipped)]


def resolve_region(value, features):
    requested = country_key(value)
    for name in COUNTRIES:
        if country_key(name) == requested:
            return name, COUNTRIES[name], country_filename(name).lower()
    if not requested:
        raise ValueError("Type a country name or ISO code.")
    requested = {"uk": "gbr", "usa": "usa", "drc": "cod",
                 "unitedstates": "usa", "ivorycoast": "civ",
                 "turkiye": "tur"}.get(requested, requested)
    fields = ("ADM0_A3", "ISO_A2", "ISO_A3", "ADMIN", "NAME", "NAME_LONG",
              "FORMAL_EN", "BRK_NAME", "ABBREV")
    matches = [
        feature for feature in features
        if any(country_key(feature["properties"].get(field) or "") == requested
               for field in fields)
    ]
    if len(matches) > 1:
        names = ", ".join(feature["properties"]["ADMIN"] for feature in matches)
        raise ValueError(f"{value!r} matches multiple boundaries: {names}. Use an ISO code.")
    if not matches:
        raise ValueError(f"Unknown country or territory: {value!r}. Try a full name or ISO code.")
    feature = matches[0]
    props = feature["properties"]
    iso = props["ADM0_A3"]
    # Preserve the presets and cache names when they are selected by ISO.
    for name, config in COUNTRIES.items():
        if config[0] == iso:
            return name, config, country_filename(name).lower()
    geometry = feature["geometry"]
    coords = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    parts = [geometry_bounds({"type": "Polygon", "coordinates": poly}) for poly in coords]
    boxes = download_boxes(parts)
    if not boxes:
        raise ValueError(f"No supported raster coverage for {props['ADMIN']}.")
    w, s, e, n = max(parts, key=lambda a: (a[2] - a[0]) * (a[3] - a[1]))
    lat, lon = (s + n) / 2, (w + e) / 2
    border = transform_geom("EPSG:4326", equal_area_crs(lat, lon), geometry)
    xmin, ymin, xmax, ymax = geometry_bounds(border)
    width, height = xmax - xmin, ymax - ymin
    cell = math.ceil(max(15, width / 4800, height / 4800, math.sqrt(width * height / 11_000_000)))
    return props["NAME_LONG"] or props["ADMIN"], (iso, lat, lon, cell, None, boxes), f"auto_{iso.lower()}"


def equal_area_cells(name, config, features, paths):
    """Clip the tiles to the region and sample on an equal-area grid."""
    iso, lat, lon, resolution, expected, _ = config
    # Equal-sized ground cells let us calculate share of area by counting cells.
    target_crs = equal_area_crs(lat, lon)
    border = transform_geom("EPSG:4326", target_crs, region_geometry(iso, features))
    xmin, ymin, xmax, ymax = geometry_bounds(border)
    x0 = (math.floor(xmin / resolution) - 4) * resolution
    y0 = (math.ceil(ymax / resolution) + 4) * resolution
    width = math.ceil((xmax - x0) / resolution) + 4
    height = math.ceil((y0 - ymin) / resolution) + 4
    transform = from_origin(x0, y0, resolution, resolution)
    classes = np.zeros((height, width), dtype=np.uint8)

    # The export explicitly requests EPSG:6933. Read the stored grid origin and
    # resolution from the TIFF. Nearest neighbor preserves the integer class IDs.
    # Overlapping tiles share this output grid. A valid sample may overwrite an
    # earlier sample in the overlap, while missing cells leave existing data intact.
    with rasterio.Env(GTIFF_SRS_SOURCE="EPSG"):
        for path in paths:
            with rasterio.open(path) as tile:
                reproject(
                    source=tile.read(1),
                    destination=classes,
                    src_transform=tile.transform,
                    src_crs="EPSG:6933",
                    src_nodata=0,
                    dst_transform=transform,
                    dst_crs=target_crs,
                    dst_nodata=0,
                    init_dest_nodata=False,
                    resampling=Resampling.nearest,
                )

    # Rasterize the national polygon onto the same grid, using cell centers.
    country_mask = rasterize(
        [(border, 1)], out_shape=classes.shape, transform=transform, dtype="uint8"
    ).astype(bool)
    area = country_mask.sum() * resolution**2 / 1e6
    print(f"{name}: raster mask covers {area:,.0f} km²", flush=True)
    if not country_mask.any() or (expected and not expected[0] < area < expected[1]):
        raise RuntimeError(f"Unexpected boundary area for {name}: {area:,.0f} km²")
    if (~np.isin(classes[country_mask], KNOWN_CLASS_CODES)).mean() >= 0.013:
        raise RuntimeError(f"Too many missing or invalid pixels in {name}")
    return classes, country_mask


def load_font(size, candidates, font_dir=None):
    """Look in the supplied directory, workspace fonts, and common system fonts."""
    roots = [
        Path("/usr/share/fonts/truetype/artifacts/inter"),
        Path("/usr/share/fonts/truetype/artifacts/playfair-display"),
        Path("/usr/share/fonts/truetype/noto"),
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("C:/Windows/Fonts"),
        Path("/System/Library/Fonts/Supplemental"),
    ]
    if font_dir:
        roots.insert(0, font_dir)
    for name in candidates:
        for path in [*(root / name for root in roots), name]:
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    raise RuntimeError(f"Missing font: install one of {', '.join(candidates)} or set --font-dir.")


def draw_text(draw, point, label, face, fill=INK, anchor="lm"):
    draw.text(point, label, font=face, fill=fill, anchor=anchor)

def rgb(color):
    return ImageColor.getrgb(color)

def percent(fraction):
    value = 100*fraction
    if 0 < value < .01:
        return '<0.01%'
    return f'{value:.2f}%' if value < 2 else f'{value:.1f}%'

def ease(value):
    p = np.clip(value,0,1)
    return p*p*(3-2*p)

def blend(a, b, t):
    return np.rint(a*(1-t)+b*t).astype('uint8')

def build_animation(country, data, mask, font_dir):
    """Return a function that renders one frame at any time in seconds."""
    saudi = country == "Saudi Arabia"
    rng = np.random.default_rng(52952)

    def font(size, bold=False):
        names = (
            ["Inter_700Bold.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"]
            if bold else ["Inter_400Regular.ttf", "arial.ttf", "DejaVuSans.ttf"]
        )
        return load_font(size, names, font_dir)

    # 3. Count the equal-area cells for each displayed class.
    # This denominator excludes outside pixels, no-data, clouds, and snow/ice.
    # It comes from the source grid before any resizing for the video.
    usable = mask & np.isin(data, list(PALETTE))
    if usable.sum() / mask.sum() <= .85:
        raise RuntimeError(f"Fewer than 85% of cells can be classified in {country}.")
    cloud_fraction = np.count_nonzero(mask & (data==10))/mask.sum()
    counts = np.bincount(data[usable], minlength=256)
    fractions = counts/counts.sum()
    codes = sorted((k for k in PALETTE if counts[k]), key=lambda k:-counts[k])
    print(f"\n{country} — share of mapped area", flush=True)
    for code in codes:
        print(f"  {PALETTE[code][0]:<20} {counts[code]:>11,} cells   {percent(fractions[code]):>8}", flush=True)
    iy, ix = np.where(mask)
    crop = np.s_[iy.min()-3:iy.max()+4,ix.min()-3:ix.max()+4]
    classes = np.where(usable,data,0)[crop]
    aspect = classes.shape[1]/classes.shape[0]
    # 4. Prepare the visual map and the target chart at display resolution.
    # The opening map briefly fills the frame, then shrinks to make room for the bar.
    map_w = min(820, round(aspect * 900))
    map_h = round(map_w / aspect)
    map_x = max(50, (BAR_X - 60 - map_w) // 2)
    map_y = 942 - map_h // 2
    opening_w = min(964, round(aspect * 989))
    opening_h = round(opening_w / aspect)
    opening_x = (WIDTH - opening_w) // 2
    opening_y = 931 - opening_h // 2
    color_table = np.full((256,3),rgb(BACKGROUND),dtype='uint8')
    for code,(name,color) in PALETTE.items():
        color_table[code] = rgb(color)
    colored = Image.fromarray(color_table[classes])
    opening = colored.resize((opening_w,opening_h),Image.Resampling.BOX)
    picture = np.asarray(colored.resize((map_w,map_h),Image.Resampling.BOX))
    screen = np.asarray(Image.fromarray(classes).resize((map_w,map_h),Image.Resampling.NEAREST))
    footprint = screen > 0
    ghost = np.full_like(picture,rgb(BACKGROUND))
    ghost[footprint] = rgb('#EDF2EB')
    ghost[binary_dilation(footprint)&~footprint] = rgb('#DCE6DB')

    title = load_font(156, ["PlayfairDisplay_700Bold.ttf", "georgiab.ttf", "DejaVuSerif-Bold.ttf"], font_dir)
    while title.getlength(country) > 967:
        title = title.font_variant(size=title.size - 2)
    f20, f26 = (font(size) for size in (20, 26))
    b26, b28, b30 = [font(s,True) for s in (26,28,30)]
    base = Image.new('RGB',(WIDTH,HEIGHT),BACKGROUND)
    d = ImageDraw.Draw(base)
    draw_text(d,(55,332),country,title,anchor='ls')
    if saudi:
        draw_text(d,(61,380),f"Sentinel-2 Land Cover · {YEAR}",b30,MUTED)
        # RAQM connects Arabic letters and renders them right to left when available.
        # The pip-installed reshaper and bidi libraries provide the same steps on
        # Pillow builds where RAQM is unavailable.
        arabic_title = load_font(
            45, ["NotoNaskhArabic-Bold.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"], font_dir
        )
        arabic_subtitle = load_font(
            27, ["NotoSansArabic-Regular.ttf", "arial.ttf", "DejaVuSans.ttf"], font_dir
        )
        for phrase, y, face, color in [
            ("المملكة العربية السعودية", 374, arabic_title, INK),
            ("الغطاء الأرضي", 417, arabic_subtitle, MUTED),
        ]:
            if pillow_features.check_feature("raqm"):
                d.text((1022, y), phrase, font=face, fill=color, anchor="rm",
                       direction="rtl", language="ar")
            else:
                from arabic_reshaper import reshape
                from bidi.algorithm import get_display

                d.text((1022, y), get_display(reshape(phrase)), font=face, fill=color, anchor="rm")
    else:
        draw_text(d,(61,381),'Sentinel-2 Land Cover',b30,MUTED)
        draw_text(d,(1022,381),str(YEAR),b28,MUTED,anchor='rm')
    draw_text(d,(58,1462),'Share of mapped area',b30)
    draw_text(d,(58,1741),'Source  Esri / Impact Observatory / Microsoft',f20,MUTED)
    if cloud_fraction >= .005:
        draw_text(d,(58,1773),f'Cloud-covered pixels excluded ({cloud_fraction:.1%})',f20,MUTED)
    legend_slots = {}
    for i,code in enumerate(codes):
        name,color = PALETTE[code]
        column,row = divmod(i,4)
        x,y,right = 58+503*column,1508+58*row,518+503*column
        legend_slots[code] = right,y
        d.rounded_rectangle((x,y-12,x+24,y+12),4,fill=color,outline='#CFD9CE')
        draw_text(d,(x+39,y),name,f26)
    base_pixels = np.asarray(base)

    chart_h = BAR_BOTTOM-BAR_TOP
    chart = Image.new('RGB',(BAR_W+40,chart_h+78),BACKGROUND)
    d = ImageDraw.Draw(chart)
    d.rounded_rectangle((20,39,20+BAR_W-1,39+chart_h-1),9,fill='#E7EDE6')
    draw_text(d,(20+BAR_W//2,18),'100%',f20,MUTED,anchor='mm')
    draw_text(d,(20+BAR_W//2,chart.height-17),'0%',f20,MUTED,anchor='mm')
    chart_x, chart_y = BAR_X-20, BAR_TOP-39
    chart_pixels = np.asarray(chart)
    clip_image = Image.new('L',(BAR_W,chart_h))
    ImageDraw.Draw(clip_image).rounded_rectangle((0,0,BAR_W-1,chart_h-1),9,fill=255)
    bar_mask = np.asarray(clip_image)>0

    # Choose real starting locations from each class on a coarse display grid.
    # A random offset and a gentle spatial pattern make the grains lift in a stream.
    # The number of grains is a rendering choice. Only the source counts size the bar.
    rows,cols = (map_h+GRAIN_STEP-1)//GRAIN_STEP,(map_w+GRAIN_STEP-1)//GRAIN_STEP
    x_grid,y_grid = np.meshgrid(np.arange(cols),np.arange(rows))
    smooth_noise = gaussian_filter(rng.normal(size=(rows,cols)),7)
    smooth_noise = np.clip(smooth_noise/(3*smooth_noise.std())+0.5,0,1)
    order_map = 0.63*(1-x_grid/cols)+0.14*(1-y_grid/rows)+0.15*rng.random((rows,cols))+0.13*smooth_noise
    release_map = np.full(screen.shape,99.,dtype='float32')
    grains = []
    height_so_far = 0.
    for code,(start,span) in zip(codes,TIMINGS):
        name,color = PALETTE[code]
        area = screen==code
        schedule = start+span*order_map
        clock = np.repeat(np.repeat(schedule,GRAIN_STEP,0),GRAIN_STEP,1)[:map_h,:map_w]
        release_map[area] = clock[area]
        py,px = np.where(area)
        # A rare class can disappear from the small display raster. Recover a
        # mapped source position so it can still contribute a visual grain.
        if not len(px):
            raw_y,raw_x = np.where(classes==code)
            px = np.minimum(map_w-1, raw_x*map_w//classes.shape[1])
            py = np.minimum(map_h-1, raw_y*map_h//classes.shape[0])
        blocks = (py//GRAIN_STEP)*cols+px//GRAIN_STEP
        permutation = rng.permutation(len(px))
        _, first = np.unique(blocks[permutation],return_index=True)
        chosen = permutation[first]
        py,px = py[chosen],px[chosen]
        departure = clock[py,px]
        flight = rng.uniform(.54,.98,len(px)) + (1-px/map_w)*.25
        arrival = departure+flight
        indices = np.argsort(arrival)
        rank = np.empty(len(px))
        rank[indices] = (np.arange(len(px))+rng.uniform(.08,.92,len(px)))/len(px)
        # Stack from the bottom. Each class gets its measured fraction of the bar
        # height. Very small classes may be thinner than one pixel at this scale.
        bottom = BAR_BOTTOM-round(chart_h*height_so_far)
        height_so_far += fractions[code]
        top = BAR_BOTTOM-round(chart_h*height_so_far)
        shades = np.clip(np.array(rgb(color))*rng.uniform(.83,1.08,(len(px),1)),0,255).astype('uint8')
        grains.append(dict(code=code,name=name,color=color,start=start,top=top,bottom=bottom,
            x=px+map_x,y=py+map_y,ex=rng.uniform(BAR_X+4,BAR_X+BAR_W-4,len(px)),
            ey=bottom-max(1,bottom-top)*rank-.3,departure=departure,flight=flight,
            arrivals=arrival[indices],arc=rng.uniform(-160,-24,len(px)),
            size=rng.random(len(px)),shades=shades))
    assert grains[-1]['top'] == BAR_TOP

    def frame(t):
        canvas = base_pixels.copy()
        reveal = float(ease((t-1.70)/.64))
        if reveal:
            rect = canvas[chart_y:chart_y+chart.height,chart_x:chart_x+chart.width]
            rect[:] = chart_pixels if reveal>=1 else blend(rect,chart_pixels,reveal)
        map_area = canvas[map_y:map_y+map_h,map_x:map_x+map_w]
        if t<2.35:
            p = float(ease((t-1.05)/1.30))
            width = round(opening_w+(map_w-opening_w)*p)
            height = round(opening_h+(map_h-opening_h)*p)
            x = round(opening_x+(map_x-opening_x)*p)
            y = round(opening_y+(map_y-opening_y)*p)
            canvas[y:y+height,x:x+width] = np.asarray(
                opening if not p else opening.resize((width,height),Image.Resampling.LANCZOS))
        else:
            restore = float(ease((t-18.65)/1.20))
            if restore >= 1:
                map_area[:] = picture
            else:
                still = t<release_map
                map_area[:] = ghost
                map_area[still] = picture[still]
                if restore:
                    map_area[:] = blend(map_area,picture,restore)

        active = None
        complete = []
        for g in grains:
            if t < g['start']:
                break
            active = g
            arrivals = g['arrivals']
            # Landing fraction controls the fill animation. At 1, the segment
            # reaches its final height, based on the measured area share.
            done = np.searchsorted(arrivals,t)/len(arrivals)
            bottom = g['bottom']
            top = round(bottom-(bottom-g['top'])*done)
            if top < bottom:
                area = canvas[top:bottom,BAR_X:BAR_X+BAR_W]
                area[bar_mask[top-BAR_TOP:bottom-BAR_TOP]] = rgb(g['color'])
            if done == 1:
                complete.append(g)
        for g in grains:
            elapsed = t-g['departure']
            flight = g['flight']
            flying = (elapsed>=0)&(elapsed<flight)
            if not flying.any():
                continue
            p = elapsed[flying]/flight[flying]
            q = 1-p
            x,y,ex,ey,sway = (g[k][flying] for k in ('x','y','ex','ey','arc'))
            # Cubic Bézier path from the sampled map cell to its bar landing point.
            # The two middle control points bend the flight for a pouring effect.
            sx = q**3*x+3*q*q*p*(x+(ex-x)*.28+34)+3*q*p*p*(ex-29)+p**3*ex
            sy = q**3*y+3*q*q*p*(y+sway*.48)+3*q*p*p*(ey-32+sway)+p**3*ey
            sx = np.clip(np.rint(sx).astype(int),2,WIDTH-3)
            sy = np.clip(np.rint(sy).astype(int),2,HEIGHT-3)
            shades = g['shades'][flying]
            canvas[sy,sx] = shades
            canvas[sy+1,sx] = shades
            canvas[sy,sx+1] = shades
            thick = g['size'][flying]>.37
            canvas[sy[thick]+1,sx[thick]+1] = shades[thick]
            large = g['size'][flying]>.95
            canvas[sy[large]-1,sx[large]] = shades[large]
            canvas[sy[large],sx[large]-1] = shades[large]

        out = Image.fromarray(canvas)
        d = ImageDraw.Draw(out)
        if active and t<18.65:
            label_y = 463 if saudi else 449
            d.rounded_rectangle((60,label_y-13,86,label_y+13),5,fill=active['color'],outline='#CFD9CE')
            draw_text(d,(102,label_y),active['name'],b28)
            px = round(122+d.textlength(active['name'],font=b28))
            draw_text(d,(px,label_y),percent(fractions[active['code']]),b28,MUTED)
        for g in complete:
            code = g['code']
            label = percent(fractions[code])
            draw_text(d,legend_slots[code],label,b26,anchor='rm')
            if g['bottom']-g['top']>=55:
                col = '#FFFFFF' if code in (1,2,7) else INK
                draw_text(d,(BAR_X+BAR_W//2,(g['top']+g['bottom'])//2),label,b26,col,'mm')
        return out
    return frame


# 5. Stream frames directly into FFmpeg. Keep the final MP4 only after it passes
# the byte limit. Most videos need one pass. A smaller rate is tried if needed.
def write_video(render_frame, filename, ffmpeg):
    with TemporaryDirectory(prefix="landcover-", dir=filename.parent) as temp:
        draft = Path(temp) / "draft.mp4"
        for maxrate in ("3050k", "2600k"):
            command = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "rawvideo", "-pix_fmt", "rgb24",
                "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS),
                "-i", "-", "-an", "-c:v", "libx264", "-preset", "fast",
                "-threads", "4", "-crf", "20", "-maxrate", maxrate,
                "-bufsize", maxrate, "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(draft),
            ]
            with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
                try:
                    for frame_no in range(SECONDS * FPS):
                        encoder.stdin.write(render_frame(frame_no / FPS).tobytes())
                        if frame_no % (FPS * 5) == 0:
                            print(f"  Rendered {frame_no // FPS} / {SECONDS} seconds", flush=True)
                    encoder.stdin.close()
                except BrokenPipeError as error:
                    raise RuntimeError("FFmpeg stopped while reading frames.") from error
                if encoder.wait() != 0:
                    raise RuntimeError("FFmpeg did not finish encoding.")

            size = draft.stat().st_size
            if size < MAX_BYTES:
                draft.replace(filename)
                print(f"Created {filename} ({size / 1e6:.2f} MB)", flush=True)
                return
            print(f"  File is {size / 1e6:.2f} MB. Retrying at a lower bitrate.", flush=True)
    raise RuntimeError(f"Could not fit {filename.name} under 10 MB.")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("country", nargs="*", help="Country name, ISO code, or Africa. Omit for Saudi Arabia and Brazil.")
    parser.add_argument("--cache-dir", type=Path, default=Path("landcover-cache"))
    parser.add_argument("--output-dir", type=Path, default=Path("landcover-output"))
    parser.add_argument("--font-dir", type=Path, help="Look here first for the optional fonts.")
    parser.add_argument("--ffmpeg", help="Override the FFmpeg supplied by imageio-ffmpeg.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--preview-only", action="store_true", help="Write only a 4-frame PNG.")
    modes.add_argument("--download-only", action="store_true", help="Cache data without making a video.")
    parser.add_argument("--country-from-env", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.country_from_env and args.country:
        parser.error("Provide the country at the launcher prompt.")
    values = [os.getenv("LANDCOVER_PROMPT_COUNTRY", "")] if args.country_from_env else args.country or DEFAULT_REGIONS
    if not all(country_key(value) for value in values):
        parser.error("Type a country name or ISO code.")
    ffmpeg = None
    if not (args.preview_only or args.download_only):
        ffmpeg = shutil.which(args.ffmpeg) if args.ffmpeg else imageio_ffmpeg.get_ffmpeg_exe()
        if not ffmpeg:
            parser.error("FFmpeg was not found. Check the --ffmpeg path.")

    args.cache_dir.mkdir(parents=True, exist_ok=True)
    boundary_file = args.cache_dir / "natural_earth_countries.geojson"
    if not boundary_file.exists():
        boundary_file.write_bytes(get(NE))
    boundaries = json.loads(boundary_file.read_text(encoding="utf-8"))["features"]
    try:
        # Keep distinct territories separate, but deduplicate name and ISO aliases.
        selected = {config[2]: config for config in (resolve_region(value, boundaries) for value in values)}
    except ValueError as error:
        parser.error(str(error))
    if not args.download_only:
        args.output_dir.mkdir(parents=True, exist_ok=True)

    # Fetch independent tiles concurrently, while rendering one country at a time.
    for country, config, key in selected.values():
        print(f"{country}: {len(config[-1])} raster tile(s)", flush=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(download_tile, args.cache_dir, key, i, query(box))
                    for i, box in enumerate(config[-1])]
            paths = [job.result() for job in jobs]
        if args.download_only:
            print(f"Source data ready in {args.cache_dir.resolve()}", flush=True)
            continue
        data, mask = equal_area_cells(country, config, boundaries, paths)
        render_frame = build_animation(country, data, mask, args.font_dir)
        if args.preview_only:
            preview = Image.new("RGB", (1080, 480))
            for i, t in enumerate((0, 4.6, 9.2, 22.0)):
                thumb = render_frame(t).resize((270, 480), Image.Resampling.LANCZOS)
                preview.paste(thumb, (270 * i, 0))
            filename = args.output_dir / f"{country_filename(country).lower()}_preview.png"
            preview.save(filename)
            print(f"Created {filename}", flush=True)
        else:
            filename = args.output_dir / f"{country_filename(country)}_Landcover_{YEAR}.mp4"
            write_video(render_frame, filename, ffmpeg)


if __name__ == "__main__":
    main()
