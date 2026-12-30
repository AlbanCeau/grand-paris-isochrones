"""Heights at a station from IGN's LiDAR HD (ticket #58): platforms, the climb between each entrance and each
platform, bridges, underpasses and stairs, and a 3D view. The station pages of the local server do the same on a click.

    uv run python scripts/lidar_heights.py fontenay-le-fleury

The station is a slug of data/processed/station_access.json. Writes data/cache/lidar/stations/<slug>.json and .html
(opens in a browser without a server). Code: src/idf_transit/lidar_station.py, method: results/lidar/README.md.
"""
from idf_transit.lidar_station import main

if __name__ == "__main__":
    main()
