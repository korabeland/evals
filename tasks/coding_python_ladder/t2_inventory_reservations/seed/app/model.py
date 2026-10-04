from dataclasses import dataclass
@dataclass
class Item:
    sku: str
    quantity: int
    def validate(self):
        if not self.sku or not isinstance(self.quantity,int) or isinstance(self.quantity,bool) or self.quantity < 0:
            raise ValueError("invalid item")
