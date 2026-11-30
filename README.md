# Data Resampler

Resample time-series CSV files from one time interval to another
(e.g. 1-minute data to 15-minute data).

## Setup (Windows)

```
py -m venv .venv
.venv\Scripts\activate.bat
pip install -r requirements.txt
pip install -e .
```

`pip install -e .` installs the package in editable mode, so changes to the
code take effect without reinstalling.

## Run the GUI

```
data-resampler
```

or

```
python -m data_resampler
```

## Use from Python

```python
from data_resampler import (
    DEFAULT_AGGREGATION, ReadSettings, ResampleSettings, load_csv, resample, resample_csv,
)

# Defaults: "Timestamp" column, DD-MM-YY HH:MM:SS dates, auto-detected
# delimiter, 15min, mean, end-of-interval convention
df = resample_csv("input.csv", "output_15min.csv")

# Describe the file with ReadSettings and the calculation with ResampleSettings.
# Invalid values raise a ValueError as soon as the settings are created.
read = ReadSettings(timestamp_column="time", date_format="%Y-%m-%dT%H:%M")
settings = ResampleSettings(
    interval="1h",
    aggregation=DEFAULT_AGGREGATION,  # e.g. Energy is summed, Energy Meter keeps the last value
    convention="start",
)
df = resample_csv("input.csv", "output_1h.csv", read=read, settings=settings)

# Or run the two steps separately, e.g. to inspect the data in between
data, delimiter = load_csv("input.csv", read)
df = resample(data, settings)
```

## Run the tests

```
pip install pytest
pytest
```
