"""Number controls accept typed values without spinners or incidental stepping."""
from PyQt6.QtCore import Qt, QTimer, QPoint, QPointF
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QAbstractSpinBox, QWidget

from app.ui.number_input import IntegerInput, ask_duration
from app.ui.dialogs.crc_rule import RuleDialog
from app.ui.tx_controller import SAMPLE
from app.core.dbc_model import DbcModel
from tests.test_ui21 import app, win


def enter(widget, text):
    assert widget.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons
    widget.selectAll()
    QTest.keyClicks(widget, text)
    val = widget.value()
    QTest.keyClick(widget, Qt.Key.Key_Up)
    assert widget.value() == val
    wheel = QWheelEvent(QPointF(), QPointF(), QPoint(), QPoint(0,-120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.ScrollUpdate, False)
    QApplication.sendEvent(widget, wheel)
    assert not wheel.isAccepted() and widget.value() == val
    return val


def test_direct_entry(win):
    cfg = win.fault_config
    cfg.set_target("BenchStatus","","CAN1")
    cfg._type_combo.setCurrentText("校验和干扰")
    assert enter(cfg._count_spin,"15") == 15
    assert cfg.build_request().disturbance_count == 15
    assert enter(cfg._count_spin,"-1") == -1
    QTest.keyClick(cfg._count_spin, Qt.Key.Key_Return)
    assert cfg._count_spin.text() == "无限"
    assert enter(cfg._count_spin,"1000000") == 1000000
    assert enter(win.active_table.time_box,"1520") == 1520
    msg = DbcModel(str(SAMPLE/'testTFS.dbc')).messages[0]
    for tx in (True,False):
        parent = QWidget(win)
        parent.is_tx = tx
        dialog = RuleDialog(msg,None,parent)
        assert enter(dialog.channel,"12") == 12
        assert dialog.channel.minimum() == 1 and dialog.channel.maximum() == 65535
    assert all(isinstance(x,IntegerInput) for x in win.findChildren(QAbstractSpinBox))


def test_duration_prompt(win):
    seen = []
    def submit():
        dialog = QApplication.activeModalWidget()
        entry = dialog.findChild(IntegerInput)
        seen.append((entry.value(),entry.minimum(),entry.maximum(),enter(entry,'2500')))
        dialog.accept()
    QTimer.singleShot(0,submit)
    assert ask_duration(win)==(2500,True)
    assert seen==[(1000,1,2147483647,2500)]
    QTimer.singleShot(0,lambda: QApplication.activeModalWidget().reject())
    assert ask_duration(win)==(1000,False)
