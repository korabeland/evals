import argparse,json,sys
from .service import Inventory
def main():
    p=argparse.ArgumentParser();p.add_argument("path");sub=p.add_subparsers(dest="command",required=True)
    add=sub.add_parser("add");add.add_argument("sku");add.add_argument("quantity",type=int)
    sub.add_parser("list");remove=sub.add_parser("remove");remove.add_argument("sku")
    sub.add_parser("availability")
    for name in ['reserve','release']:
        action=sub.add_parser(name);action.add_argument('sku');action.add_argument('count')
    a=p.parse_args();inv=Inventory(a.path)
    if a.command=="add":inv.add(a.sku,a.quantity)
    elif a.command=="remove":inv.remove(a.sku)
    elif a.command=='availability':print(json.dumps(inv.availability()))
    elif a.command in ('reserve','release'):
        try:getattr(inv,a.command)(a.sku,int(a.count))
        except KeyError:print('error: unknown sku',file=sys.stderr);sys.exit(3)
        except ValueError:print('error: invalid reservation',file=sys.stderr);sys.exit(4)
    else:print(json.dumps(inv.list()))
if __name__=="__main__":main()
