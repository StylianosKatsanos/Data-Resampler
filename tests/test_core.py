import numpy as np
import pandas as pd
import pytest

from data_resampler import (
    DATE_FORMATS,
    DEFAULT_AGGREGATION,
    ReadSettings,
    ResampleSettings,
    load_csv,
    read_header,
    resample,
    resample_csv,
)


def make_frame() -> pd.DataFrame:
    """Two hours of 1-minute data, starting at 00:01."""
    idx = pd.date_range("2026-10-01 00:01", periods=120, freq="1min")
    return pd.DataFrame({
        "Timestamp": idx,
        "Active Power": np.arange(1.0, 121.0),
        "Energy": 1.0,
        "Energy Meter": np.arange(1.0, 121.0),
        "Other": 2.0,
    })


@pytest.fixture
def sample_df():
    """In-memory DataFrame with a DatetimeIndex, for testing resample()."""
    return make_frame().set_index("Timestamp")


@pytest.fixture
def sample_csv(tmp_path):
    """The same data as a CSV in the default timestamp format."""
    df = make_frame()
    df["Timestamp"] = df["Timestamp"].dt.strftime("%d-%m-%y %H:%M:%S")
    path = tmp_path / "sample.csv"
    df.to_csv(path, index=False)
    return path


# --------------------------------------------------------------------------- #
# Settings validation
# --------------------------------------------------------------------------- #
def test_settings_defaults():
    assert ReadSettings().timestamp_column == "Timestamp"
    assert ReadSettings().date_format == "%d-%m-%y %H:%M:%S"
    assert ResampleSettings().interval == "15min"
    assert ResampleSettings().convention == "end"


@pytest.mark.parametrize("kwargs, message", [
    ({"interval": "15 minutes"}, "Invalid interval"),
    ({"interval": ""}, "Invalid interval"),
    ({"convention": "middle"}, "Unknown convention"),
    ({"aggregation": "average"}, "Unknown aggregation"),
    ({"aggregation": {"Energy": "total"}}, "Unknown aggregation"),
    ({"aggregation": {"Energy": "sum"}, "fallback_aggregation": "avg"}, "Unknown aggregation"),
])
def test_invalid_resample_settings(kwargs, message):
    with pytest.raises(ValueError, match=message):
        ResampleSettings(**kwargs)


@pytest.mark.parametrize("kwargs, message", [
    ({"timestamp_column": ""}, "must not be empty"),
    ({"delimiter": ";;"}, "single character"),
])
def test_invalid_read_settings(kwargs, message):
    with pytest.raises(ValueError, match=message):
        ReadSettings(**kwargs)


def test_settings_cannot_be_changed():
    settings = ResampleSettings(aggregation={"Energy": "sum"})
    with pytest.raises(AttributeError):
        settings.interval = "1h"
    with pytest.raises(TypeError):
        settings.aggregation["Energy"] = "mean"


def test_aggregation_mapping_is_copied():
    rules = {"Energy": "sum"}
    settings = ResampleSettings(aggregation=rules)
    rules["Energy"] = "mean"  # changing the original afterwards...
    assert settings.aggregation["Energy"] == "sum"  # ...does not affect the settings


# --------------------------------------------------------------------------- #
# resample() on in-memory data
# --------------------------------------------------------------------------- #
def test_single_method_applies_to_all_columns(sample_df):
    out = resample(sample_df, ResampleSettings(interval="30min", aggregation="mean"))
    assert len(out) == 4
    assert out["Active Power"].iloc[0] == pytest.approx(15.5)  # mean of 1..30
    assert out["Energy"].iloc[0] == 1.0


def test_per_column_mapping(sample_df):
    out = resample(sample_df, ResampleSettings(interval="30min", aggregation=DEFAULT_AGGREGATION))
    first = out.iloc[0]
    assert first["Energy"] == 30.0          # sum
    assert first["Energy Meter"] == 30.0    # last
    assert first["Active Power"] == pytest.approx(15.5)  # mean
    assert first["Other"] == 2.0            # not in mapping -> fallback mean


def test_end_convention_is_default(sample_df):
    out = resample(sample_df, ResampleSettings(interval="30min"))
    # Rows 00:01..00:30 are labelled 00:30
    assert out.index[0] == pd.Timestamp("2026-10-01 00:30")
    assert out["Active Power"].iloc[0] == pytest.approx(15.5)  # mean of 1..30


def test_start_convention(sample_df):
    out = resample(sample_df, ResampleSettings(interval="30min", convention="start"))
    # Rows 00:01..00:29 are labelled 00:00, 00:30 starts the next interval
    assert out.index[0] == pd.Timestamp("2026-10-01 00:00")
    assert out["Active Power"].iloc[0] == pytest.approx(15.0)  # mean of 1..29
    assert out.index[1] == pd.Timestamp("2026-10-01 00:30")


def test_resample_needs_datetime_index(sample_df):
    with pytest.raises(TypeError, match="DatetimeIndex"):
        resample(sample_df.reset_index())


# --------------------------------------------------------------------------- #
# Reading files
# --------------------------------------------------------------------------- #
def test_load_csv_parses_and_indexes(sample_csv):
    df, delimiter = load_csv(sample_csv)
    assert delimiter == ","
    assert isinstance(df.index, pd.DatetimeIndex)
    assert df.index[0] == pd.Timestamp("2026-10-01 00:01")


def test_missing_timestamp_column(sample_csv):
    with pytest.raises(ValueError, match="not found"):
        load_csv(sample_csv, ReadSettings(timestamp_column="Time"))


def test_bad_date_format(sample_csv):
    with pytest.raises(ValueError, match="could not be parsed"):
        load_csv(sample_csv, ReadSettings(date_format="%Y/%m/%d"))


def test_missing_input_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_csv(tmp_path / "nope.csv")


@pytest.mark.parametrize("sep", [";", "\t"])
def test_detects_other_delimiters(sample_csv, tmp_path, sep):
    path = tmp_path / "other.csv"
    pd.read_csv(sample_csv).to_csv(path, sep=sep, index=False)
    df, delimiter = load_csv(path)
    assert delimiter == sep
    assert "Active Power" in df.columns


def test_explicit_delimiter(sample_csv, tmp_path):
    path = tmp_path / "semi.csv"
    pd.read_csv(sample_csv).to_csv(path, sep=";", index=False)
    df, _ = load_csv(path, ReadSettings(delimiter=";"))
    assert len(df) == 120


def test_trailing_delimiter_on_data_rows(tmp_path):
    # Without index_col=False pandas would shift every column by one.
    path = tmp_path / "trailing.csv"
    path.write_text(
        "Timestamp,Active Power\n"
        "01-10-26 00:01:00,1.0,\n"
        "01-10-26 00:02:00,3.0,\n"
    )
    df, _ = load_csv(path)
    assert list(df.columns) == ["Active Power"]
    assert df["Active Power"].tolist() == [1.0, 3.0]


def test_trailing_delimiter_on_header_too(tmp_path):
    path = tmp_path / "trailing.csv"
    path.write_text(
        "Timestamp,Active Power,\n"
        "01-10-26 00:01:00,1.0,\n"
        "01-10-26 00:02:00,3.0,\n"
    )
    df, _ = load_csv(path)
    assert list(df.columns) == ["Active Power"]  # no empty "Unnamed" column
    assert read_header(path) == (["Timestamp", "Active Power"], ",")


@pytest.mark.parametrize("label", list(DATE_FORMATS))
def test_every_date_format_preset_parses(tmp_path, label):
    fmt = DATE_FORMATS[label]
    idx = pd.date_range("2026-10-13 00:01", periods=30, freq="1min")  # day 13: no day/month ambiguity
    path = tmp_path / "dates.csv"
    pd.DataFrame({"Timestamp": idx.strftime(fmt), "Active Power": 1.0}).to_csv(path, index=False)

    df, _ = load_csv(path, ReadSettings(date_format=fmt))

    assert df.index[0] == pd.Timestamp("2026-10-13 00:01")


# --------------------------------------------------------------------------- #
# resample_csv(): the whole pipeline
# --------------------------------------------------------------------------- #
def test_resample_csv_writes_output_file(sample_csv, tmp_path):
    output = tmp_path / "out.csv"
    resample_csv(sample_csv, output, settings=ResampleSettings(interval="1h"))
    assert len(pd.read_csv(output)) == 2


def test_resample_csv_keeps_delimiter(sample_csv, tmp_path):
    path = tmp_path / "semi.csv"
    pd.read_csv(sample_csv).to_csv(path, sep=";", index=False)
    output = tmp_path / "out.csv"
    resample_csv(path, output)
    assert ";" in output.read_text().splitlines()[0]


def test_resample_csv_settings_are_keyword_only(sample_csv):
    with pytest.raises(TypeError):
        resample_csv(sample_csv, None, ReadSettings())
