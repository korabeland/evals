import sys
sys.path.insert(0, sys.argv[1])

import json,subprocess
import app
from app import codec,pricing
from app import Offering,Product,Catalog
from app.offering import Offering as Canonical
from app.product import Product as Legacy
from app.codec import dumps,loads
from app.pricing import basket_total
assert Offering is Product is Canonical is Legacy
for i in range(50):
    c=Catalog();c.add_offering('z',i);c.add_product('a',i+1)
    assert c.products is c.offerings
    assert c.get_product('z') is c.get_offering('z')
    assert c.list_products()==c.list_offerings()==[Offering('a',i+1),Offering('z',i)]
    assert basket_total(c,['a','z','a'])==3*i+2
    expected=[{'name':'a','price_cents':i+1},{'name':'z','price_cents':i}]
    assert json.loads(dumps(c))==expected
    assert loads(json.dumps(expected)).list_offerings()==[Offering('a',i+1),Offering('z',i)]
    c.products={'q':Offering('q',2)};assert c.offerings is c.products and c.get_offering('q').price_cents==2
    c.offerings={'r':Offering('r',3)};assert c.products is c.offerings and c.get_product('r').price_cents==3
for field,value in [('name','changed'),('price_cents',99)]:
    offering=Offering('fixed',7)
    try:setattr(offering,field,value)
    except AttributeError:pass
    else:raise AssertionError(field)
    assert (offering.name,offering.price_cents)==('fixed',7)
for constructor in [Product,Offering]:
    for args in [('',1),('x',-1),('x',True),('x',1.2)]:
        try:constructor(*args)
        except ValueError:pass
        else:raise AssertionError(args)
c=Catalog();c.add_product('a',1)
try:c.add_offering('a',2)
except ValueError:pass
else:raise AssertionError('duplicate')
expected=[{'name':'a','price_cents':1}];text=json.dumps(expected)
canonical_setup='''import app,importlib,runpy,sys
class CanonicalCatalog:
    def __init__(self):self.offerings={}
    def add_offering(self,name,price_cents):self.offerings[name]=app.Offering(name,price_cents)
    def get_offering(self,name):return self.offerings[name]
    def list_offerings(self):return [self.offerings[name] for name in sorted(self.offerings)]
app.Catalog=app.catalog.Catalog=CanonicalCatalog
del app.Product
del sys.modules['app.product'].Product
importlib.reload(importlib.import_module('app.codec'))
importlib.reload(importlib.import_module('app.pricing'))
'''
exec(canonical_setup)
canonical=app.Catalog();canonical.add_offering('z',7);canonical.add_offering('a',3)
assert json.loads(codec.dumps(canonical))==[{'name':'a','price_cents':3},{'name':'z','price_cents':7}]
decoded=codec.loads(text)
assert decoded.list_offerings()==[Offering('a',1)]
assert pricing.basket_total(canonical,['a','z','a'])==13
bootstrap=canonical_setup+'''sys.argv=['app.cli',*sys.argv[1:]]
runpy.run_module('app.cli',run_name='__main__')
'''
r=subprocess.run([sys.executable,'-c',bootstrap,text,'a','a'],capture_output=True,text=True)
assert (r.returncode,r.stdout,r.stderr)==(0,'2\n','')
r=subprocess.run([sys.executable,'-c',bootstrap,text,'missing','--list'],capture_output=True,text=True)
assert (r.returncode,r.stderr)==(0,'') and json.loads(r.stdout)==expected
