"""내 녹음 보관함 — 녹음 파일을 폴더에 저장하고, 설명(식별용 메모)·목록·삭제를 관리합니다.

비유: 녹음테이프 보관함. 테이프마다 라벨(설명)을 붙이고, 목록을 보고, 필요 없는 건 버릴 수 있습니다.
 - 파일은 <데이터폴더>/recordings/ 에 '<무작위ID>.<확장자>' 로 저장(사용자가 입력한 글자는 파일 이름에 쓰지 않아 경로 조작 불가).
 - 설명·날짜·기기 종류는 같은 폴더의 index.json 에 저장.
 - 구글 시트로는 보내지 않습니다(녹음은 이 PC 에만 보관). 폴더에서 직접 열어 재생·백업할 수 있도록 암호화하지 않은 일반 파일입니다.
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ALLOWED_EXT = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".webm", ".aac", ".mp4", ".wma"}
MEDIA_TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".flac": "audio/flac", ".ogg": "audio/ogg",
               ".webm": "audio/webm", ".aac": "audio/aac", ".mp4": "audio/mp4", ".wma": "audio/x-ms-wma"}
_ID = re.compile(r"^[0-9a-f]{32}$")
DESC_MAX = 200


class RecordingStore:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "recordings"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.dir / "index.json"
        self._lock = threading.RLock()

    # ---- 내부 -------------------------------------------------------
    def _load(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, items: list[dict[str, Any]]) -> None:
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.index_path)

    def _file(self, item: dict[str, Any]) -> Path:
        return self.dir / f"{item['id']}{item['ext']}"

    @staticmethod
    def clean_description(text: str | None) -> str:
        return re.sub(r"\s+", " ", (text or "").replace("\x00", "")).strip()[:DESC_MAX]

    # ---- 공개 기능 --------------------------------------------------
    def add(self, tmp_file: Path, original_name: str, description: str, client: str, ext_hint: str = "") -> dict[str, Any]:
        """임시 업로드 파일을 보관함으로 옮기고 목록에 추가."""
        ext = (Path(original_name or "").suffix or ext_hint).lower()
        if ext not in ALLOWED_EXT:
            raise ValueError("지원하지 않는 녹음 형식입니다.")
        rid = uuid.uuid4().hex
        dest = self.dir / f"{rid}{ext}"
        _move(tmp_file, dest)
        item = {"id": rid, "ext": ext, "name": _safe_label(original_name) or f"녹음{ext}",
                "description": self.clean_description(description), "client": client if client in ("pc", "mobile") else "pc",
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "size": dest.stat().st_size}
        with self._lock:
            items = self._load()
            items.append(item)
            self._save(items)
        return self.public(item)

    def public(self, item: dict[str, Any]) -> dict[str, Any]:
        return {k: item[k] for k in ("id", "name", "description", "client", "created_at", "size")} | {"ext": item["ext"]}

    def list(self) -> list[dict[str, Any]]:
        """파일이 사라진 항목은 목록에서 정리하고, 최신순으로 돌려줍니다."""
        with self._lock:
            items = self._load()
            alive = [i for i in items if _ID.match(str(i.get("id", ""))) and i.get("ext") in ALLOWED_EXT and self._file(i).exists()]
            for i in alive:
                i["size"] = self._file(i).stat().st_size
            if len(alive) != len(items):
                self._save(alive)
            return [self.public(i) for i in sorted(alive, key=lambda x: x["created_at"], reverse=True)]

    def get(self, rid: str) -> dict[str, Any] | None:
        if not _ID.match(rid or ""):
            return None
        with self._lock:
            for i in self._load():
                if i.get("id") == rid and self._file(i).exists():
                    return i
        return None

    def path(self, rid: str) -> tuple[Path, str] | None:
        i = self.get(rid)
        return (self._file(i), MEDIA_TYPES.get(i["ext"], "application/octet-stream")) if i else None

    def set_description(self, rid: str, description: str) -> dict[str, Any] | None:
        with self._lock:
            items = self._load()
            for i in items:
                if i.get("id") == rid and _ID.match(rid):
                    i["description"] = self.clean_description(description)
                    self._save(items)
                    return self.public(i)
        return None

    def delete(self, rid: str) -> bool:
        if not _ID.match(rid or ""):
            return False
        with self._lock:
            items = self._load()
            keep = [i for i in items if i.get("id") != rid]
            target = next((i for i in items if i.get("id") == rid), None)
            if target is None:
                return False
            try:
                self._file(target).unlink(missing_ok=True)
            except OSError as exc:  # Windows 에서 재생 중 등으로 잠겼을 때
                raise RuntimeError(f"파일을 지우지 못했습니다(다른 프로그램이 사용 중일 수 있음): {exc}") from exc
            self._save(keep)
            return True


def _safe_label(name: str) -> str:
    """화면에 보여 줄 이름(경로 제거·길이 제한). 저장 파일 이름과는 무관합니다."""
    base = re.split(r"[\\/]", name or "")[-1]
    return re.sub(r"[\x00-\x1f]", "", base)[:80]


def _move(src: Path, dst: Path) -> None:
    import shutil
    shutil.move(str(src), str(dst))


def open_folder(path: Path) -> None:
    """운영체제의 파일 탐색기로 폴더를 엽니다(Windows/macOS/Linux)."""
    import subprocess, sys
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
