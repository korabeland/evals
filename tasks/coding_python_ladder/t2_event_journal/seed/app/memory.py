from .interface import Journal
class MemoryJournal(Journal):
    def __init__(self): self._events=[];self._next_id=1;self._floor=0
    def append(self,event):raise NotImplementedError
    def read(self,after=0):raise NotImplementedError
    def checkpoint(self,through):raise NotImplementedError
