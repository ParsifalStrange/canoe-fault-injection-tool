"""Edit the current execution plan without mutating its imported rows."""
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PyQt6.QtWidgets import QFileDialog, QMessageBox
from app.core.case_edits import change_steps, copy_steps, export_batch, retime, duration_input, timed_request
from app.core.case_library import Entry
from app.core.manual_queue import group_range, manual_steps
from app.ui.dialogs.case_library import LibraryDialog


class CaseEditor:
    def _setup_editor(self):
        self._copies={}
        self._queue_source=None
        t=self.active_table
        t.duration_delegate.changed.connect(self._edit_duration)
        t.add_step.clicked.connect(lambda:self._edit_plan("add"))
        t.edit_step.clicked.connect(lambda:self._edit_plan("update"))
        t.drop_step.clicked.connect(lambda:self._edit_plan("remove"))
        t.parallel_btn.clicked.connect(self._parallel_add)
        t.join_btn.clicked.connect(lambda:self._regroup(True))
        t.split_btn.clicked.connect(lambda:self._regroup(False))
        t.case_pick.activated.connect(self._switch_preview)
        t.export_batch.clicked.connect(self._batch_export)

    @property
    def _drafts(self):
        return self._copies.setdefault(Path(self._dbc_model.path).resolve() if self._dbc_model else None,{})

    def _sync_editor(self):
        t=self.active_table
        combo=t.case_pick
        combo.clear()
        self.fault_config.show_case_add(bool(self._batch and not self._queued))
        if self._queued:
            combo.addItem("手动队列  ·  选中一行可同时加入新信号")
            return
        manual=False
        if self._batch:
            for i,(e,_,_) in enumerate(self._batch,1):
                name=e.case_id or e.sheet or e.path.stem
                flag=" ● 已编辑" if e.identity in self._drafts else ""
                combo.addItem(f"{i}/{len(self._batch)}   {name}{flag}")
            combo.setCurrentIndex(self._batch_pos)
            manual=self._batch[self._batch_pos][2]
        else:
            combo.addItem("当前用例副本")
        t.time_box.setVisible(not manual)
        t.join_btn.setVisible(False)
        t.split_btn.setVisible(False)
        t.parallel_btn.setVisible(manual)
        t.add_step.setText("顺序添加" if manual else "添加信号")

    def _switch_preview(self,index):
        if self._can_edit() and not self._queued and 0<=index<len(self._batch):
            self._batch_pos=index
            self._preview_batch()

    def _focus_step(self,index):
        t=self.active_table
        t._table.setCurrentCell(index,2)
        t._table.scrollToItem(t._table.item(index,2))
        self._inspect_step(t.steps[index])

    def _edit_plan(self,action):
        if not self._can_edit() or self._queued or not self.active_table.steps:
            return
        t=self.active_table
        current=t._table.currentRow()
        manual=bool(self._batch and self._batch[self._batch_pos][2])
        try:
            old=self._batch[self._batch_pos][1] if self._batch else t.steps
            if action!="add" and not 0<=current<len(old):
                raise ValueError("请先选中需要操作的用例行")
            req=None if action=="remove" else self.fault_config.build_request()
            if manual:
                requests=[s.req for s in old]
                if action=="parallel":
                    focus=self._insert_parallel(requests,current,req)
                elif action=="add":
                    focus=len(requests)
                    requests.append(req)
                elif action=="remove":
                    if len(requests)==1:
                        raise ValueError("至少保留一项")
                    requests.pop(current)
                    focus=min(current,len(requests)-1)
                else:
                    requests[current]=replace(req,parallel_group=requests[current].parallel_group)
                    focus=current
                rows=manual_steps(requests,self._dbc_model)
            else:
                rows,focus=change_steps(old,self._dbc_model,None if action=="add" else current,req,t.time_box.value())
        except ValueError as exc:
            self._on_log(f"修改未生效：{exc}")
            QMessageBox.warning(self,"请核对用例",str(exc))
            return
        self._save_copy(rows,focus,manual)

    def _edit_duration(self,index,text):
        t=self.active_table
        if not self._can_edit() or not 0<=index<len(t.steps):
            return
        item=t.steps[index]
        try:
            ms=duration_input(text)
            if ms==item.duration_ms:
                return
            if self._queued:
                reqs=list(self._queued)
                reqs[index]=timed_request(reqs[index],ms)
                self._show_queued(reqs,index)
            else:
                old=self._batch[self._batch_pos][1] if self._batch else t.steps
                manual=bool(self._batch and self._batch[self._batch_pos][2])
                if manual:
                    reqs=[s.req for s in old]
                    reqs[index]=timed_request(reqs[index],ms)
                    rows,focus=manual_steps(reqs,self._dbc_model),index
                else:
                    rows,focus=retime(old,index,ms)
                self._save_copy(rows,focus,manual)
            def label(value):
                return f"{value} ms" if value else "到结束"
            target=f"{item.req.bus} {item.req.message_name}.{item.req.signal_name or item.req.fault_type.value}"
            self._on_log(f"{target} 开始 {item.start_ms} ms，持续时间已从 {label(item.duration_ms)} 改为 {label(ms)}，已重新计算后续时间")
        except ValueError as exc:
            self._on_log(f"时长未修改：{exc}")
            QMessageBox.warning(self,"请核对持续时间",str(exc))

    def _save_copy(self,rows,focus,manual):
        t=self.active_table
        if self._batch:
            entry=self._batch[self._batch_pos][0]
            self._batch[self._batch_pos]=(entry,rows,manual)
            self._drafts[entry.identity]=(copy_steps(rows),manual)
        t.set_plan(rows)
        self._batch_label()
        self._sync_editor()
        self._focus_step(focus)
        same=sum(s.start_ms==rows[focus].start_ms for s in rows)
        note=f"，该时刻共 {same} 个输入" if not manual else ""
        self._on_log(f"已修改用例副本，共 {len(rows)} 项{note}。请用批量导出保存至新表")

    @staticmethod
    def _insert_parallel(requests,index,req):
        _,end=group_range(requests,index)
        group=requests[index].parallel_group or uuid4().hex[:10]
        requests[index]=replace(requests[index],parallel_group=group)
        requests.insert(end,replace(req,parallel_group=group))
        return end

    def _regroup(self,join):
        if not self._can_edit() or not self._queued:
            return
        index=self._selected_queued()
        if index<0:
            return
        rows=list(self._queued)
        start,end=group_range(rows,index)
        if join and not start:
            self._on_log("请选中要与上一项同步的后续行")
            return
        if not join and not rows[start].parallel_group:
            self._on_log("当前行没有同步组")
            return
        if join:
            start,_=group_range(rows,start-1)
        key=uuid4().hex[:10] if join else ""
        for i in range(start,end):
            rows[i]=replace(rows[i],parallel_group=key)
        try:
            self._show_queued(rows,index)
            self._on_log(f"第 {start+1} 至 {end} 项已"+("设为同时开始" if join else "恢复顺序执行"))
        except ValueError as exc:
            QMessageBox.warning(self,"请核对同步组",str(exc))

    def _parallel_add(self):
        if not self._can_edit():
            return
        if not self._queued:
            self._edit_plan("parallel")
            return
        index=self._selected_queued()
        if index<0:
            return
        try:
            requests=list(self._queued)
            focus=self._insert_parallel(requests,index,self.fault_config.build_request())
            self._show_queued(requests,focus)
            self._on_log("已加入同步组，可继续同时加入其他信号，执行队列时统一下发")
        except ValueError as exc:
            self._on_log(f"无法同时加入：{exc}")
            QMessageBox.warning(self,"请核对同步组",str(exc))

    def _prepare_entries(self,entries):
        defaults={}
        prepared=[]
        for entry in entries:
            try:
                if entry.identity in self._drafts:
                    rows,manual=self._drafts[entry.identity]
                    steps=copy_steps(rows)
                else:
                    requests=self._case_manager.read_manual_queue(entry.rows)
                    manual=bool(requests)
                    steps=manual_steps(requests,self._dbc_model) if manual else self._prepare_rows(entry.rows,defaults)
                if not steps:
                    return []
                prepared.append((entry,steps,manual))
            except Exception as exc:
                raise ValueError(f"{entry.label}：{exc}") from exc
        return prepared

    def _batch_export(self):
        if not self._can_edit():
            return
        try:
            if (self._queued and not self._queue_source) or (not self._queued and not self._batch and self.active_table.steps):
                name="手动队列" if self._queued else "粘贴用例"
                entry=self._queue_source or Entry(Path(name),"",name,name,[])
                rows=manual_steps(self._queued,self._dbc_model) if self._queued else self.active_table.steps
                prepared=[(entry,rows,bool(self._queued))]
            elif self._library.entries:
                selected=[entry.identity for entry,_,_ in self._batch] or list(self._drafts)
                if self._queue_source:
                    selected=[self._queue_source.identity]
                dialog=LibraryDialog(self._library,self,selected,export=True,edited=self._drafts)
                ok=dialog.exec()
                dialog.deleteLater()
                if not ok:
                    return
                current={e.identity:(e,steps,m) for e,steps,m in self._batch}
                prepared=[]
                for e in dialog.picked:
                    items=[current[e.identity]] if e.identity in current else self._prepare_entries([e])
                    if not items:
                        return
                    prepared.extend(items)
            else:
                self._on_log("请先导入用例或添加手动队列")
                return
            name=datetime.now().strftime("故障用例_%Y%m%d_%H%M%S.xlsx")
            path,_=QFileDialog.getSaveFileName(self,"批量导出到新工作簿",str(Path("configs/cases")/name),
                            "Excel 工作簿 (*.xlsx)",options=QFileDialog.Option.DontConfirmOverwrite)
            if not path:
                return
            if not Path(path).suffix:
                path+=".xlsx"
            export_batch(path,prepared)
            self._on_log(f"已导出 {len(prepared)} 条用例，共 {sum(len(s) for _,s,_ in prepared)} 项，文件 {path}")
        except Exception as exc:
            self._on_log(f"批量导出失败：{exc}")
            QMessageBox.warning(self,"批量导出失败",str(exc))

    def _check_output(self,path):
        if Path(path).exists():
            raise ValueError("该文件已存在，请使用新的文件名。原文件保持不变")
