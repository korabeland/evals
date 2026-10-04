import json
from pathlib import Path
from .model import Item
class Store:
    def __init__(self,path): self.path=Path(path)
    def load(self):
        if not self.path.exists(): return {}
        return {sku:Item(sku,quantity) for sku,quantity in json.loads(self.path.read_text()).items()}
    def save(self,items):
        self.path.write_text(json.dumps({sku:item.quantity for sku,item in items.items()},sort_keys=True))
