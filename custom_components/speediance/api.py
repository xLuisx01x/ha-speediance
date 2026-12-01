"""Asynchroner Client für die (inoffizielle) Speediance-Cloud-API.

Nachgebaut nach speediance-cli (MIT, stozo04), das die Schnittstelle der
Android-App nachbildet. Läuft ohne Home-Assistant-Abhängigkeiten, damit es
auch eigenständig getestet werden kann.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import aiohttp

from .const import (
    APP_VERSION_CODE,
    BASE_URLS,
    CODE_TOKEN_EXPIRED,
    KG_TO_LBS,
    MOBILE_DEVICES,
    REGION_GLOBAL,
    UNIT_LBS,
)

_LOGGER = logging.getLogger(__name__)
_TIMEOUT = aiohttp.ClientTimeout(total=30)


class SpeedianceError(Exception):
    """Allgemeiner API-Fehler."""


class SpeedianceAuthError(SpeedianceError):
    """Login fehlgeschlagen."""


@dataclass
class Workout:
    """Zusammenfassung einer abgeschlossenen Einheit."""

    training_id: int
    title: str
    type: str
    kind: str
    start: datetime | None
    duration_sec: int
    calories: int
    volume: float
    raw_type: int

    @property
    def date(self) -> str | None:
        return self.start.date().isoformat() if self.start else None

    def as_dict(self) -> dict[str, Any]:
        return {
            "training_id": self.training_id,
            "date": self.date,
            "start": self.start.isoformat() if self.start else None,
            "title": self.title,
            "type": self.type,
            "kind": self.kind,
            "duration_min": round(self.duration_sec / 60, 1),
            "calories": self.calories,
            "volume": self.volume,
        }


def _num(val: Any, default: float = 0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _kind(t: int) -> str:
    if t == 5:
        return "program"
    if t in (2, 6):
        return "course"
    return "free" if t >= 1 else ""


def parse_records(data: Any) -> list[Workout]:
    """userTrainingDataRecord-Liste in Workouts umwandeln."""
    out: list[Workout] = []
    if not isinstance(data, list):
        return out
    for r in data:
        if not isinstance(r, dict):
            continue
        tid = int(_num(r.get("trainingId")) or _num(r.get("id")))
        ts = _num(r.get("startTimestamp")) or _num(r.get("endTimestamp"))
        start = None
        if ts:
            sec = ts / 1000 if ts > 1e12 else ts
            start = datetime.fromtimestamp(sec).astimezone()
        rtype = int(_num(r.get("type")))
        out.append(
            Workout(
                training_id=tid,
                title=r.get("title") or "Workout",
                type=r.get("courseTypeStr") or r.get("courseCategoryName") or "",
                kind=_kind(rtype),
                start=start,
                duration_sec=int(_num(r.get("trainingTime"))),
                calories=int(_num(r.get("calorie"))),
                volume=_num(r.get("totalCapacity")),
                raw_type=rtype,
            )
        )
    out.sort(key=lambda w: w.start or datetime.min.astimezone(), reverse=True)
    return out


def compact(obj: Any, max_list: int = 8) -> Any:
    """Telemetrie verdichten: lange Zahlenlisten -> min/max/avg.

    Die Detail-Antworten enthalten pro Wiederholung Watt, Seilgeschwindigkeit
    usw. Das bläht die Daten auf; für die Auswertung reicht die Kurzfassung.
    """
    if isinstance(obj, dict):
        return {k: compact(v, max_list) for k, v in obj.items()}
    if isinstance(obj, list):
        nums = [x for x in obj if isinstance(x, (int, float)) and not isinstance(x, bool)]
        if len(obj) > max_list and len(nums) == len(obj):
            return {
                "n": len(nums),
                "min": min(nums),
                "max": max(nums),
                "avg": round(sum(nums) / len(nums), 2),
            }
        return [compact(x, max_list) for x in obj]
    if isinstance(obj, str) and obj.count(",") >= max_list:
        parts = obj.split(",")
        try:
            nums = [float(p) for p in parts]
        except ValueError:
            return obj
        return {
            "n": len(nums),
            "min": min(nums),
            "max": max(nums),
            "avg": round(sum(nums) / len(nums), 2),
        }
    return obj


def _has_data(d: Any) -> bool:
    return d not in (None, [], {}, "")


class SpeedianceClient:
    """Ein Account, eine Region."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        region: str = REGION_GLOBAL,
    ) -> None:
        self._session = session
        self._email = email
        self._password = password
        self.region = region
        self._base = BASE_URLS.get(region, BASE_URLS[REGION_GLOBAL])
        self._token: str | None = None
        self._user_id: str | None = None
        self._lock = asyncio.Lock()

    # ---------- Low level ----------

    def _headers(self) -> dict[str, str]:
        now = datetime.now().astimezone()
        off = now.strftime("%z")  # +0100
        h = {
            "User-Agent": "Dart/3.9 (dart:io)",
            "Content-Type": "application/json",
            "Timestamp": str(int(time.time() * 1000)),
            "Utc_offset": off,
            "Timezone": f"GMT{off[:3]}:{off[3:]}",
            "Versioncode": APP_VERSION_CODE,
            "Accept-Language": "en",
            "App_type": "SOFTWARE",
            "Mobiledevices": MOBILE_DEVICES,
        }
        if self._token:
            h["Token"] = self._token
        if self._user_id:
            h["App_user_id"] = self._user_id
        return h

    async def _send(self, method: str, path: str, body: Any = None) -> dict:
        url = self._base + path
        try:
            async with self._session.request(
                method, url, json=body, headers=self._headers(), timeout=_TIMEOUT
            ) as resp:
                if resp.status < 200 or resp.status >= 300:
                    raise SpeedianceError(f"{method} {path}: HTTP {resp.status}")
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise SpeedianceError(f"{method} {path}: {err}") from err
        if not isinstance(data, dict):
            raise SpeedianceError(f"{path}: unerwartete Antwort")
        return data

    @staticmethod
    def _text(env: dict) -> str:
        return env.get("message") or env.get("msg") or f"code {env.get('code')}"

    async def login(self) -> None:
        env = await self._send(
            "POST",
            "/app/v2/login/verifyIdentity",
            {"type": 2, "userIdentity": self._email},
        )
        if env.get("code") != 0:
            raise SpeedianceAuthError(f"verifyIdentity: {self._text(env)}")
        info = env.get("data") or {}
        if not info.get("isExist"):
            raise SpeedianceAuthError("Account existiert in dieser Region nicht")
        if not info.get("hasPwd"):
            raise SpeedianceAuthError(
                "Account hat kein Passwort – in der Speediance-App eines setzen"
            )
        env = await self._send(
            "POST",
            "/app/v2/login/byPass",
            {"userIdentity": self._email, "password": self._password, "type": 2},
        )
        if env.get("code") != 0:
            raise SpeedianceAuthError(f"Login: {self._text(env)}")
        d = env.get("data") or {}
        self._token = d.get("token")
        self._user_id = str(d.get("appUserId"))
        if not self._token:
            raise SpeedianceAuthError("Login: kein Token erhalten")

    async def _request(self, method: str, path: str, body: Any = None) -> dict:
        async with self._lock:
            if not self._token:
                await self.login()
        env = await self._send(method, path, body)
        if env.get("code") == CODE_TOKEN_EXPIRED:
            async with self._lock:
                await self.login()
            env = await self._send(method, path, body)
        return env

    async def get(self, path: str) -> dict:
        return await self._request("GET", path)

    async def post(self, path: str, body: Any) -> dict:
        return await self._request("POST", path, body)

    # ---------- Lesen ----------

    async def fetch_workouts(self, days: int) -> list[Workout]:
        end = date.today() + timedelta(days=1)
        start = end - timedelta(days=days)
        env = await self.get(
            "/mobile/v2/report/userTrainingDataRecord"
            f"?startDate={start.isoformat()}&endDate={end.isoformat()}"
        )
        if env.get("code") != 0:
            raise SpeedianceError(f"Trainings laden: {self._text(env)}")
        return parse_records(env.get("data"))

    async def _pair(self, info_path: str, detail_path: str) -> tuple[Any, Any]:
        ei = await self.get(info_path)
        ed = await self.get(detail_path)
        info = ei.get("data") if ei.get("code") == 0 else None
        detail = ed.get("data") if ed.get("code") == 0 else None
        return info, detail

    async def fetch_session(self, training_id: int, raw_type: int = 0) -> dict:
        """Details einer Einheit; Namensraum wird automatisch gesucht."""
        tid = str(training_id)
        spaces = {
            "program": ("cttTrainingInfo", "cttTrainingInfoDetail"),
            "course": ("courseTrainingInfo", "courseTrainingInfoDetail"),
            "free": ("freeTraining", "freeTrainingDetail"),
        }
        if raw_type == 5:
            order = ["program", "course", "free"]
        elif raw_type in (2, 6):
            order = ["course", "program", "free"]
        else:
            order = ["free", "course", "program"]
        for kind in order:
            a, b = spaces[kind]
            info, detail = await self._pair(
                f"/app/trainingInfo/{a}/{tid}", f"/app/trainingInfo/{b}/{tid}"
            )
            if _has_data(info) or _has_data(detail):
                return {"training_id": training_id, "kind": kind, "info": info, "detail": detail}
        return {"training_id": training_id, "kind": None, "info": None, "detail": None}

    async def fetch_library(self, device_type: int) -> list[dict]:
        dt = str(device_type)
        env = await self.get(f"/app/actionLibraryTab/list?deviceType={dt}")
        tabs = env.get("data") or []
        order: list[int] = []
        by_id: dict[int, dict] = {}
        for tab in tabs:
            if tab.get("isCustom") not in (None, False, 0, "0", ""):
                continue
            genv = await self.get(
                "/app/actionLibraryGroup/trainingPartGroup"
                f"?tabId={tab.get('id')}&deviceTypeList={dt}"
            )
            for mg in genv.get("data") or []:
                for a in mg.get("actionLibraryGroupList") or []:
                    if a.get("id") is None:
                        continue
                    aid = int(_num(a["id"]))
                    if aid in by_id:
                        continue
                    order.append(aid)
                    by_id[aid] = {
                        "id": aid,
                        "name": a.get("title"),
                        "muscle": "",
                        "tab": tab.get("name"),
                    }
        for i in range(0, len(order), 50):
            chunk = order[i : i + 50]
            q = "&".join(f"ids={x}" for x in chunk)
            denv = await self.get(f"/app/actionLibraryGroup/list?{q}")
            for d in denv.get("data") or []:
                did = int(_num(d.get("id")))
                if did in by_id:
                    by_id[did]["muscle"] = d.get("mainMuscleGroupName") or ""
        return [by_id[i] for i in order]

    # ---------- Schreiben ----------

    async def reserve_program(self, code: str, day: str, device_type: int) -> None:
        """Vorhandenes Programm am Gerät für einen Tag (JJJJ-MM-TT) einplanen."""
        env = await self.post(
            "/app/templateReservation",
            {"status": 1, "deviceType": device_type, "thatDay": day, "templateCode": code},
        )
        if env.get("code") != 0 or env.get("data") is not True:
            raise SpeedianceError(f"Einplanen {day}: {self._text(env)}")

    async def create_program(
        self,
        name: str,
        exercises: list[dict],
        device_type: int,
        weight_unit: str,
        reserve_date: str | None = None,
    ) -> dict:
        """Eigenes Trainingsprogramm anlegen (optional im Kalender reservieren).

        exercises: [{"id": <Gruppen-ID>, "title": str,
                     "sets": [{"reps": 10, "weight": 20, "mode": 1, "rest": 90,
                               "seconds": None}]}]
        weight immer in kg; wird bei lbs-Account umgerechnet.
        """
        factor = KG_TO_LBS if weight_unit == UNIT_LBS else 1.0
        group_ids: list[int] = []
        for ex in exercises:
            gid = int(ex["id"])
            if gid not in group_ids:
                group_ids.append(gid)

        q = "&".join(f"ids={g}" for g in group_ids)
        env = await self.get(f"/app/actionLibraryGroup/list?{q}")
        id_map: dict[int, int] = {}
        for row in env.get("data") or []:
            lst = row.get("actionLibraryList") or []
            if lst:
                id_map[int(_num(row.get("id")))] = int(_num(lst[0].get("id")))

        unilateral: dict[int, bool] = {}
        for g in group_ids:
            uenv = await self.get(f"/app/actionLibraryGroup/{g}?isDisplay=1")
            unilateral[g] = (uenv.get("data") or {}).get("isLeftRight") == 1

        actions = []
        total = 0.0
        for ex in exercises:
            gid = int(ex["id"])
            if gid not in id_map:
                raise SpeedianceError(
                    f"Übung {gid} ({ex.get('title', '?')}) nicht gefunden – "
                    "ID mit speediance.get_library prüfen (Gerätetyp?)"
                )
            reps, breaks, modes, lr, level, compl, cmeth, ctype, weights = (
                [] for _ in range(9)
            )
            cap = 0.0
            for i, s in enumerate(ex.get("sets") or []):
                mode = int(s.get("mode", 1))
                rest = int(s.get("rest", 60))
                count, flag = int(s.get("reps", 0)), "1"
                if s.get("seconds"):
                    count, flag = int(s["seconds"]), "0"
                w = float(s.get("weight", 0)) * factor
                reps.append(str(count))
                breaks.append(str(rest))
                modes.append(str(mode))
                level.append("0")
                lr.append(("1" if i % 2 == 0 else "2") if unilateral[gid] else "0")
                cmeth.append("1")
                ctype.append("1")
                compl.append(flag)
                weights.append(f"{w:.1f}")
                cap += (count / 3 if flag == "0" else count) * w
            total += cap
            actions.append(
                {
                    "groupId": gid,
                    "actionLibraryId": id_map[gid],
                    "templatePresetId": -1,
                    "setsAndReps": ",".join(reps),
                    "breakTime": ",".join(breaks),
                    "breakTime2": ",".join(breaks),
                    "sportMode": ",".join(modes),
                    "leftRight": ",".join(lr),
                    "selectCompletionMethod": ",".join(compl),
                    "completionMethod": ",".join(cmeth),
                    "countType": ",".join(ctype),
                    "weights": ",".join(weights),
                    "counterweight2": "",
                    "level": ",".join(level),
                    "capacity": round(cap, 1),
                }
            )

        payload = {
            "name": name,
            "actionLibraryList": actions,
            "totalCapacity": round(total, 1),
            "deviceType": device_type,
            "bgColor": 0,
        }
        env = await self.post("/app/v2/customTrainingTemplate", payload)
        if env.get("code") != 0:
            raise SpeedianceError(f"Programm anlegen: {self._text(env)}")
        result: dict[str, Any] = {"created": True, "data": env.get("data")}

        if reserve_date:
            code = None
            d = env.get("data")
            if isinstance(d, dict):
                code = d.get("code") or d.get("templateCode")
            elif isinstance(d, str):
                code = d
            if not code:
                result["reserved"] = False
                result["reserve_error"] = "Kein Vorlagen-Code in der Antwort"
            else:
                renv = await self.post(
                    "/app/templateReservation",
                    {
                        "status": 1,
                        "deviceType": device_type,
                        "thatDay": reserve_date,
                        "templateCode": code,
                    },
                )
                result["reserved"] = renv.get("code") == 0 and renv.get("data") is True
                if not result["reserved"]:
                    result["reserve_error"] = self._text(renv)
        return result
