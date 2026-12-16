"""Read-only CANoe Write window mirror on its own marshalled COM interface."""
from pathlib import Path
import threading


class WriteDelta:
    def __init__(self):
        self.previous=None

    def update(self,text):
        new=text.replace("\r\n","\n").replace("\r","\n").strip("\n")
        old=self.previous
        self.previous=new
        if old==new:
            return ""
        if not new:
            return "〔Write 窗口已清空〕" if old else ""
        if old is None or not old:
            return new
        if new.startswith(old+"\n"):
            return new[len(old)+1:]
        if new.startswith(old):
            return new[len(old):]
        # CANoe may trim the oldest lines from a full window. Avoid re-emitting
        # the common tail, while retaining duplicate consecutive messages.
        start=old.find(new.split("\n",1)[0]+"\n")
        tries=0
        while start>=0 and tries<100:
            if (start==0 or old[start-1]=="\n") and new.startswith(old[start:]+"\n"):
                return new[len(old)-start+1:]
            start=old.find("\n",start)+1
            if not start:
                break
            tries+=1
        return "〔Write 内容刷新〕\n"+new


class WriteReader:
    def __init__(self, client, callback, interval=.8):
        self.client=client
        self.callback=callback
        self.interval=interval
        self.delta=WriteDelta()
        self.stop_event=threading.Event()
        self.thread=None

    def start(self):
        context=self.client.worker_context_factory()
        self.thread=threading.Thread(target=self._run,args=(context,),daemon=True,name="CANoeWriteReader")
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def _run(self,context):
        try:
            with context():
                last_error=None
                while not self.stop_event.is_set():
                    try:
                        delta=self.delta.update(self.client.read_write_window())
                        if last_error:
                            self.callback(self,"〔已恢复读取 CANoe Write〕")
                        last_error=None
                        if delta:
                            self.callback(self,delta)
                    except Exception as exc:
                        if str(exc)!=last_error:
                            self.callback(self,f"〔读取 Write 失败，稍后重试〕{exc}")
                        last_error=str(exc)
                    self.stop_event.wait(3 if last_error else self.interval)
        except Exception as exc:
            if not self.stop_event.is_set():
                self.callback(self,f"〔Write 读取通道未启动〕{exc}")


def load_log_tail(filename,limit=1024*1024):
    path=Path(filename)
    with path.open("rb") as stream:
        size=stream.seek(0,2)
        stream.seek(max(size-limit,0))
        raw=stream.read(limit)
    if raw.startswith((b"\xff\xfe",b"\xfe\xff")):
        text=raw.decode("utf-16",errors="replace")
    else:
        if b"\x00" in raw[:2048]:
            raise ValueError("请选择文本格式 .log、.txt 或 .asc 文件")
        if size>limit and b"\n" in raw:
            raw=raw.partition(b"\n")[2]
        try:
            text=raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text=raw.decode("gb18030",errors="replace")
    return ("〔仅显示末尾 1 MiB〕\n" if size>limit else "")+text
