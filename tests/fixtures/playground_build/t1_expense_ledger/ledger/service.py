from collections import defaultdict
from decimal import Decimal
from . import storage
from .model import entry

class Ledger:
    def __init__(self,path): self.path=path
    def list(self): return storage.load(self.path)
    def add(self,day,category,amount,note):
        rows=self.list(); rows.append(entry(day,category,amount,note,len(rows)+1)); storage.save(self.path,rows)
    def summary(self):
        totals=defaultdict(Decimal)
        for row in self.list(): totals[row['category']]+=Decimal(row['amount'])
        return {k:f'{totals[k]:.2f}' for k in sorted(totals)}
