# -*- coding: utf-8 -*-
"""
Simple GUI for the data resampler.

Lets the user pick an input CSV, configure the resampling arguments and
export the result to the same folder as the input file.

Launch with `python -m data_resampler` (or `data-resampler` once installed).
"""

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .core import (
    AGGREGATION_METHODS,
    DATE_FORMATS,
    DEFAULT_AGGREGATION,
    ReadSettings,
    ResampleSettings,
    read_header,
    resample_csv,
    peek_column,
)

# Defaults come from the settings classes so the GUI and core cannot drift apart.
READ_DEFAULTS = ReadSettings()
RESAMPLE_DEFAULTS = ResampleSettings()


INTERVALS = ["1min", "5min", "10min", "15min", "30min", "1h", "1D"]
PER_COLUMN = "per column (default rules)"
AGGREGATIONS = [PER_COLUMN, *AGGREGATION_METHODS]
# Label shown in the dropdown -> convention passed to resample_csv
CONVENTIONS = {"End of interval": "end", "Start of interval": "start"}
CONVENTION_TOOLTIP = (
    "End of interval: with 15min, the row 00:15 holds the data after 00:00 up to 00:15.\n"
    "Start of interval: with 15min, the row 00:00 holds the data from 00:00 up to before 00:15."
)

# Label shown in the dropdown -> value passed to resample_csv
DELIMITERS = {"Auto-detect": None, "Comma (,)": ",", "Semicolon (;)": ";", "Tab": "\t"}


class ResamplerWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Data Resampler")
        self.resize(560, 380)

        # --- Input file ---
        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("Select a CSV file...")
        self.input_edit.editingFinished.connect(self._on_input_changed)
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_input)
        input_row = QHBoxLayout()
        input_row.addWidget(self.input_edit)
        input_row.addWidget(browse_btn)

        self.delimiter_combo = QComboBox()
        self.delimiter_combo.addItems(DELIMITERS)
        self.delimiter_combo.currentTextChanged.connect(self._on_input_changed)

        # --- Resampling arguments ---
        self.interval_combo = QComboBox()
        self.interval_combo.setEditable(True)  # allow custom values, e.g. "2h"
        self.interval_combo.addItems(INTERVALS)
        self.interval_combo.setCurrentText(RESAMPLE_DEFAULTS.interval)
        self.interval_combo.currentTextChanged.connect(self._update_output_name)

        self.convention_combo = QComboBox()
        self.convention_combo.addItems(CONVENTIONS)
        self.convention_combo.setToolTip(CONVENTION_TOOLTIP)

        self.aggregation_combo = QComboBox()
        self.aggregation_combo.addItems(AGGREGATIONS)

        self.timestamp_combo = QComboBox()
        self.timestamp_combo.setEditable(True)  # filled from the file header
        self.timestamp_combo.setCurrentText(READ_DEFAULTS.timestamp_column)

        # Labels are example timestamps; the format code is shown as a tooltip.
        self.date_format_combo = QComboBox()
        for label, fmt in DATE_FORMATS.items():
            self.date_format_combo.addItem(label)
            self.date_format_combo.setItemData(
                self.date_format_combo.count() - 1, fmt, Qt.ItemDataRole.ToolTipRole
            )
            if fmt == READ_DEFAULTS.date_format:
                self.date_format_combo.setCurrentText(label)

        # --- Output file name (saved next to the input file) ---
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("Output file name")

        form = QFormLayout()
        form.addRow("Input file:", input_row)
        form.addRow("Delimiter:", self.delimiter_combo)
        form.addRow("Interval:", self.interval_combo)
        form.addRow("Timestamp marks:", self.convention_combo)
        form.addRow("Aggregation:", self.aggregation_combo)
        form.addRow("Timestamp column:", self.timestamp_combo)
        form.addRow("Timestamps look like:", self.date_format_combo)
        form.addRow("Output file name:", self.output_edit)

        # --- Run button and log ---
        self.run_btn = QPushButton("Resample && Export")
        self.run_btn.clicked.connect(self._run)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.run_btn)
        layout.addWidget(self.log)

    # ------------------------------------------------------------------ #
    def _browse_input(self) -> None:
        start_dir = str(Path(self.input_edit.text()).parent) if self.input_edit.text() else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Select input CSV", start_dir, "CSV files (*.csv);;All files (*)"
        )
        if path:
            self.input_edit.setText(path)
            self._on_input_changed()

    def _on_input_changed(self) -> None:
        """Read the header of the chosen file to offer its column names."""
        path = Path(self.input_edit.text())
        if not path.is_file():
            return
        chosen = DELIMITERS[self.delimiter_combo.currentText()]
        try:
            columns, delimiter = read_header(path, chosen)
        except Exception as exc:  # noqa: BLE001 - show any read problem to the user
            self._log(f"Could not read header: {exc}")
            return

        if chosen is None:
            self._log(f"Detected delimiter: {delimiter!r}")

        current = self.timestamp_combo.currentText()
        self.timestamp_combo.clear()
        self.timestamp_combo.addItems(columns)
        if current in columns:
            self.timestamp_combo.setCurrentText(current)
        self._log(f"Loaded columns: {', '.join(columns)}")

        try:
            samples = peek_column(path, self.timestamp_combo.currentText(), delimiter)
            self._log(f"Timestamps start like: {', '.join(samples)}")
        except Exception as exc:  # noqa: BLE001
            self._log(f"Could not read sample timestamps: {exc}")

        self._update_output_name()

    def _update_output_name(self) -> None:
        path = Path(self.input_edit.text())
        if path.suffix:
            self.output_edit.setText(f"{path.stem}_{self.interval_combo.currentText()}.csv")

    def _collect_settings(self) -> tuple[ReadSettings, ResampleSettings]:
        """Turn the widget values into settings objects (validated on creation)."""
        aggregation = self.aggregation_combo.currentText()
        if aggregation == PER_COLUMN:
            aggregation = DEFAULT_AGGREGATION

        read = ReadSettings(
            timestamp_column=self.timestamp_combo.currentText().strip(),
            date_format=DATE_FORMATS[self.date_format_combo.currentText()],
            delimiter=DELIMITERS[self.delimiter_combo.currentText()],
        )
        settings = ResampleSettings(
            interval=self.interval_combo.currentText().strip(),
            aggregation=aggregation,
            convention=CONVENTIONS[self.convention_combo.currentText()],
        )
        return read, settings

    def _run(self) -> None:
        input_path = Path(self.input_edit.text())
        if not input_path.is_file():
            QMessageBox.warning(self, "No input file", "Please select a valid input CSV file.")
            return

        # Check the settings before touching any file.
        try:
            read, settings = self._collect_settings()
        except ValueError as exc:
            self._log(f"Invalid settings: {exc}")
            QMessageBox.warning(self, "Invalid settings", str(exc))
            return

        output_name = self.output_edit.text().strip() or f"{input_path.stem}_resampled.csv"
        output_path = input_path.parent / output_name

        if output_path.exists():
            answer = QMessageBox.question(
                self, "Overwrite?", f"{output_path.name} already exists. Overwrite it?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        self._log(f"Resampling {input_path.name} to {settings.interval}...")
        try:
            df = resample_csv(input_path, output_path, read=read, settings=settings)
        except Exception as exc:  # noqa: BLE001 - show any error to the user
            self._log(f"Error: {exc}")
            QMessageBox.critical(self, "Resampling failed", str(exc))
            return

        self._log(f"Done: {len(df)} rows written to {output_path}")

    def _log(self, message: str) -> None:
        self.log.appendPlainText(message)


def main() -> None:
    app = QApplication(sys.argv)
    window = ResamplerWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
