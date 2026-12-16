"""Mouse and keyboard ordering of the pending prefix of the activity table."""
from PyQt6.QtCore import QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QApplication, QTableWidget, QMenu


class QueueTable(QTableWidget):
    move_requested=pyqtSignal(int,int)
    delete_requested=pyqtSignal()

    def __init__(self,rows,columns):
        super().__init__(rows,columns)
        self.queue_size=0
        self._source=-1
        self._dragging=False
        self._edge=0
        self._scroller=QTimer(self)
        self._scroller.setInterval(40)
        self._scroller.timeout.connect(self._edge_scroll)
        self.setMouseTracking(True)

    def configure(self,count):
        self._reset_drag()
        self.queue_size=count

    def _reset_drag(self):
        self._source=-1
        self._dragging=False
        self._edge=0
        self._scroller.stop()
        self.viewport().unsetCursor()
        self.viewport().update()

    def _edge_scroll(self):
        bar=self.verticalScrollBar()
        bar.setValue(bar.value()+self._edge)
        self._position(self._y)

    def _position(self,y):
        self._y=y
        limit=self.viewport().height()
        self._edge=-10 if y<12 else 10 if y>limit-12 else 0
        if self._edge and not self._scroller.isActive():
            self._scroller.start()
        if not self._edge:
            self._scroller.stop()
        row=self.rowAt(max(0,min(y,limit-1)))
        if row<0 or row>=self.queue_size:
            self._boundary=self.queue_size
        else:
            self._boundary=row+int(y >= self.rowViewportPosition(row)+self.rowHeight(row)/2)
        self.viewport().update()

    def mousePressEvent(self,event):
        self._reset_drag()
        pos=event.position().toPoint()
        row=self.rowAt(pos.y())
        if event.button()==Qt.MouseButton.LeftButton and 0<=row<self.queue_size:
            self._source=row
            self._anchor=pos
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        pos=event.position().toPoint()
        if self._source>=0 and event.buttons() & Qt.MouseButton.LeftButton:
            if self._dragging or (pos-self._anchor).manhattanLength()>=QApplication.startDragDistance():
                self._dragging=True
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                self._position(pos.y())
                event.accept()
            return
        if 0<=self.rowAt(pos.y())<self.queue_size:
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.viewport().unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        if self._dragging:
            self._position(event.position().toPoint().y())
            old=self._source
            new=self._boundary-int(self._boundary>old)
            self._reset_drag()
            self.setState(self.State.NoState)
            if old!=new:
                self.move_requested.emit(old,new)
            event.accept()
            return
        self._source=-1
        super().mouseReleaseEvent(event)

    def paintEvent(self,event):
        super().paintEvent(event)
        if self._dragging:
            y=(self.rowViewportPosition(self._boundary) if self._boundary<self.queue_size
               else self.rowViewportPosition(self.queue_size-1)+self.rowHeight(self.queue_size-1))
            painter=QPainter(self.viewport())
            painter.fillRect(0,max(0,min(self.viewport().height()-3,y-1)),self.viewport().width(),3,QColor("#1775df"))
            painter.end()

    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Escape and self._dragging:
            self._reset_drag()
            return
        row=self.currentRow()
        if 0<=row<self.queue_size:
            if event.key()==Qt.Key.Key_Delete:
                self.delete_requested.emit()
                return
            if event.modifiers() & Qt.KeyboardModifier.AltModifier and event.key() in (Qt.Key.Key_Up,Qt.Key.Key_Down):
                delta=1 if event.key()==Qt.Key.Key_Down else -1
                if 0<=row+delta<self.queue_size:
                    self.move_requested.emit(row,row+delta)
                return
        super().keyPressEvent(event)

    def contextMenuEvent(self,event):
        row=self.rowAt(event.pos().y())
        if not 0<=row<self.queue_size:
            return super().contextMenuEvent(event)
        self.setCurrentCell(row,2)
        menu=QMenu(self)
        up=menu.addAction("上移    Alt+↑")
        down=menu.addAction("下移    Alt+↓")
        up.setEnabled(row>0)
        down.setEnabled(row<self.queue_size-1)
        delete=menu.addAction("移除    Delete")
        chosen=menu.exec(event.globalPos())
        if chosen is up:
            self.move_requested.emit(row,row-1)
        elif chosen is down:
            self.move_requested.emit(row,row+1)
        elif chosen is delete:
            self.delete_requested.emit()
        menu.deleteLater()
