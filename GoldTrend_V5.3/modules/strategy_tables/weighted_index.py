"""Rank the 93 archived candidates by the user's three weighted metrics."""

import csv
from hashlib import sha256
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pandas as pd


WEIGHTS = {"cagr": .50, "drawdown": .30, "sharpe": .20}
NS = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def cells(archive, sheet, strings):
    root = ET.fromstring(archive.read(f"xl/worksheets/sheet{sheet}.xml"))
    result = {}
    for cell in root.findall(".//x:c", NS):
        value = cell.findtext("x:v", namespaces=NS)
        if value is not None:
            result[cell.get("r")] = strings[int(value)] if cell.get("t") == "s" else value
    return result


def score(workbook, output):
    if output.exists():
        raise FileExistsError(output)
    with ZipFile(workbook) as archive:
        xml = ET.fromstring(archive.read("xl/sharedStrings.xml"))
        strings = ["".join(node.itertext()) for node in xml.findall("x:si", NS)]
        metrics, sources = (cells(archive, i, strings) for i in (1, 2))
        assert [metrics[f"{col}13"] for col in "EFG"] == ["净年化", "夏普", "最大回撤"]
        rows = [dict(name=metrics[f"B{i}"], assets=metrics[f"D{i}"], cagr=float(metrics[f"E{i}"]),
                     sharpe=float(metrics[f"F{i}"]), drawdown=float(metrics[f"G{i}"]),
                     source=sources[f"K{i-3}"], key=sources[f"L{i-3}"], workbook_row=i) for i in range(14, 107)]
    table = pd.DataFrame(rows)
    assert len(table[["source", "key"]].drop_duplicates()) == 93
    for metric in WEIGHTS:
        table[f"{metric}_points"] = (table[metric].round(12).rank(method="average") - 1) * 100 / (len(table) - 1)
    weighted = [table[f"{metric}_points"] * weight for metric, weight in WEIGHTS.items()]
    table["score"] = sum(weighted).round(10)
    table = table.sort_values(["score", "cagr", "drawdown", "sharpe", "workbook_row"],
                              ascending=[False, False, False, False, True]).reset_index(drop=True)
    table.insert(0, "rank", table.index + 1)
    output.mkdir(parents=True, exist_ok=False)
    with (output / "ranking.csv").open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, table.columns)
        writer.writeheader()
        writer.writerows(table.to_dict("records"))
    selection = {"window": "2022-01-04 to 2023-12-29", "weights": WEIGHTS,
                 "formula": "100 * (ascending average rank - 1) / 92 for each metric; weighted sum",
                 "tie_break": "higher CAGR, then shallower drawdown, then higher Sharpe, then earlier source row",
                 "workbook_sha256": sha256(workbook.read_bytes()).hexdigest(), "selected": table.head(3).to_dict("records")}
    (output / "selection.json").write_text(json.dumps(selection, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(table.head(4)[["rank", "name", "score", "cagr", "sharpe", "drawdown"]].to_string(index=False))

