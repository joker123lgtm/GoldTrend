"""Cross-check opening liquidity, then run the frozen paper journal after close."""

import argparse
from datetime import datetime, time
import json
from pathlib import Path
from urllib.request import Request, urlopen

import risk_paper as paper


def opening_check(symbol, day):
    ticker = f"sh{symbol}"
    url = f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={ticker}"
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=16) as response:
        payload = json.load(response)
    data = payload["data"][ticker]["data"]
    if data.get("date") != day.replace("-", ""):
        return {"status": "unverified", "sources": [url], "provider_session": data.get("date")}
    rows = [value.split() for value in data["data"]]
    first = next((value[0] for value in rows if float(value[2]) > 0), None)
    return {"status": "regular" if first == "0930" else "unverified", "sources": [url],
            "first_minute_with_positive_cumulative_volume": first, "provider_session": data["date"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--research", type=Path)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--probe", action="store_true", help="Observe quotes and write no orders or settlements")
    args = parser.parse_args()
    now = datetime.now(paper.CN)
    date = now.date().isoformat()
    if not args.probe:
        if args.archive is None or args.research is None:
            parser.error("The daily run needs --archive and --research")
        if now.time() < time(15, 15):
            raise ValueError("The daily run uses final China-session closing bars")
    evidence = args.root / "evidence" / f"{date}.json"
    official = paper.read(evidence)
    if official.get("date") != date:
        raise ValueError("Opening evidence does not match the current trade date")
    if official.get("exchange_closed") is True:
        print(f"Exchange closed on {date}; no session written")
        return
    if official.get("new_corporate_actions") is not False:
        raise ValueError("Unresolved corporate action; the frozen simulation has made no changes")
    derived = {symbol: opening_check(symbol, date) for symbol in paper.ASSETS}
    for symbol, summary in derived.items():
        record = official["opening"][symbol]
        if record["status"] == "blocked":
            summary["status"] = "blocked"
            summary["sources"].extend(record["sources"])
            summary["reason"] = record.get("reason")
    observation = {**official, "opening": derived, "observed_cn": now.isoformat()}
    kind = "preview" if args.probe else "checked"
    output = args.root / "evidence" / f"{date}-{kind}.json"
    if not output.exists():
        paper.commit(output, observation)
    if args.probe:
        print(json.dumps(observation, indent=2, ensure_ascii=False))
    else:
        paper.tick(args.archive, args.research, args.root, output, now)


if __name__ == "__main__":
    main()
