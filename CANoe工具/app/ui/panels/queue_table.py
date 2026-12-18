"""Reorder pending steps with a group insertion line or a single-row time target."""
from PyQt6.QtCore import QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QApplication, QTableWidget, QMenu


class QueueTable(QTableWidget):
    move_requested=pyqtSignal(int,int)
    align_requested=pyqtSignal(int,int)
    delete_requested=pyqtSignal()
    calculate_requested=pyqtSignal()

    def __init__(self,rows,columns):
        super().__init__(rows,columns)
        self.queue_size=0
        self._source=-1
        self._dragging=False
        self._edge=0
        self._single=False
        self._scroller=QTimer(self)
        self._scroller.setInterval(40)
        self._scroller.timeout.connect(self._edge_scroll)
        self.setMouseTracking(True)

    def configure(self,steps,manual=False):
        self._reset_drag()
        self.queue_size=len(steps)
        self._ranges=[]
        keys=[(s.req.parallel_group or i) if manual else s.start_ms for i,s in enumerate(steps)]
        a=0
        while a<len(keys):
            b=a+1
            while b<len(keys) and keys[b]==keys[a]:
                b+=1
            self._ranges.extend([(a,b)]*(b-a))
            a=b

    def _reset_drag(self):
        self._source=-1
        self._dragging=False
        self._single=False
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
        if not 0<=row<self.queue_size:
            row=self.queue_size-1
        self._dest=row
        a,b=self._ranges[row]
        self._boundary=a if row<self._source else b
        self.viewport().update()

    def mousePressEvent(self,event):
        self._reset_drag()
        pos=event.position().toPoint()
        row=self.rowAt(pos.y())
        if event.button()==Qt.MouseButton.LeftButton and 0<=row<self.queue_size:
            self._source=row
            self._anchor=pos
            self._single=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        pos=event.position().toPoint()
        if self._source>=0 and event.buttons() & Qt.MouseButton.LeftButton:
            if self._dragging or (pos-self._anchor).manhattanLength()>=QApplication.startDragDistance():
                self._dragging=True
                self._single|=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                self._position(pos.y())
                event.accept()
            return
        if 0<=self.rowAt(pos.y())<self.queue_size and self.columnAt(pos.x()) not in (3,4,5):
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.viewport().unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        if self._dragging:
            self._position(event.position().toPoint().y())
            old,new=self._source,self._dest
            single=self._single or bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._reset_drag()
            self.setState(self.State.NoState)
            if old!=new:
                if single:
                    self.align_requested.emit(old,new)
                elif self._ranges[old]!=self._ranges[new]:
                    self.move_requested.emit(old,new)
            event.accept()
            return
        self._source=-1
        super().mouseReleaseEvent(event)

    def paintEvent(self,event):
        super().paintEvent(event)
        if self._dragging:
            painter=QPainter(self.viewport())
            if self._single:
                y=self.rowViewportPosition(self._dest)
                painter.fillRect(0,y,self.viewport().width(),self.rowHeight(self._dest),QColor(0,160,115,60))
                painter.fillRect(0,y,4,self.rowHeight(self._dest),QColor("#068566"))
            else:
                y=(self.rowViewportPosition(self._boundary) if self._boundary<self.queue_size
                   else self.rowViewportPosition(self.queue_size-1)+self.rowHeight(self.queue_size-1))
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
                a,b=self._ranges[row]
                new=a-1 if event.key()==Qt.Key.Key_Up else b
                if 0<=new<self.queue_size:
                    self.move_requested.emit(row,new)
                return
        super().keyPressEvent(event)

    def contextMenuEvent(self,event):
        row=self.rowAt(event.pos().y())
        if not 0<=row<self.queue_size:
            return super().contextMenuEvent(event)
        col=self.columnAt(event.pos().x())
        self.setCurrentCell(row,max(col,0))
        a,b=self._ranges[row]
        menu=QMenu(self)
        editable={}
        for c,title in ((3,"修改输入值"),(4,"修改计划开始"),(5,"修改持续时间")):
            if self.item(row,c).flags() & Qt.ItemFlag.ItemIsEditable:
                editable[menu.addAction(title)]=c
        menu.addSeparator()
        calculate=menu.addAction("按时长重算全部开始时间")
        up=menu.addAction("上移一组    Alt+↑")
        down=menu.addAction("下移一组    Alt+↓")
        up.setEnabled(a>0)
        down.setEnabled(b<self.queue_size)
        delete=menu.addAction("移除    Delete")
        chosen=menu.exec(event.globalPos())
        if chosen in editable:
            self.setCurrentCell(row,editable[chosen])
            self.editItem(self.currentItem())
        elif chosen is calculate:
            self.calculate_requested.emit()
        elif chosen is up:
            self.move_requested.emit(row,a-1)
        elif chosen is down:
            self.move_requested.emit(row,b)
        elif chosen is delete:
            self.delete_requested.emit()
        menu.deleteLater()
