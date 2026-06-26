# process-arpae-retriever

PyGeoAPI process and AWS Lambda container to retrieve realtime data from ARPAE OpenData services.

## Overview

This package retrieves realtime meteorological and hydrological observations from the
public ARPAE Emilia-Romagna OpenData endpoints, parses the BUFR-coded variables into a
GeoDataFrame, filters by spatio-temporal range and station, and returns a GeoJSON
`FeatureCollection` (optionally uploading per-variable station GeoJSON files to S3).

It runs in two modes:

- **local**: the retriever logic runs in-process (PyGeoAPI processor or CLI).
- **lambda**: the processor invokes an external AWS Lambda function.

## Supported variables

| Code     | Variable                    | Unit     |
| -------- | --------------------------- | -------- |
| `B13011` | total_precipitation         | mm       |
| `B13215` | river_level                 | m        |
| `B13226` | river_discharge             | m**3/s   |
| `B22037` | tidal_national_ref          | m        |
| `B22070` | wave_height_significative   | m        |
| `B22073` | wave_height_max             | m        |
| `B22001` | wave_direction              | degree   |
| `B11001` | wind_direction              | degree   |
| `B11002` | wind_speed                  | m/s      |

## Installation

```bash
pip install .
# with PyGeoAPI processor support
pip install ".[pygeoapi]"
```

## CLI usage

```bash
arpae-retriever \
  --variable_codes "[\"B13011\", \"B22037\"]" \
  --time_range 2025-03-18T09:00:00 2025-03-18T14:00:00 \
  --lat_range 43.8 44.2 \
  --long_range 12.4 12.9 \
  --out_format geojson \
  --debug
```

## Environment variables

See [.env.example](.env.example). Key variables:

- `ARPAE_PROCESSOR_MODE`: `local` (default) or `lambda`
- `ARPAE_RETRIEVER_LAMBDA_FUNCTION_NAME`: required when mode is `lambda`
- `AWS_REGION`: default `us-east-1`
- `INT_API_TOKEN`: token required by the PyGeoAPI processor

## Docker / AWS Lambda

The image is built on the `docker-gdal` base and packaged with `awslambdaric`.
The GitHub Actions workflow builds the image, pushes it to ECR, and creates/updates
the `arpae-retriever` Lambda function.

```bash
docker build -t process-arpae-retriever .
```
