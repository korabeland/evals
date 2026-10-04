import json
from .catalog import Catalog
def dumps(catalog):
    return json.dumps([{"name":p.name,"price_cents":p.price_cents} for p in catalog.list_offerings()],sort_keys=True)
def loads(text):
    result=Catalog()
    for p in json.loads(text):result.add_offering(p["name"],p["price_cents"])
    return result
