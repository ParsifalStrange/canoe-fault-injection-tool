"""One-line connection bar with an elastic path and compact controls."""
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (QWidget,QHBoxLayout,QLabel,QComboBox,QLineEdit,
                             QFileDialog,QPushButton,QSizePolicy)
from app.core.canoe_client import DEMO_CFG
from app.ui.layout import ICON


class ConnectionPanel(QWidget):
    project_selected=pyqtSignal(str)
    connect_clicked=pyqtSignal(str,str)
    start_clicked=pyqtSignal()
    stop_clicked=pyqtSignal()

    def __init__(self,parent=None):
        super().__init__(parent)
        self.setProperty("card",True)
        row=QHBoxLayout(self)
        row.setContentsMargins(10,7,10,7)
        row.setSpacing(7)
        self.mark=QLabel()
        self.mark.setPixmap(QIcon(ICON).pixmap(30,30))
        from app import __version__
        self.brand=QLabel(f"故障注入  {__version__}")
        self.brand.setProperty("title",True)
        self._cfg_edit=QLineEdit(str(DEMO_CFG) if DEMO_CFG.is_file() else '')
        self._cfg_edit.setPlaceholderText("选择工程 (.cfg)")
        self._cfg_edit.setAccessibleName("工程路径")
        self._cfg_edit.setMinimumWidth(66)
        self._cfg_edit.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        self._cfg_edit.setToolTip(self.cfg_path())
        self._cfg_edit.textChanged.connect(self._cfg_edit.setToolTip)
        self._cfg_edit.editingFinished.connect(self._on_edited)
        self._browse_btn=QPushButton("浏览")
        self._browse_btn.setToolTip("选择 CANoe 工程 (.cfg)")
        self._browse_btn.clicked.connect(self._on_browse)
        self._mode_combo=QComboBox()
        self._mode_combo.addItem("离线模拟","fake")
        self._mode_combo.addItem("真实 CANoe","real")
        self._mode_combo.setCurrentIndex(1)
        self._mode_combo.setToolTip("连接模式。离线模拟无需启动 CANoe。")
        self._mode_combo.setAccessibleName("连接模式")
        self._connect_btn=QPushButton("连接")
        self._connect_btn.setProperty("primary",True)
        self._connect_btn.clicked.connect(self._on_connect)
        self._start_btn=QPushButton("启动测量")
        self._start_btn.clicked.connect(self.start_clicked.emit)
        self._stop_btn=QPushButton("停止测量")
        self._stop_btn.clicked.connect(self.stop_clicked.emit)
        self._status=QLabel()
        self.set_status("● 未连接","gray")
        for widget in (self.mark,self.brand,self._cfg_edit,self._browse_btn,self._mode_combo,
                       self._connect_btn,self._start_btn,self._stop_btn,self._status):
            row.addWidget(widget,1 if widget is self._cfg_edit else 0)
        self._cfg_edit.setCursorPosition(len(self.cfg_path()))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.brand.setVisible(self.width()>=955)
        self.mark.setVisible(self.width()>=720)
        self.layout().setSpacing(4 if self.width()<700 else 7)

    def _on_edited(self):
        if self._cfg_edit.isModified():
            self._cfg_edit.setModified(False)
            self.project_selected.emit(self.cfg_path())

    def _on_browse(self):
        path,_=QFileDialog.getOpenFileName(self,"选择 CANoe 工程","","CANoe 工程 (*.cfg);;所有文件 (*)")
        if path:
            self._cfg_edit.setText(path)
            self.project_selected.emit(path)

    def _on_connect(self):
        self.connect_clicked.emit(self.cfg_path(),self._mode_combo.currentData())

    def cfg_path(self):
        return self._cfg_edit.text().strip()

    def set_status(self,text,color):
        color={"green":"#007459","red":"#b9383c","gray":"#576e87"}.get(color,color)
        self._status.setStyleSheet(f"color:{color};font-size:12px;font-weight:600;")
        self._status.setText(text)
