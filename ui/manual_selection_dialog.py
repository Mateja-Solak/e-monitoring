from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
)

from drivers.yang_models import YangModelNotFoundError, get_model, list_models, list_vendors


class ManualSelectionDialog(QDialog):
    """Manual vendor/model picker (FE03), shown when automatic detection (BE06) can't
    identify a device on its own.

    The model dropdown cascades off the chosen vendor. Confirming eagerly loads the
    matching YANG model (BE07) so a bad/incomplete catalog entry is caught here, before
    the choice is saved onto the device.
    """

    def __init__(self, parent=None, reason: Optional[str] = None):
        super().__init__(parent)
        self.setWindowTitle("Ručni izbor proizvođača i modela")

        self._selected_vendor: Optional[str] = None
        self._selected_model: Optional[str] = None
        self._yang_model: Optional[str] = None

        self.vendor_combo = QComboBox()
        self.vendor_combo.addItems(list_vendors())
        self.vendor_combo.currentTextChanged.connect(self._on_vendor_changed)

        self.model_combo = QComboBox()

        form = QFormLayout()
        form.addRow("Proizvođač:", self.vendor_combo)
        form.addRow("Model:", self.model_combo)

        layout = QVBoxLayout(self)
        if reason:
            info = QLabel(reason)
            info.setWordWrap(True)
            layout.addWidget(info)
        layout.addLayout(form)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self._on_accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

        self._on_vendor_changed(self.vendor_combo.currentText())

    def _on_vendor_changed(self, vendor: str) -> None:
        self.model_combo.clear()
        if vendor:
            self.model_combo.addItems(list_models(vendor))

    def _on_accept(self) -> None:
        vendor = self.vendor_combo.currentText()
        model = self.model_combo.currentText()
        if not vendor or not model:
            QMessageBox.warning(self, "Nevažeći izbor", "Odaberite proizvođača i model.")
            return

        try:
            self._yang_model = get_model(vendor, model)
        except YangModelNotFoundError as exc:
            QMessageBox.warning(self, "YANG model nije pronađen", str(exc))
            return

        self._selected_vendor = vendor
        self._selected_model = model
        self.accept()

    @property
    def selected_vendor(self) -> Optional[str]:
        return self._selected_vendor

    @property
    def selected_model(self) -> Optional[str]:
        return self._selected_model

    @property
    def yang_model(self) -> Optional[str]:
        return self._yang_model
