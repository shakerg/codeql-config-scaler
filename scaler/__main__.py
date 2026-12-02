"""Scheduled outbound-only worker. Dry-run is default; --apply enables direct writes."""
import argparse
import json
import sys
import threading
from .config import Config
from .github import GitHub, SyncError, app_jwt
from .reconcile import reconcile


def once(cfg,apply=False,gh=None):
    return reconcile(gh or GitHub(),cfg,app_jwt(cfg.app_id,cfg.key_path),apply)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true',help='allow direct file/property writes; default read-only')
    parser.add_argument('--once',action='store_true',help='run once and exit; default every POLL_SECONDS')
    args=parser.parse_args(argv)
    try:cfg=Config.from_env()
    except (SyncError,ValueError) as e:
        print('configuration error:',e,file=sys.stderr);return 2
    stop=threading.Event()
    while True:
        try:
            result=once(cfg,args.apply)
            print(json.dumps(result,sort_keys=True),flush=True)
        except SyncError as e:
            print('reconciliation failed:',str(e),file=sys.stderr,flush=True)
            if args.once:return 1
        if args.once:return 0
        try:
            if stop.wait(cfg.interval):return 0
        except KeyboardInterrupt:return 0

if __name__=='__main__':sys.exit(main())
