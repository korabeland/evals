from .model import Item
from .storage import Store
class Inventory:
    def __init__(self,path): self.store=Store(path)
    def add(self,sku,quantity):
        item=Item(sku,quantity);item.validate()
        items=self.store.load()
        if sku in items: raise ValueError("duplicate sku")
        items[sku]=item;self.store.save(items)
    def list(self):
        return [(sku,item.quantity) for sku,item in sorted(self.store.load().items())]
    def remove(self,sku):
        items=self.store.load()
        if sku not in items: raise KeyError(sku)
        if items[sku].reserved:raise ValueError("reserved")
        del items[sku];self.store.save(items)

    def availability(self):return [(sku,item.available) for sku,item in sorted(self.store.load().items())]
    def reserve(self,sku,count):self._change(sku,count,1)
    def release(self,sku,count):self._change(sku,count,-1)
    def _change(self,sku,count,direction):
        if type(count) is not int or count<=0:raise ValueError('count')
        items=self.store.load()
        if sku not in items:raise KeyError(sku)
        item=items[sku]
        if count>(item.available if direction==1 else item.reserved):raise ValueError('count')
        item.reserved+=direction*count;self.store.save(items)
