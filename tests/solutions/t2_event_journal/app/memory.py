import copy
from .interface import Journal
from .common import Operations
class MemoryJournal(Operations,Journal):
    def __init__(self):self.state={'next_id':1,'floor':0,'events':[]}
    def _load(self):return copy.deepcopy(self.state)
    def _save(self,state):self.state=state
