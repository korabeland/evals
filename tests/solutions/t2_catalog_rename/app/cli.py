import argparse
from .codec import loads,dumps
from .pricing import basket_total
def main():
    p=argparse.ArgumentParser();p.add_argument("catalog");p.add_argument("names",nargs="*");p.add_argument("--list",action="store_true");a=p.parse_args()
    print(dumps(loads(a.catalog)) if a.list else basket_total(loads(a.catalog),a.names))
if __name__=="__main__":main()
