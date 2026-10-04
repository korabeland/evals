import argparse,json
from .disk import DiskJournal
from .service import replay
def main():
    p=argparse.ArgumentParser();p.add_argument("path");a=p.parse_args();print(json.dumps(replay(DiskJournal(a.path)),sort_keys=True))
if __name__=="__main__":main()
