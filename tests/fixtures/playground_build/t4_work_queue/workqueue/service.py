from .model import Item
from .store import load,save
class Queue:
 def __init__(self,path): self.path=path
 def list(self): return sorted(load(self.path),key=lambda x:x['id'])
 def add(self,ident,title):
  rows=load(self.path)
  if not ident or not title.strip() or any(x['id']==ident for x in rows): raise ValueError('invalid or duplicate item')
  rows.append(Item(ident,title).data()); save(self.path,rows)
 def transition(self,ident,command):
  rows=load(self.path); item=next((x for x in rows if x['id']==ident),None)
  if item is None: raise KeyError(ident)
  expected={'start':('todo','doing'),'finish':('doing','done'),'reopen':('done','todo')}
  before,after=expected[command]
  if item['status']!=before: raise ValueError('invalid transition')
  item['status']=after; save(self.path,rows)
 def ready(self): return [x for x in self.list() if x['status']=='todo']
