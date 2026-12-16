"""Every run of every card (the tries V5 counts), the stage verdicts, and the hold-out seal."""

from __future__ import annotations

import json
import os
import pickle
from datetime import date, datetime

import numpy as np

from tradingagents.desk import settings as S


class SealError(RuntimeError):
    pass


def desk_dir() -> str:
    d = os.path.join(os.path.expanduser("~"), ".tradingagents", "desk")
    os.makedirs(d, exist_ok=True)
    return d


class Ledger:
    def __init__(self, card: str):
        self.card = card
        self.path = os.path.join(desk_dir(), f"{card}.json")
        self.series_path = os.path.join(desk_dir(), f"{card}-returns.pkl")
        self.data = {"card": card, "runs": [], "stages": {}, "warnings": [], "status": "new", "holdout": None}
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)
        self.series: dict[int, np.ndarray] = {}
        if os.path.exists(self.series_path):
            with open(self.series_path, "rb") as f:
                self.series = pickle.load(f)

    def save(self) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1, default=str)
        with open(self.series_path, "wb") as f:
            pickle.dump(self.series, f)

    def check_window(self, end: date, stage: str) -> None:
        if stage == "V6":
            if self.data.get("holdout"):
                raise SealError(f"{self.card}: the hold-out was already run on {self.data['holdout']['at']}; "
                                "it is run once, never again")
        elif end > S.DEV_END:
            raise SealError(f"{self.card}: a {stage} run may not read past {S.DEV_END} (the hold-out is sealed)")

    def record(self, stage: str, params: dict, summ: dict, daily) -> int:
        rid = len(self.data["runs"]) + 1
        self.data["runs"].append({"id": rid, "stage": stage, "params": params, "at": datetime.now().isoformat(timespec="seconds"),
                                  **{k: summ.get(k) for k in ("start", "end", "trades", "pf", "net_pct", "cagr_pct",
                                                              "max_dd_pct", "recovery", "sharpe")}})
        self.series[rid] = np.asarray(daily, dtype=float)
        if stage == "V6":
            self.data["holdout"] = {"at": datetime.now().isoformat(timespec="seconds"), "run": rid}
        return rid

    def stage(self, name: str, verdict: str, detail: dict) -> None:
        self.data["stages"][name] = {"verdict": verdict, **detail}

    def warn(self, text: str) -> None:
        if text not in self.data["warnings"]:
            self.data["warnings"].append(text)
