from dataclasses import dataclass
@dataclass
class Item:
    sku:str
    quantity:int
    reserved:int=0
    @property
    def available(self):return self.quantity-self.reserved
    def validate(self):
        if not self.sku or type(self.quantity) is not int or type(self.reserved) is not int or not 0<=self.reserved<=self.quantity:raise ValueError('invalid item')
