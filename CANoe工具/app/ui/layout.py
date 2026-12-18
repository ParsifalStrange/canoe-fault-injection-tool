"""Common visual elements and keyboard/mouse-accessible pane sizing."""
from pathlib import Path

from PyQt6.QtCore import Qt, QRectF, QSize
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QLabel, QSplitter, QSplitterHandle, QSizePolicy

ICON = str(Path(__file__).with_name("assets") / "pulse.ico")
H = Qt.Orientation.Horizontal
V = Qt.Orientation.Vertical

THEME = """
QMainWindow, QWidget#workspace {background:#e9eff6;}
QWidget {font-family:"Microsoft YaHei UI"; font-size:13px; color:#23364d;}
QMenuBar {background:white; padding:1px 6px; border-bottom:1px solid #dce3ed;}
QMenuBar::item {padding:3px 10px;}
QMenuBar::item:selected, QMenu::item:selected {background:#e1edff; color:#145ab3;}
QMenu {background:white; border:1px solid #cbd7e6;}
QMenu::item {padding:6px 22px;}
QWidget[card="true"] {background:white; border:1px solid #d1dce9; border-radius:7px;}
QLabel[title="true"] {color:#132e52; font-size:14px; font-weight:600;}
QLabel[muted="true"] {color:#617790; font-size:12px;}
QLineEdit, QComboBox, QSpinBox {
 background:#f8fafc; border:1px solid #ccd8e6; border-radius:5px;
 padding:3px 7px; min-height:20px; selection-background-color:#2463b9;}
QComboBox {padding-right:5px;}
QComboBox::drop-down {width:19px; border:none;}
QComboBox::down-arrow {image:url("CHEVRON");width:12px;height:9px;}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {border-color:#3577cd; background:#fff;}
QLineEdit:disabled, QComboBox:disabled {background:#f0f4f8;color:#8496ab;}
QComboBox QAbstractItemView {background:white; selection-background-color:#dcecff; selection-color:#143f78;}
QPushButton {
 border:1px solid #c9d6e5; border-radius:5px; background:#fff;
 padding:3px 10px; min-height:20px; color:#23446e;}
QPushButton:hover {background:#e9f3ff; border-color:#71a4db; color:#104986;}
QPushButton:pressed {background:#d4e7fe;}
QPushButton:focus {border-color:#2873c4;}
QPushButton[primary="true"]:enabled {background:#155ec1; color:white; border-color:#155ec1; font-weight:600;}
QPushButton[primary="true"]:hover:enabled {background:#164d9d;}
QPushButton[primary="true"]:pressed:enabled {background:#103e81;}
QPushButton[plain="true"] {padding:2px 6px; background:#f3f7fd; border-color:#e0e8f3; color:#155195;}
QPushButton[plain="true"]:hover {background:#deecff;}
QPushButton:disabled {background:#f3f6f9; border-color:#e2e9f0; color:#8292a8;}
QCheckBox {spacing:5px;}
QTreeWidget, QTableWidget, QTextEdit {
 background:#fff; border:0; alternate-background-color:#f5f8fc;
 selection-background-color:#d9ebff; selection-color:#113e78;}
QTreeWidget::item {padding:3px 4px; min-height:20px;}
QTreeWidget::item:hover, QTableWidget::item:hover {background:#edf5ff; color:#164480;}
QTreeWidget::item:selected, QTableWidget::item:selected {background:#d9ebff;color:#12427c;}
QTableWidget::item {padding:0 3px; border-bottom:1px solid #edf1f6;}
QTableWidget QPushButton {padding:1px 4px; min-height:18px; font-size:12px;}
QHeaderView::section {
 background:#eff4fa; color:#485e7a; border:0; border-right:1px solid #dae5f1;
 padding:4px 2px; font-size:12px; font-weight:600;}
QScrollArea, QWidget#fields, QScrollArea > QWidget > QWidget {background:white; border:none;}
QTabWidget::pane {border:1px solid #d1dce9; border-radius:5px; background:#fff;}
QTabBar::tab {padding:4px 14px; background:#e9eff6; color:#536780; border-bottom:2px solid transparent;}
QTabBar::tab:selected {color:#175ba9; border-bottom:2px solid #2167be; font-weight:600; background:white;}
QTextEdit {padding:2px 6px; color:#334a65; font-size:12px;}
QScrollBar:vertical {background:#f1f5fa; width:12px; margin:0;}
QScrollBar:horizontal {background:#f1f5fa; height:12px; margin:0;}
QScrollBar::handle {background:#b1c3d9; border:2px solid #f1f5fa; border-radius:5px; min-height:18px; min-width:18px;}
QScrollBar::handle:hover {background:#6a8db6;}
QScrollBar::add-line, QScrollBar::sub-line {height:0; width:0;}
QScrollBar::add-page, QScrollBar::sub-page {background:transparent;}
QToolTip {background:#142c48; color:white; padding:4px; border:none;}
""".replace("CHEVRON",Path(ICON).with_name("chevron.svg").as_posix())


class ShortLabel(QLabel):
    """Show the full string on hover without forcing the adjacent layout wider."""
    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setText(text)

    def setText(self, text):
        self.full = text
        self.setToolTip(text)
        self._fit()

    def _fit(self):
        text=self.full
        if " / " in text and self.fontMetrics().horizontalAdvance(text)>self.width()-3:
            text=text.rsplit(" / ",1)[1]
        super().setText(self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, max(0,self.width()-3)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class Grip(QSplitterHandle):
    def __init__(self, orientation, parent):
        super().__init__(orientation,parent)
        self.setCursor(Qt.CursorShape.SplitHCursor if orientation==H else Qt.CursorShape.SplitVCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("调整左右宽度" if orientation==H else "调整上下高度")
        self.setToolTip("拖动调整大小，双击还原比例。也可用方向键微调。")
        self.pressed=False

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self,event):
        super().leaveEvent(event)
        self.update()

    def mousePressEvent(self, event):
        self.pressed=True
        super().mousePressEvent(event)
        self.update()

    def mouseReleaseEvent(self, event):
        self.pressed=False
        super().mouseReleaseEvent(event)
        self.update()

    def mouseDoubleClickEvent(self, event):
        self.splitter().reset_ratio()
        event.accept()

    def keyPressEvent(self, event):
        moves = ({Qt.Key.Key_Left:-1, Qt.Key.Key_Right:1} if self.orientation()==H else
                 {Qt.Key.Key_Up:-1, Qt.Key.Key_Down:1})
        if event.key() in moves:
            current = self.x() if self.orientation()==H else self.y()
            self.moveSplitter(current + moves[event.key()]*8)
            event.accept()
        else:
            super().keyPressEvent(event)

    def paintEvent(self,event):
        painter=QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        hover=self.underMouse() or self.pressed or self.hasFocus()
        if hover:
            painter.fillRect(self.rect(),QColor("#d6e6fa"))
        vertical=self.orientation()==H
        size=min(62,max(16,(self.height() if vertical else self.width())-14))
        painter.translate(self.width()/2,self.height()/2)
        if vertical:
            painter.rotate(90)
        painter.setBrush(QColor("#236bc3" if hover else "#859fbe"))
        painter.drawRoundedRect(QRectF(-size/2,-2.5,size,5),2.5,2.5)
        painter.setBrush(QColor("#ffffff"))
        for x in (-6,0,6):
            painter.drawEllipse(QRectF(x-1,-1,2,2))


class PaneSplitter(QSplitter):
    def __init__(self,orientation,name,ratio):
        super().__init__(orientation)
        self.setObjectName(name)
        self.ratio=ratio
        self.setChildrenCollapsible(False)
        self.setHandleWidth(12)
        self.setOpaqueResize(True)

    def createHandle(self):
        return Grip(self.orientation(),self)

    def reset_ratio(self):
        self.setSizes(self.ratio)
