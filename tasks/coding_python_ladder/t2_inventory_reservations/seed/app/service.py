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
        del items[sku];self.store.save(items)
