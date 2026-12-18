"""Edit the current execution plan without mutating its imported rows."""
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PyQt6.QtWidgets import QFileDialog, QMessageBox
from app.core.case_edits import (change_steps, copy_steps, export_batch, retime, duration_input, timed_request,
                                 value_request, start_input, reschedule, move_group, align_signal, calculate_starts)
from app.ui.panels.active_fault_table import seconds
from app.core.case_library import Entry
from app.core.manual_queue import group_range, manual_steps, queue_start, reorder_requests
from app.ui.dialogs.case_library import LibraryDialog


class CaseEditor:
    def _setup_editor(self):
        self._copies={}
        self._queue_source=None
        t=self.active_table
        self._undo_edit=None
        t.cell_delegate.changed.connect(self._edit_cell)
        t._table.calculate_requested.connect(self._calculate_starts)
        t._table.align_requested.connect(lambda a,b:self._move_table(a,b,True))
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
        if not t.busy:
            t._table.configure(t.steps,manual)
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
                    requests[current]=replace(req,parallel_group=requests[current].parallel_group,start_ms=requests[current].start_ms)
                    focus=current
                rows=manual_steps(requests,self._dbc_model)
            else:
                rows,focus=change_steps(old,self._dbc_model,None if action=="add" else current,req,t.time_box.value())
        except ValueError as exc:
            self._on_log(f"修改未生效：{exc}")
            QMessageBox.warning(self,"请核对用例",str(exc))
            return
        self._save_copy(rows,focus,manual)

    def _edit_source(self):
        if self._queued:
            return manual_steps(self._queued,self._dbc_model),True
        if self._batch:
            _,rows,manual=self._batch[self._batch_pos]
            return rows,manual
        return self.active_table.steps,False

    def _commit_table(self,old,rows,manual,index,focus):
        # An undo record is valid only for this exact displayed copy.
        entry=self._queue_source if self._queued else self._batch[self._batch_pos][0] if self._batch else None
        previously_edited=entry is not None and entry.identity in self._drafts
        if self._queued:
            self._show_queued([s.req for s in rows],focus)
        else:
            self._save_copy(rows,focus,manual)
        self._undo_edit=(self.active_table.steps,copy_steps(old),manual,index,entry,previously_edited)

    def _calculate_starts(self):
        if not self._can_edit() or not self.active_table.steps:
            return
        old,manual=self._edit_source()
        index=self.active_table._table.currentRow()
        if not 0<=index<len(old):
            index=0
        try:
            if manual:
                rows=manual_steps([replace(s.req,start_ms=None) for s in old],self._dbc_model)
            else:
                rows=calculate_starts(old)
            self._commit_table(old,rows,manual,index,index)
            self._on_log("已从 0 秒按各组时长重新排程，同步组按最长定时计算。Ctrl+Z 撤销")
        except ValueError as exc:
            QMessageBox.warning(self,"无法自动计算",str(exc))

    def _undo_table(self):
        if not self._can_edit():
            return
        if not self._undo_edit or self._undo_edit[0] is not self.active_table.steps:
            self._on_log("当前计划没有可以撤销的表格编辑")
            return
        _,rows,manual,index,entry,was_edited=self._undo_edit
        self._undo_edit=None
        if self._queued:
            self._show_queued([s.req for s in rows],index)
        else:
            self._save_copy(rows,index,manual)
        if entry and not was_edited:
            self._drafts.pop(entry.identity,None)
            self._sync_editor()
        self._on_log("已撤销上次表格修改")

    def _edit_cell(self,index,column,text):
        if not self._can_edit() or not 0<=index<len(self.active_table.steps):
            return
        field={3:"输入值",4:"计划开始",5:"持续时间"}[column]
        try:
            old,manual=self._edit_source()
            item=old[index]
            req=item.req
            focus=index
            requests=[r.req for r in old] if manual else None
            if column==3:
                changed=value_request(req,text,self._dbc_model)
                if changed.value==req.value:
                    return
                if manual:
                    requests[index]=changed
                else:
                    rows=copy_steps(old)
                    rows[index].req=changed
                note=f"{req.value} → {changed.value}"
            elif column==4:
                auto=manual and text.strip().casefold() in ("自动","auto")
                ms=None if auto else start_input(text)
                if not manual and ms==item.start_ms:
                    return
                if manual:
                    requests=queue_start(requests,index,ms,self._dbc_model)
                else:
                    rows,focus=reschedule(old,index,ms)
                note="自动计算" if auto else f"{item.start_ms} ms → {ms} ms"
            else:
                ms=duration_input(text)
                if ms==item.duration_ms:
                    return
                if manual:
                    requests[index]=timed_request(req,ms)
                else:
                    rows,focus=retime(old,index,ms)
                note=f"{seconds(item.duration_ms) if item.duration_ms else '到结束'} → {seconds(ms) if ms else '到结束'}"
            if manual:
                rows=manual_steps(requests,self._dbc_model)
            self._commit_table(old,rows,manual,index,focus)
            self.active_table._table.setCurrentCell(focus,column)
            target=f"{req.bus} {req.message_name}.{req.signal_name or req.fault_type.value}"
            self._on_log(f"{target} {field} {note}，计划开始 {seconds(rows[focus].start_ms)}")
        except ValueError as exc:
            self._on_log(f"{field}未修改：{exc}")
            QMessageBox.warning(self,"请核对"+field,str(exc))

    def _move_table(self,old_index,new_index,single=False):
        size=len(self.active_table.steps)
        if not self._can_edit() or old_index==new_index or not (0<=old_index<size and 0<=new_index<size):
            return
        try:
            old,manual=self._edit_source()
            if manual:
                requests=[s.req for s in old]
                if single:
                    a,b=group_range(requests,new_index)
                    if a<=old_index<b:
                        return
                    same=next((i for i in range(a,b) if old[i].target==old[old_index].target),None)
                    if same is not None:
                        before,after=requests[old_index],requests[same]
                        def into(slot,other):
                            return replace(other,trigger_mode=slot.trigger_mode,duration_ms=slot.duration_ms,
                                           parallel_group=slot.parallel_group,start_ms=slot.start_ms)
                        requests[old_index]=into(before,after)
                        requests[same]=into(after,before)
                        focus=same
                    else:
                        moved=requests.pop(old_index)
                        dest=new_index-int(old_index<new_index)
                        focus=self._insert_parallel(requests,dest,moved)
                else:
                    requests,focus=reorder_requests(requests,old_index,new_index)
                rows=manual_steps(requests,self._dbc_model)
            else:
                if old[old_index].start_ms==old[new_index].start_ms:
                    self._on_log("所选信号已有相同开始时间。双击计划开始可单独设置时间")
                    return
                reorder=align_signal if single else move_group
                rows,focus=reorder(old,old_index,new_index)
            self._commit_table(old,rows,manual,old_index,focus)
            item=old[old_index]
            self._on_log(f"{item.req.message_name}.{item.req.signal_name or item.req.fault_type.value} "
                         f"从 {seconds(item.start_ms)} 移至 {seconds(rows[focus].start_ms)}，已重新计算。Ctrl+Z 撤销")
        except ValueError as exc:
            self._on_log(f"顺序未修改：{exc}")
            QMessageBox.warning(self,"请核对时序",str(exc))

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
        requests.insert(end,replace(req,parallel_group=group,start_ms=requests[index].start_ms))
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
            rows[i]=replace(rows[i],parallel_group=key,start_ms=rows[start].start_ms if i==start or join else None)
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
