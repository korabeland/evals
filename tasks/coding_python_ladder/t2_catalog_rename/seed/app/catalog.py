from .product import Product
class Catalog:
    def __init__(self):self.products={}
    def add_product(self,name,price_cents):
        if name in self.products:raise ValueError("duplicate")
        self.products[name]=Product(name,price_cents)
    def get_product(self,name):return self.products[name]
    def list_products(self):return [self.products[n] for n in sorted(self.products)]
