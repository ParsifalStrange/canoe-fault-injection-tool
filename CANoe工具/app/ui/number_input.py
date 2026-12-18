"""Direct entry for integer fields, including the case import prompt."""
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QSpinBox, QVBoxLayout


class IntegerInput(QSpinBox):
    """Keep Qt integer validation, units and special values without step controls."""

    def __init__(self, minimum, maximum, parent=None):
        super().__init__(parent)
        self.setRange(minimum, maximum)
        self.setButtonSymbols(self.ButtonSymbols.NoButtons)

    def stepEnabled(self):
        return self.StepEnabledFlag.StepNone

    def wheelEvent(self, event):
        # Let the surrounding scroll area scroll without changing the value.
        event.ignore()


def ask_duration(parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle("补充缺失的时间")
    layout = QVBoxLayout(dialog)
    label = QLabel("中间步骤缺少时长时使用多少毫秒？\n末步留空会保持到结束。")
    entry = IntegerInput(1, 2147483647, dialog)
    entry.setValue(1000)
    entry.setAccessibleName("补充时长（毫秒）")
    label.setBuddy(entry)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    for widget in (label, entry, buttons):
        layout.addWidget(widget)
    entry.selectAll()
    entry.setFocus()
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    result = entry.value(), accepted
    dialog.deleteLater()
    return result
