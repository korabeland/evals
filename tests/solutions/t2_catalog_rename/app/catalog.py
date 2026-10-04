from .offering import Offering
class Catalog:
    def __init__(self):self.offerings={}
    def add_offering(self,name,price_cents):
        if name in self.offerings:raise ValueError("duplicate")
        self.offerings[name]=Offering(name,price_cents)
    def get_offering(self,name):return self.offerings[name]
    def list_offerings(self):return [self.offerings[n] for n in sorted(self.offerings)]

    @property
    def products(self):return self.offerings
    @products.setter
    def products(self,value):self.offerings=value
    add_product=add_offering
    get_product=get_offering
    list_products=list_offerings
