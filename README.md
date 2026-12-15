# Land Cover Animation Generator

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB)
![Sentinel-2 land cover](https://img.shields.io/badge/Sentinel--2-Land%20cover-358221)
![Vertical MP4 under 10 MB](https://img.shields.io/badge/MP4-Under%2010%20MB-1A5BAB)

Turn a Sentinel-2 land-cover map into a 23-second vertical video. The map releases colored grains class by class, and the grains settle into a 100% stacked bar. The full map returns at the end beside the completed chart.

## Animation samples

**Africa**

<img src="examples/africa-preview.webp" width="300" alt="Animated Africa map dissolving into a land-cover stacked bar">

[Full Africa MP4](examples/africa-2025.mp4)

<table>
  <tr><th>Saudi Arabia · المملكة العربية السعودية</th><th>Brazil</th></tr>
  <tr>
    <td><img src="examples/saudi-arabia-preview.webp" width="270" alt="Animated Saudi Arabia map dissolving into a land-cover stacked bar"></td>
    <td><img src="examples/brazil-preview.webp" width="270" alt="Animated Brazil map dissolving into a land-cover stacked bar"></td>
  </tr>
  <tr>
    <td><a href="examples/saudi-arabia-2025.mp4">Full Saudi Arabia MP4</a></td>
    <td><a href="examples/brazil-2025.mp4">Full Brazil MP4</a></td>
  </tr>
</table>

## Windows batch launcher

Keep [Download_Landcover.bat](Download_Landcover.bat), the Python script, and `requirements.txt` in the same folder. Install [Python 3.12](https://www.python.org/downloads/) and enable **Add Python to PATH** during setup.

1. Double-click `Download_Landcover.bat`.
2. Type a country name or ISO code, such as `Tanzania`, `Uzbekistan`, or `GBR`, then press **Enter**. You can also enter `Africa`.
3. Press **G** to download the data and generate a video. Press **D** to download the source tiles and boundaries only.

The launcher installs missing Python packages on the first run. It reuses cached files from `landcover-cache`. Mode **G** writes the vertical MP4 to `landcover-output`. Downloads require an internet connection when the source files are missing. Country names come from Natural Earth. **G** needs enough valid Esri land-cover data to produce a chart.

The same options work in a terminal:

```bash
python Landcover_Map_To_Stacked_Bar.py Tanzania
python Landcover_Map_To_Stacked_Bar.py Tanzania --download-only
```

## Quick start

Open a terminal in the project folder. Use Python 3.12 with pip.

```bash
python -m pip install -r requirements.txt
python Landcover_Map_To_Stacked_Bar.py
```

This renders Saudi Arabia and Brazil at **1080 × 1920**, **24 fps**, and **23 seconds**. The first run downloads source data. The script reuses those downloads from `landcover-cache` and writes the MP4s to `landcover-output`. The `imageio-ffmpeg` package supplies the video encoder.

```bash
# Render Africa or one country
python Landcover_Map_To_Stacked_Bar.py Africa
python Landcover_Map_To_Stacked_Bar.py "Saudi Arabia"
python Landcover_Map_To_Stacked_Bar.py Brazil

# Write a four-frame preview without encoding a video
python Landcover_Map_To_Stacked_Bar.py Brazil --preview-only

# See options for custom folders, fonts, and FFmpeg
python Landcover_Map_To_Stacked_Bar.py --help
```

On Windows, if you installed Python with the Windows launcher, you can use `py -3.12` in place of `python`.

## Run with R

Install [R](https://cran.r-project.org/) and [FFmpeg](https://ffmpeg.org/download.html). In the R console, install the spatial package once:

```r
install.packages("terra")
```

In a terminal in the project folder, run:

```bash
Rscript Landcover_Map_To_Stacked_Bar.R Uzbekistan
```

The output is `landcover-output/Uzbekistan_Landcover_2025_R.mp4`. The same script also accepts `Africa`, `Brazil`, and `"Saudi Arabia"`. With no region argument, it renders Uzbekistan.

```bash
# Generate four stills to check the layout
Rscript Landcover_Map_To_Stacked_Bar.R Uzbekistan --preview-only

# Use custom folders and an explicit FFmpeg path on Windows
Rscript Landcover_Map_To_Stacked_Bar.R Uzbekistan --cache-dir "D:/landcover-cache" --output-dir "D:/videos" --ffmpeg "C:/ffmpeg/bin/ffmpeg.exe"
```

For the reference typography, install Playfair Display and Inter. The script uses your system serif and sans-serif fonts as fallbacks. For a specific font family, set `LANDCOVER_TITLE_FONT` or `LANDCOVER_BODY_FONT` before running R. On a system with Cairo graphics, the Saudi Arabia preview uses right-to-left Arabic text shaping.

The [R implementation](Landcover_Map_To_Stacked_Bar.R) uses `terra` for the equal-area raster and `grid` to draw each frame. FFmpeg encodes the finished frames. The R and Python renderers use the same palette, layouts, class percentages to displayed precision in Uzbekistan, and timing. Individual grain paths and raster edges can look slightly different.

[Watch the Uzbekistan R export](examples/uzbekistan-r-2025.mp4).

## How it works

The [commented Python script](Landcover_Map_To_Stacked_Bar.py) follows the full workflow:

1. Fetch the 2025 class rasters and Natural Earth boundaries.
2. Clip and resample the categorical raster to a local equal-area grid using nearest neighbor.
3. Divide each class count by the total count for the displayed classes. Clouds, snow or ice, and cells without data are excluded from that denominator.
4. Sample grain origins on the display map and animate them along cubic Bézier curves. The source cell counts set each segment's final height, and the share of grains that have landed controls how fast it fills.
5. Pass the rendered frames to FFmpeg and verify that the final file is smaller than 10,000,000 bytes.

## Map stickers

Transparent PNGs use the same land-cover palette as the animations.

| Africa | Saudi Arabia | Brazil |
| --- | --- | --- |
| [<img src="stickers/africa.png" width="180" alt="Africa land-cover sticker">](stickers/africa.png) | [<img src="stickers/saudi-arabia.png" width="180" alt="Saudi Arabia land-cover sticker">](stickers/saudi-arabia.png) | [<img src="stickers/brazil.png" width="180" alt="Brazil land-cover sticker">](stickers/brazil.png) |

## Data and credits

Land cover from the 2025 [Esri Sentinel-2 10 m Land Use/Land Cover Time Series](https://livingatlas.arcgis.com/landcoverexplorer/), produced by Impact Observatory, Microsoft, and Esri. National boundaries from [Natural Earth](https://www.naturalearthdata.com/). Maps and stickers use a custom bright display palette and are resampled for visualization.

The Africa animation computes its area shares on a 1.85 km equal-area grid covering mainland Africa, Madagascar, and regional islands.
