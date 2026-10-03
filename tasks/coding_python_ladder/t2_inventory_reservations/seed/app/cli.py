import argparse,json
from .service import Inventory
def main():
    p=argparse.ArgumentParser();p.add_argument("path");sub=p.add_subparsers(dest="command",required=True)
    add=sub.add_parser("add");add.add_argument("sku");add.add_argument("quantity",type=int)
    sub.add_parser("list");remove=sub.add_parser("remove");remove.add_argument("sku")
    a=p.parse_args();inv=Inventory(a.path)
    if a.command=="add":inv.add(a.sku,a.quantity)
    elif a.command=="remove":inv.remove(a.sku)
    else:print(json.dumps(inv.list()))
if __name__=="__main__":main()
