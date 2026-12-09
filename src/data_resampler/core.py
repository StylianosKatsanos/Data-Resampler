# -*- coding: utf-8 -*-
"""
Core resampling logic. Has no GUI dependencies so it can be used from
scripts, notebooks and tests.

The work is split into two steps, each configured by its own settings class:

    load_csv(path, ReadSettings)        -> DataFrame indexed by timestamp
    resample(df, ResampleSettings)      -> resampled DataFrame

resample_csv() runs both and optionally writes the result.

@author: stkats
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

import pandas as pd
from pandas.tseries.frequencies import to_offset

# Per-column aggregation rules for the known columns.
# Pass this as `aggregation` in ResampleSettings to use it.
DEFAULT_AGGREGATION: dict[str, str] = {
    "POA Irradiance": "mean",
    "Active Power": "mean",
    "Energy": "sum",
    "Setpoint": "mean",
    "Energy Meter": "last",
}

# Aggregation methods that may be used, alone or in a per-column mapping.
AGGREGATION_METHODS: tuple[str, ...] = (
    "mean", "sum", "min", "max", "median", "first", "last",
)

# Ready-made timestamp formats: example of what the timestamp looks like
# -> pandas/strftime format code. The first entry is the default.
DATE_FORMATS: dict[str, str] = {
    "DD-MM-YY HH:MM:SS": "%d-%m-%y %H:%M:%S",
    "DD-MM-YY HH:MM": "%d-%m-%y %H:%M",
    "DD-MM-YYYY HH:MM:SS": "%d-%m-%Y %H:%M:%S",
    "DD-MM-YYYY HH:MM": "%d-%m-%Y %H:%M",
    "DD/MM/YYYY HH:MM:SS": "%d/%m/%Y %H:%M:%S",
    "DD/MM/YYYY HH:MM": "%d/%m/%Y %H:%M",
    "DD.MM.YYYY HH:MM:SS": "%d.%m.%Y %H:%M:%S",
    "DD.MM.YYYY HH:MM": "%d.%m.%Y %H:%M",
    "YYYY-MM-DD HH:MM:SS (ISO)": "%Y-%m-%d %H:%M:%S",
    "YYYY-MM-DD HH:MM (ISO)": "%Y-%m-%d %H:%M",
    "MM/DD/YYYY HH:MM:SS (US)": "%m/%d/%Y %H:%M:%S",
    "MM/DD/YYYY HH:MM (US)": "%m/%d/%Y %H:%M",
}
DEFAULT_DATE_FORMAT = next(iter(DATE_FORMATS.values()))

# Timestamp convention of the resampled data -> pandas `label`/`closed` side.
#   "end":   00:15 holds the data after 00:00 up to and including 00:15
#   "start": 00:00 holds the data from 00:00 up to but excluding 00:15
TIMESTAMP_CONVENTIONS: dict[str, str] = {
    "end": "right",
    "start": "left",
}

# Delimiters tried when auto-detecting.
CANDIDATE_DELIMITERS = (",", ";", "\t", "|")


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ReadSettings:
    """
    What the input file looks like.

    timestamp_column:
        Name of the timestamp column.

    date_format:
        Expected timestamp format, e.g. one of the values in DATE_FORMATS.
        Set to None to let pandas guess it. Not recommended for
        day-first dates: pandas may silently swap day and month.

    delimiter:
        Column separator, e.g. "," or ";".
        If None, it is detected from the header line.
    """

    timestamp_column: str = "Timestamp"
    date_format: str | None = DEFAULT_DATE_FORMAT
    delimiter: str | None = None

    def __post_init__(self) -> None:
        if not self.timestamp_column:
            raise ValueError("The timestamp column name must not be empty.")
        if self.delimiter is not None and len(self.delimiter) != 1:
            raise ValueError(
                f"The delimiter must be a single character, got {self.delimiter!r}."
            )


@dataclass(frozen=True)
class ResampleSettings:
    """
    What calculation to do.

    interval:
        Pandas resampling interval, e.g. "15min", "30min", "1h".

    aggregation:
        Either one method applied to every numeric column (see
        AGGREGATION_METHODS), or a mapping of column name to method,
        e.g. DEFAULT_AGGREGATION.

    fallback_aggregation:
        Only used when `aggregation` is a mapping: the method for numeric
        columns that are not listed in it.

    convention:
        "end": each timestamp marks the end of its interval, e.g. with
        "15min" the row 00:15 covers the data after 00:00 up to 00:15.
        "start": each timestamp marks the start of its interval, e.g.
        the row 00:00 covers the data from 00:00 up to before 00:15.
    """

    interval: str = "15min"
    aggregation: str | Mapping[str, str] = "mean"
    fallback_aggregation: str = "mean"
    convention: str = "end"

    def __post_init__(self) -> None:
        try:
            to_offset(self.interval)
        except (ValueError, TypeError):
            raise ValueError(
                f"Invalid interval '{self.interval}'. "
                "Use pandas notation, e.g. '15min', '1h' or '1D'."
            ) from None

        if self.convention not in TIMESTAMP_CONVENTIONS:
            raise ValueError(
                f"Unknown convention '{self.convention}'. "
                f"Choose one of: {list(TIMESTAMP_CONVENTIONS)}"
            )

        if isinstance(self.aggregation, Mapping):
            # Store a read-only copy so the settings cannot change afterwards.
            object.__setattr__(
                self, "aggregation", MappingProxyType(dict(self.aggregation))
            )
            methods = [*self.aggregation.values(), self.fallback_aggregation]
        else:
            methods = [self.aggregation]

        for method in methods:
            if method not in AGGREGATION_METHODS:
                raise ValueError(
                    f"Unknown aggregation method '{method}'. "
                    f"Choose one of: {list(AGGREGATION_METHODS)}"
                )

    @property
    def side(self) -> str:
        """The pandas `label`/`closed` value for the chosen convention."""
        return TIMESTAMP_CONVENTIONS[self.convention]


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #
def detect_delimiter(input_file: str | Path) -> str:
    """
    Guess the delimiter of a CSV file from its header line: the candidate
    that appears most often wins. Falls back to a comma.
    """
    with open(input_file, encoding="utf-8-sig", errors="replace") as f:
        header = f.readline()

    counts = {d: header.count(d) for d in CANDIDATE_DELIMITERS}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


def read_header(
    input_file: str | Path, delimiter: str | None = None
) -> tuple[list[str], str]:
    """
    Return the column names of a CSV file and the delimiter used to read
    them (detected if `delimiter` is None). Empty "Unnamed: N" columns
    caused by trailing delimiters are left out.
    """
    if delimiter is None:
        delimiter = detect_delimiter(input_file)
    columns = pd.read_csv(input_file, sep=delimiter, nrows=0).columns
    return [c for c in columns if not str(c).startswith("Unnamed:")], delimiter

def peek_column(input_file, column, delimiter, n=3) -> list[str]:
    """Return the first n raw values of a column, as text (no parsing)."""
    df = pd.read_csv(input_file, sep=delimiter, usecols=[column],
                     nrows=n, dtype=str, index_col=False)
    return df[column].tolist()

def load_csv(
    input_file: str | Path, read: ReadSettings = ReadSettings()
) -> tuple[pd.DataFrame, str]:
    """
    Load a time-series CSV into a DataFrame indexed by its parsed,
    sorted timestamps.

    Returns the DataFrame and the delimiter that was used, so the output
    can be written in the same style.
    """
    input_file = Path(input_file)

    if not input_file.exists():
        raise FileNotFoundError(f"Input file not found: {input_file}")

    delimiter = read.delimiter or detect_delimiter(input_file)

    # index_col=False: rows ending with a trailing delimiter must not turn
    # the first column into the index (which shifts all columns by one).
    df = pd.read_csv(input_file, sep=delimiter, index_col=False)

    # A trailing delimiter on the header line creates an empty
    # "Unnamed: N" column; drop such columns.
    empty_unnamed = [
        column for column in df.columns
        if str(column).startswith("Unnamed:") and df[column].isna().all()
    ]
    df = df.drop(columns=empty_unnamed)

    column = read.timestamp_column
    if column not in df.columns:
        raise ValueError(
            f"Timestamp column '{column}' not found.\n"
            f"Available columns: {list(df.columns)}"
        )

    df[column] = pd.to_datetime(df[column], format=read.date_format, errors="coerce")

    invalid_timestamps = df[column].isna().sum()
    if invalid_timestamps:
        raise ValueError(f"{invalid_timestamps} timestamps could not be parsed.")

    return df.set_index(column).sort_index(), delimiter


# --------------------------------------------------------------------------- #
# Resampling
# --------------------------------------------------------------------------- #
def resample(
    df: pd.DataFrame, settings: ResampleSettings = ResampleSettings()
) -> pd.DataFrame:
    """
    Resample the numeric columns of a DataFrame that has a DatetimeIndex.
    Non-numeric columns are left out.
    """
    if not isinstance(df.index, pd.DatetimeIndex):
        raise TypeError("The DataFrame must have a DatetimeIndex.")

    numeric_columns = df.select_dtypes(include="number").columns

    if isinstance(settings.aggregation, Mapping):
        agg = {
            column: settings.aggregation.get(column, settings.fallback_aggregation)
            for column in numeric_columns
        }
    else:
        agg = settings.aggregation

    return (
        df[numeric_columns]
        .resample(settings.interval, label=settings.side, closed=settings.side)
        .agg(agg)
    )


def resample_csv(
    input_file: str | Path,
    output_file: str | Path | None = None,
    *,
    read: ReadSettings = ReadSettings(),
    settings: ResampleSettings = ResampleSettings(),
) -> pd.DataFrame:
    """
    Load a time-series CSV, resample it and optionally save the result.

    The output file, if given, is written with the same delimiter as the
    input. Returns the resampled DataFrame.
    """
    df, delimiter = load_csv(input_file, read)
    resampled = resample(df, settings)

    if output_file is not None:
        resampled.to_csv(Path(output_file), sep=delimiter)

    return resampled
