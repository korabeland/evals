import json
from pathlib import Path
from .model import Item
class Store:
    def __init__(self,path):self.path=Path(path)
    def load(self):
        if not self.path.exists():return {}
        result={}
        for sku,data in json.loads(self.path.read_text()).items():
            item=Item(sku,data) if type(data) is int else Item(sku,**data)
            item.validate();result[sku]=item
        return result
    def save(self,items):self.path.write_text(json.dumps({sku:{'quantity':i.quantity,'reserved':i.reserved} for sku,i in items.items()},sort_keys=True))
