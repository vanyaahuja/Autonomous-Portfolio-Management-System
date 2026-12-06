"""Print a client or execution-reason timeline from a completed run."""
from argparse import ArgumentParser
import json
from pathlib import Path
import sqlite3


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--account", type=int)
    parser.add_argument("--reason")
    parser.add_argument("--limit", type=int, default=12)
    args = parser.parse_args()
    clauses = ["kind IN ('ORDER','FILL','CANCEL','WITHDRAWAL')"]
    params = []
    if args.account is not None:
        clauses.append("account=?")
        params.append(args.account)
    if args.reason:
        clauses.append("json_extract(body,'$.reason')=?")
        params.append(args.reason)
    params.append(max(1, args.limit))
    with sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        query = ("SELECT account,day,kind,body FROM journal WHERE " + " AND ".join(clauses)
                 + " ORDER BY seq LIMIT ?")
        for account, day, kind, body in db.execute(query, params):
            print(json.dumps({"account": account, "session": day, "event": kind, **json.loads(body)}))


if __name__ == "__main__":
    main()
