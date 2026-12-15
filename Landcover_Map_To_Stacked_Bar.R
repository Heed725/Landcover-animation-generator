#!/usr/bin/env Rscript
# Sentinel-2 land cover: animate sampled map pixels into an area-share chart.
# Run Rscript Landcover_Map_To_Stacked_Bar.R Uzbekistan --help for options.

PALETTE <- data.frame(
  code = c(11L, 2L, 5L, 1L, 7L, 4L, 8L),
  name = c("Rangeland", "Trees", "Crops", "Water", "Built area",
           "Flooded vegetation", "Bare ground"),
  color = c("#EECFA8", "#358221", "#FFDB5C", "#1A5BAB", "#ED022A", "#87D19E", "#EDE9E4")
)
WIDTH <- 1080L
HEIGHT <- 1920L
FPS <- 24L
SECONDS <- 23L
YEAR <- 2025L
BG <- "#F7F9F6"
INK <- "#182522"
MUTED <- "#53635D"
BAR <- c(x = 899L, width = 101L, top = 552L, bottom = 1368L)
START <- c(2.35, 5.23, 7.70, 9.98, 12.16, 14.01, 15.60)
SPAN <- c(2.87, 2.34, 2.12, 2.05, 1.64, 1.40, 1.40)
NE <- paste0("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/",
             "master/geojson/ne_10m_admin_0_countries.geojson")
ESRI <- paste0("https://ic.imagery1.arcgis.com/arcgis/rest/services/",
               "Sentinel2_10m_LandCover/ImageServer/exportImage")

tiles <- function(longitudes, latitudes) {
  do.call(rbind, lapply(longitudes, function(x)
    do.call(rbind, lapply(latitudes, function(y) c(x[1], y[1], x[2], y[2])))))
}

REGIONS <- list(
  Uzbekistan = list(iso = "UZB", lat = 41.4, lon = 64.5, cell = 335,
                    boxes = tiles(list(c(55.55, 64.8), c(64.25, 73.75)), list(c(36.8, 46)))),
  "Saudi Arabia" = list(iso = "SAU", lat = 24, lon = 45, cell = 570,
                        boxes = matrix(c(33.85, 15.75, 56.50, 32.75), nrow = 1)),
  Brazil = list(iso = "BRA", lat = -14, lon = -52.2, cell = 950,
                boxes = tiles(list(c(-75,-51.8),c(-53,-27.7)),
                              list(c(-34.4,-11.8),c(-13.1,6.1)))),
  Africa = list(iso = NULL, lat = 5, lon = 20, cell = 1850,
                boxes = tiles(list(c(-26.2,3.2),c(2.5,32.5),c(31.8,58.2)),
                              list(c(-35.9,-9.5),c(-10.2,14.8),c(14.1,38.2))))
)

download <- function(url, path) {
  if (file.exists(path)) return(path)
  part <- tempfile(tmpdir = dirname(path))
  on.exit(unlink(part))
  old <- options(timeout = max(120, getOption("timeout")))
  on.exit(options(old), add = TRUE)
  for (attempt in seq_len(3L)) {
    result <- try(utils::download.file(url, part, mode = "wb", quiet = TRUE), silent = TRUE)
    if (identical(result, 0L) && file.size(part) > 0 && file.rename(part, path)) {
      message("Downloaded ", basename(path))
      return(path)
    }
  }
  stop("Could not download ", url, call. = FALSE)
}

esri_url <- function(box) {
  ratio <- .749 * (box[3] - box[1]) / (box[4] - box[2])
  size <- if (ratio >= 1) c(3900, round(3900 / ratio)) else c(round(3900 * ratio), 3900)
  ms <- format(as.numeric(as.POSIXct("2025-06-01", tz = "UTC")) * 1000, scientific = FALSE)
  args <- c(f = "image", bbox = paste(box, collapse = ","), bboxSR = 4326, imageSR = 6933,
            size = paste(size, collapse = ","), format = "tiff", pixelType = "U8",
            interpolation = "RSP_NearestNeighbor", time = paste(ms, ms, sep = ","),
            renderingRule = '{"rasterFunction":"None"}',
            mosaicRule = '{"mosaicMethod":"esriMosaicNorthwest","mosaicOperation":"MT_FIRST"}')
  paste0(ESRI, "?", paste(names(args), vapply(args, utils::URLencode, "", reserved = TRUE),
                          sep = "=", collapse = "&"))
}

boundary <- function(admin, cfg) {
  if (!is.null(cfg$iso)) return(admin[admin$ADM0_A3 == cfg$iso, ])
  # Natural Earth lists Mauritius and Seychelles separately from mainland Africa.
  regions <- terra::disagg(admin[admin$CONTINENT == "Africa" |
                                  admin$ADM0_A3 %in% c("MUS", "SYC", "FRA"), ])
  keep <- vapply(seq_len(nrow(regions)), function(i) {
    e <- as.vector(terra::ext(regions[i, ]))
    e[3] >= -36 && (regions$ADM0_A3[i] != "FRA" ||
      (e[1] >= 42 && e[2] <= 58 && e[3] >= -24 && e[4] <= -10))
  }, logical(1))
  regions[keep, ]
}

read_landcover <- function(region, cache) {
  cfg <- REGIONS[[region]]
  key <- gsub(" ", "_", tolower(region), fixed = TRUE)
  admin <- terra::vect(download(NE, file.path(cache, "natural_earth_countries.geojson")))
  crs <- sprintf("+proj=laea +lat_0=%s +lon_0=%s +datum=WGS84 +units=m +no_defs", cfg$lat, cfg$lon)
  shape <- terra::project(boundary(admin, cfg), crs)
  e <- as.vector(terra::ext(shape))
  r <- cfg$cell
  bounds <- c(floor(e[1] / r) - 4, ceiling(e[2] / r) + 4,
              floor(e[3] / r) - 4, ceiling(e[4] / r) + 4) * r
  grid <- terra::rast(ext = terra::ext(bounds), resolution = r, crs = crs)
  merged <- NULL
  for (i in seq_len(nrow(cfg$boxes))) {
    path <- download(esri_url(cfg$boxes[i, ]),
                     file.path(cache, sprintf("%s_%d_tile_%d.tif", key, YEAR, i - 1L)))
    tile <- terra::rast(path)
    # Esri's requested output CRS takes precedence over the TIFF's CRS metadata.
    terra::crs(tile) <- "EPSG:6933"
    terra::NAflag(tile) <- 0
    mapped <- terra::project(tile, grid, method = "near")
    merged <- if (is.null(merged)) mapped else terra::cover(mapped, merged)
  }
  mask <- terra::as.matrix(terra::rasterize(shape, grid, field = 1, background = 0), wide = TRUE) == 1
  classes <- terra::as.matrix(merged, wide = TRUE)
  counts <- tabulate(match(classes[mask], PALETTE$code), nbins = nrow(PALETTE))
  if (!any(mask) || sum(counts) / sum(mask) <= .85) stop("Too few valid land-cover samples.")
  cloud <- sum(classes[mask] == 10, na.rm = TRUE) / sum(mask)
  col <- which(colSums(mask) > 0)
  row <- which(rowSums(mask) > 0)
  # Trim to the boundary after counting at equal area. The map image uses a
  # separate, smaller display grid and never determines the segment heights.
  classes[!mask | is.na(classes)] <- 0L
  classes[!(classes %in% PALETTE$code)] <- 0L
  classes <- classes[seq(min(row)-3L, max(row)+3L), seq(min(col)-3L, max(col)+3L), drop = FALSE]
  list(classes = classes, counts = counts, cloud = cloud)
}

percentage <- function(p) {
  p <- p * 100
  if (p < .01) "<0.01%" else if (p < 2) sprintf("%.2f%%", p) else sprintf("%.1f%%", p)
}
smooth <- function(p) {
  p <- pmin(1, pmax(0, p))
  p * p * (3 - 2 * p)
}
resize_grid <- function(x, w, h) {
  rows <- floor((seq_len(h) - .5) * nrow(x) / h) + 1L
  cols <- floor((seq_len(w) - .5) * ncol(x) / w) + 1L
  x[rows, cols, drop = FALSE]
}
choose_font <- function(preferred, fallback) {
  fc <- Sys.which("fc-list")
  if (nzchar(fc) && any(grepl(preferred, system2(fc, stdout = TRUE), fixed = TRUE))) {
    preferred
  } else {
    fallback
  }
}

make_animation <- function(region, data) {
  set.seed(52952)
  aspect <- ncol(data$classes) / nrow(data$classes)
  mw <- min(820L, round(aspect * 900))
  mh <- round(mw / aspect)
  mx <- max(50L, floor((BAR[["x"]] - 60 - mw) / 2))
  my <- 942L - floor(mh / 2)
  ow <- min(964L, round(aspect * 989))
  oh <- round(ow / aspect)
  ox <- floor((WIDTH - ow) / 2)
  oy <- 931L - floor(oh / 2)
  screen <- resize_grid(data$classes, mw, mh)
  opening <- resize_grid(data$classes, ow, oh)
  lut <- rep(BG, 12L)
  lut[PALETTE$code + 1L] <- PALETTE$color
  opening_map <- as.raster(matrix(lut[opening + 1L], oh, ow))
  picture <- matrix(lut[screen + 1L], mh, mw)
  ghost <- ifelse(screen > 0, "#EDF2EB", BG)
  top <- BAR[["top"]]; bottom <- BAR[["bottom"]]; bx <- BAR[["x"]]; bw <- BAR[["width"]]
  chart_height <- bottom - top

  shares <- data$counts / sum(data$counts)
  order_class <- order(-shares)
  order_class <- order_class[shares[order_class] > 0]
  s <- shares[order_class]
  ends <- bottom - round(chart_height * c(0, cumsum(s)))
  names <- PALETTE$name[order_class]; colors <- PALETTE$color[order_class]
  labels <- vapply(s, percentage, "")
  for (i in seq_along(s)) message(names[i], ": ", labels[i])

  # One sampled origin per class per 3×3 screen block. Use actual raster
  # positions, stagger the departure, and assign vertical landing positions
  # in arrival order so each measured bar segment fills from bottom to top.
  step <- 3L
  nx <- ceiling(mw / step); ny <- ceiling(mh / step)
  blocks_x <- (seq_len(mw) - 1L) %/% step
  blocks_y <- (seq_len(mh) - 1L) %/% step
  soft <- resize_grid(matrix(runif(13L * 12L), 12L, 13L), nx, ny)
  timing <- outer(.14 * (1 - (seq_len(ny) - 1L) / ny),
                  .63 * (1 - (seq_len(nx) - 1L) / nx), "+") +
    .15 * matrix(runif(nx * ny), ny, nx) + .13 * soft
  timing <- timing[blocks_y + 1L, blocks_x + 1L]
  release <- matrix(99, mh, mw)
  grains <- vector("list", length(s))
  for (i in seq_along(s)) {
    code <- PALETTE$code[order_class[i]]
    visible <- screen == code
    clock <- START[i] + SPAN[i] * timing
    release[visible] <- clock[visible]
    from <- which(visible, arr.ind = TRUE)
    if (!nrow(from)) {
      from <- which(data$classes == code, arr.ind = TRUE)
      from <- cbind(pmax(1L, ceiling(from[, 1] * mh / nrow(data$classes))),
                    pmax(1L, ceiling(from[, 2] * mw / ncol(data$classes))))
    }
    from <- from[sample.int(nrow(from)), , drop = FALSE]
    block_id <- ((from[, 1] - 1L) %/% step) * nx + (from[, 2] - 1L) %/% step
    from <- from[!duplicated(block_id), , drop = FALSE]
    n <- nrow(from)
    depart <- clock[from]
    flight <- runif(n, .54, .98) + (1 - (from[, 2] - 1) / mw) * .25
    arrival <- depart + flight
    rank <- order(order(arrival))
    shade <- t(grDevices::col2rgb(colors[i]))[rep(1L, n), , drop = FALSE] * runif(n, .83, 1.08)
    grains[[i]] <- list(x = mx + from[, 2] - 1L, y = my + from[, 1] - 1L,
      ex = runif(n, bx + 4, bx + bw - 4),
      ey = ends[i] - max(1, ends[i] - ends[i + 1L]) * ((rank - .5) / n),
      arc = runif(n, -160, -24), size = runif(n, 1.55, 2.12),
      shade = grDevices::rgb(pmin(shade[, 1], 255), pmin(shade[, 2], 255),
                             pmin(shade[, 3], 255), maxColorValue = 255),
      depart = depart, flight = flight, arrivals = sort(arrival))
  }

  serif <- Sys.getenv("LANDCOVER_TITLE_FONT", choose_font("Playfair Display", "serif"))
  sans <- Sys.getenv("LANDCOVER_BODY_FONT", choose_font("Inter", "sans"))
  cairo <- capabilities("cairo")
  text_at <- function(s, x, y, size, bold = FALSE, color = INK, just = "left", family = sans) {
    grid::grid.text(s, x, HEIGHT - y, default.units = "native", just = just,
      gp = grid::gpar(fontfamily = family, fontsize = size * .75,
                      fontface = if (bold) "bold" else "plain", col = color))
  }
  rect_at <- function(x, y, w, h, fill, stroke = NA, radius = 0) {
    gp <- grid::gpar(fill = fill, col = stroke, lwd = .5)
    if (radius) {
      grid::grid.roundrect(x, HEIGHT - y, w, h, just = c("left", "top"),
                           r = grid::unit(radius / 96, "inches"), default.units = "native", gp = gp)
    } else {
      grid::grid.rect(x, HEIGHT - y, w, h, just = c("left", "top"), default.units = "native", gp = gp)
    }
  }
  raster_at <- function(im, x, y, w, h) {
    grid::grid.raster(im, x, HEIGHT - y, w, h, default.units = "native",
                      just = c("left", "top"), interpolate = FALSE)
  }
  title_size <- if (identical(region, "Saudi Arabia")) 144 else 156
  # Native R animation loop. FFmpeg only packages the finished frames.
  function(t, path) {
    if (cairo) grDevices::png(path, WIDTH, HEIGHT, res = 96, type = "cairo", bg = BG)
    else grDevices::png(path, WIDTH, HEIGHT, res = 96, bg = BG)
    on.exit(grDevices::dev.off(), add = TRUE)
    grid::grid.newpage()
    grid::pushViewport(grid::viewport(xscale = c(0, WIDTH), yscale = c(0, HEIGHT)))

    reveal <- smooth((t - 1.70) / .64)
    if (reveal > 0) {
      rect_at(bx, top, bw, chart_height, grDevices::adjustcolor("#E7EDE6", reveal), radius = 9)
      text_at("100%", bx + bw / 2, top - 21, 20, color = grDevices::adjustcolor(MUTED, reveal), just = "center")
      text_at("0%", bx + bw / 2, bottom + 22, 20, color = grDevices::adjustcolor(MUTED, reveal), just = "center")
    }

    if (t < START[1]) {
      p <- smooth((t - 1.05) / 1.30)
      raster_at(opening_map, ox + (mx - ox) * p, oy + (my - oy) * p,
                ow + (mw - ow) * p, oh + (mh - oh) * p)
    } else {
      restored <- smooth((t - 18.65) / 1.20)
      if (restored >= 1) {
        raster_at(as.raster(picture), mx, my, mw, mh)
      } else {
        map <- ghost
        map[t < release] <- picture[t < release]
        raster_at(as.raster(map), mx, my, mw, mh)
        if (restored > 0) {
          layer <- matrix(grDevices::adjustcolor(lut, restored)[screen + 1L], mh, mw)
          raster_at(as.raster(layer), mx, my, mw, mh)
        }
      }
    }

    complete <- logical(length(s))
    for (i in seq_along(s)) {
      done <- findInterval(t, grains[[i]]$arrivals) / length(grains[[i]]$arrivals)
      complete[i] <- done == 1
      h <- round((ends[i] - ends[i + 1L]) * done)
      if (h > 0) rect_at(bx, ends[i] - h, bw, h, colors[i])
    }
    for (g in grains) {
      elapsed <- t - g$depart
      index <- which(elapsed >= 0 & elapsed < g$flight)
      if (!length(index)) next
      p <- elapsed[index] / g$flight[index]; q <- 1 - p
      x <- g$x[index]; y <- g$y[index]; ex <- g$ex[index]; ey <- g$ey[index]; arc <- g$arc[index]
      # Cubic Bezier curves with the same control-point geometry as the Python version.
      sx <- q^3*x + 3*q^2*p*(x + .28*(ex-x) + 34) + 3*q*p^2*(ex-29) + p^3*ex
      sy <- q^3*y + 3*q^2*p*(y + .48*arc) + 3*q*p^2*(ey-32+arc) + p^3*ey
      grid::grid.rect(sx, HEIGHT-sy, g$size[index], g$size[index], default.units = "native",
                      gp = grid::gpar(fill = g$shade[index], col = NA))
    }

    text_at(region, 55, 269, title_size, TRUE, family = serif)
    if (region == "Saudi Arabia") {
      text_at("Sentinel-2 Land Cover · 2025", 61, 381, 30, TRUE, MUTED)
      text_at("المملكة العربية السعودية", 1022, 372, 43, TRUE, just = "right", family = "sans")
      text_at("الغطاء الأرضي", 1022, 416, 27, color = MUTED, just = "right", family = "sans")
    } else {
      text_at("Sentinel-2 Land Cover", 61, 381, 30, TRUE, MUTED)
      text_at(as.character(YEAR), 1022, 381, 28, TRUE, MUTED, just = "right")
    }
    text_at("Share of mapped area", 58, 1462, 30, TRUE)
    text_at("Source  Esri / Impact Observatory / Microsoft", 58, 1741, 20, color = MUTED)
    if (data$cloud >= .005) {
      text_at(sprintf("Cloud-covered pixels excluded (%.1f%%)", 100 * data$cloud),
              58, 1773, 20, color = MUTED)
    }
    active <- findInterval(t, START[seq_along(s)])
    if (active > 0 && t < 18.65) {
      y <- if (region == "Saudi Arabia") 463 else 449
      rect_at(60, y - 13, 26, 26, colors[active], "#CFD9CE", 5)
      text_at(paste(names[active], labels[active]), 102, y, 28, TRUE)
    }
    for (i in seq_along(s)) {
      column <- (i - 1L) %/% 4L; row <- (i - 1L) %% 4L
      x <- 58 + 503 * column; y <- 1508 + 58 * row
      rect_at(x, y - 12, 24, 24, colors[i], "#CFD9CE", 4)
      text_at(names[i], x + 39, y, 26)
      if (complete[i]) {
        text_at(labels[i], x + 460, y, 26, TRUE, just = "right")
        if (ends[i] - ends[i + 1L] >= 55) {
          contrast <- if (PALETTE$code[order_class[i]] %in% c(1, 2, 7)) "white" else INK
          text_at(labels[i], bx + bw / 2, mean(ends[i:(i+1L)]), 26, TRUE, contrast, "center")
        }
      }
    }
  }
}

export_video <- function(draw, output, ffmpeg) {
  frames <- tempfile("landcover-frames-")
  dir.create(frames)
  on.exit(unlink(frames, recursive = TRUE), add = TRUE)
  for (i in seq_len(FPS * SECONDS)) {
    draw((i - 1L) / FPS, file.path(frames, sprintf("frame-%04d.png", i)))
    if (i %% (FPS * 5L) == 0L) message("Rendered ", i / FPS, " seconds")
  }
  # Keep the full-resolution video and retry the bitrate if it exceeds 10 MB.
  draft <- file.path(frames, "draft.mp4")
  for (rate in c("3050k", "2600k")) {
    status <- system2(ffmpeg, c("-v", "error", "-y", "-framerate", FPS, "-i",
      shQuote(file.path(frames, "frame-%04d.png")), "-an", "-c:v", "libx264", "-preset", "fast",
      "-crf", "20", "-maxrate", rate, "-bufsize", rate, "-pix_fmt", "yuv420p",
      "-movflags", "+faststart", shQuote(draft)))
    if (status != 0L) stop("FFmpeg could not encode the frames.")
    if (file.size(draft) < 10000000) {
      if (!file.copy(draft, output, overwrite = TRUE)) stop("Could not save ", output)
      message(output, " (", sprintf("%.2f", file.size(output) / 1e6), " MB)")
      return(invisible(output))
    }
  }
  stop("The video exceeded 10 MB at both bitrate settings.")
}

main <- function(args = commandArgs(trailingOnly = TRUE)) {
  usage <- paste(
    'Usage: Rscript Landcover_Map_To_Stacked_Bar.R [REGION] [--preview-only]',
    '       [--cache-dir DIR] [--output-dir DIR] [--ffmpeg PATH]',
    'Regions: Uzbekistan (default), Saudi Arabia, Brazil, Africa', sep = "\n")
  if ("--help" %in% args || "-h" %in% args) {
    cat(usage, "\n")
    return(invisible(NULL))
  }
  if (!requireNamespace("terra", quietly = TRUE)) {
    stop('Install the terra package in R: install.packages("terra")', call. = FALSE)
  }
  config <- list(cache = "landcover-cache", output = "landcover-output",
                 ffmpeg = unname(Sys.which("ffmpeg")))
  preview <- "--preview-only" %in% args
  args <- args[args != "--preview-only"]
  region <- NULL
  switches <- c("--cache-dir" = "cache", "--output-dir" = "output", "--ffmpeg" = "ffmpeg")
  while (length(args)) {
    item <- args[1]
    if (item %in% names(switches)) {
      if (length(args) < 2L || startsWith(args[2], "--")) stop("Missing value for ", item)
      config[[switches[[item]]]] <- args[2]
      args <- args[-c(1L,2L)]
    } else {
      if (!is.null(region) || startsWith(item, "-")) stop("Unexpected argument ", item)
      region <- item
      args <- args[-1L]
    }
  }
  if (is.null(region)) region <- "Uzbekistan"
  canonical <- names(REGIONS)[match(tolower(gsub("_", " ", region)), tolower(names(REGIONS)))]
  if (is.na(canonical)) stop("Unknown region. ", usage)
  if (!preview && !nzchar(config$ffmpeg)) stop("Install FFmpeg or pass --ffmpeg PATH.")
  dir.create(config$cache, recursive = TRUE, showWarnings = FALSE)
  dir.create(config$output, recursive = TRUE, showWarnings = FALSE)
  key <- gsub(" ", "_", canonical, fixed = TRUE)
  draw <- make_animation(canonical, read_landcover(canonical, config$cache))
  if (preview) {
    for (i in seq_along(c(0, 4.6, 9.2, 22))) {
      draw(c(0, 4.6, 9.2, 22)[i], file.path(config$output, sprintf("%s_R_preview_%d.png", key, i)))
    }
  } else {
    export_video(draw, file.path(config$output, sprintf("%s_Landcover_%d_R.mp4", key, YEAR)), config$ffmpeg)
  }
}
if (sys.nframe() == 0L) main()
