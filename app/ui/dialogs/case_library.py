"""Searchable per-session case picker. Only checked rows will be prepared."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView)


class LibraryDialog(QDialog):
    def __init__(self,library,parent=None,selected=(),*,export=False,edited=()):
        super().__init__(parent)
        self.setWindowTitle("批量导出 · 勾选用例副本" if export else "用例库 · 勾选执行范围")
        self.resize(min(900,self.screen().availableGeometry().width()-30),
                    min(545,self.screen().availableGeometry().height()-64))
        self.library=library
        self.entries=list(library.entries.values())
        self.picked=[]
        layout=QVBoxLayout(self)
        top=QHBoxLayout()
        self.search=QLineEdit()
        self.search.setPlaceholderText("搜索用例编号、标题、文件名或工作表")
        self.search.setClearButtonEnabled(True)
        top.addWidget(self.search,1)
        select=QPushButton("勾选可见")
        clear=QPushButton("取消全部")
        select.clicked.connect(lambda:self.mark(True))
        clear.clicked.connect(lambda:self.mark(False))
        top.addWidget(select)
        top.addWidget(clear)
        layout.addLayout(top)
        self.table=t=QTableWidget(len(self.entries),5)
        t.setHorizontalHeaderLabels(["导出" if export else "执行","用例编号","标题","来源文件 / 工作表","数据行"])
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setAlternatingRowColors(True)
        t.verticalHeader().setVisible(False)
        t.setShowGrid(False)
        t.setWordWrap(False)
        for col,width in enumerate([50,120,220,280,64]):
            t.setColumnWidth(col,width)
        t.horizontalHeader().setMinimumSectionSize(44)
        t.horizontalHeader().setSectionResizeMode(3,QHeaderView.ResizeMode.Stretch)
        checked=set(selected)
        self.keys=[]
        for i,entry in enumerate(self.entries):
            labels=["",entry.case_id or "整表",("● 已编辑  " if entry.identity in edited else "")+(entry.title or entry.path.stem),
                    entry.path.name+(" / "+entry.sheet if entry.sheet else ""),str(len(entry.rows)-1)]
            self.keys.append((" ".join(labels)+" "+str(entry.path)).casefold())
            for col,text in enumerate(labels):
                item=QTableWidgetItem(text)
                item.setToolTip(entry.label+"\n"+str(entry.path)+"\n"+entry.title)
                if not col:
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled|Qt.ItemFlag.ItemIsSelectable|Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked if entry.identity in checked else Qt.CheckState.Unchecked)
                t.setItem(i,col,item)
        layout.addWidget(t,1)
        note=QLabel("按列表顺序执行。载入后在活动故障中核对，点击“开始用例”才会下发。双击可单独载入。")
        if export:
            note.setText("已编辑的用例使用本次修改值。每条用例单独写入新 Excel 工作簿中的一张表，原文件保持不变。")
        note.setWordWrap(True)
        note.setProperty("muted",True)
        layout.addWidget(note)
        foot=QHBoxLayout()
        self.summary=QLabel()
        foot.addWidget(self.summary,1)
        self.load=QPushButton("导出勾选…" if export else "载入勾选")
        self.load.setProperty("primary",True)
        self.load.clicked.connect(self.accept_checked)
        cancel=QPushButton("关闭")
        cancel.clicked.connect(self.reject)
        foot.addWidget(cancel)
        foot.addWidget(self.load)
        layout.addLayout(foot)
        self.search.textChanged.connect(self.filter_rows)
        t.itemChanged.connect(self.count)
        t.cellDoubleClicked.connect(self.accept_one)
        self.count()

    def count(self):
        picked=self.checked()
        self.summary.setText(f"共 {len(self.entries)} 条   已勾选 {len(picked)} 条")
        self.load.setEnabled(bool(picked))

    def checked(self):
        return [e for i,e in enumerate(self.entries)
                if self.table.item(i,0).checkState()==Qt.CheckState.Checked]

    def mark(self,checked):
        self.table.blockSignals(True)
        for i in range(len(self.entries)):
            if not checked or not self.table.isRowHidden(i):
                self.table.item(i,0).setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.table.blockSignals(False)
        self.count()

    def filter_rows(self,text):
        for i,key in enumerate(self.keys):
            self.table.setRowHidden(i,text.strip().casefold() not in key)

    def accept_checked(self):
        self.picked=self.checked()
        if self.picked:
            self.accept()

    def accept_one(self,row,col):
        self.picked=[self.entries[row]]
        self.accept()
