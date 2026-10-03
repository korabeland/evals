import json,os,tempfile
from pathlib import Path
from .interface import Journal
from .common import Operations,validate
class DiskJournal(Operations,Journal):
    def __init__(self,path):self.path=Path(path)
    def _load(self):
        if not self.path.exists():return {'next_id':1,'floor':0,'events':[]}
        try:return validate(json.loads(self.path.read_text()))
        except (json.JSONDecodeError,TypeError):raise ValueError('state')
    def _save(self,state):
        temp=None
        try:
            with tempfile.NamedTemporaryFile(mode='w',dir=self.path.parent,delete=False) as out:
                temp=Path(out.name);json.dump(state,out);out.flush();os.fsync(out.fileno())
            os.replace(temp,self.path)
        finally:
            if temp is not None:temp.unlink(missing_ok=True)
