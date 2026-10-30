class Item:
    def __init__(self,ident,title,status='todo'): self.id=ident; self.title=title; self.status=status
    def data(self): return {'id':self.id,'title':self.title,'status':self.status}
