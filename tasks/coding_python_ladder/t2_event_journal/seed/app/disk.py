from pathlib import Path
from .interface import Journal
class DiskJournal(Journal):
    def __init__(self,path):self.path=Path(path)
    def append(self,event):raise NotImplementedError
    def read(self,after=0):raise NotImplementedError
    def checkpoint(self,through):raise NotImplementedError
