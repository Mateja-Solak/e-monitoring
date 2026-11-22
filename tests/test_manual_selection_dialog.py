from __future__ import annotations

import os
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from ui.manual_selection_dialog import ManualSelectionDialog


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


def test_vendor_dropdown_lists_catalog_vendors(app):
    dialog = ManualSelectionDialog()
    vendors = [dialog.vendor_combo.itemText(i) for i in range(dialog.vendor_combo.count())]
    assert "Cisco" in vendors


def test_model_dropdown_cascades_off_vendor(app):
    dialog = ManualSelectionDialog()
    dialog.vendor_combo.setCurrentText("Cisco")
    models = [dialog.model_combo.itemText(i) for i in range(dialog.model_combo.count())]
    assert "CSR1000V" in models


def test_accept_loads_matching_yang_model(app):
    dialog = ManualSelectionDialog()
    dialog.vendor_combo.setCurrentText("Cisco")
    dialog.model_combo.setCurrentText("CSR1000V")

    dialog._on_accept()

    assert dialog.selected_vendor == "Cisco"
    assert dialog.selected_model == "CSR1000V"
    assert dialog.yang_model is not None
    assert dialog.yang_model.startswith("module ietf-interfaces")


def test_accept_with_no_catalog_entry_shows_error(app):
    dialog = ManualSelectionDialog()
    dialog.vendor_combo.addItem("Juniper")
    dialog.vendor_combo.setCurrentText("Juniper")
    dialog.model_combo.addItem("vMX")
    dialog.model_combo.setCurrentText("vMX")

    with patch("ui.manual_selection_dialog.QMessageBox.warning") as warning:
        dialog._on_accept()
        warning.assert_called_once()

    assert dialog.selected_vendor is None


def test_reason_label_shown_when_provided(app):
    reason = "Nije moguće utvrditi: model -- potreban ručni izbor"
    dialog = ManualSelectionDialog(reason=reason)

    labels = [child.text() for child in dialog.findChildren(QLabel)]
    assert reason in labels
